"""Read-only live preflight. No caller-supplied boolean can stand in for cloud evidence."""

import json

from infra.canary_template import template
from scripts.canary_trial import ACCOUNT, REGION, check_function, check_schedule


def preflight(session, pin, expected, stack_name, topic_arn, owner_email, *, config, require_actions=True):
    """Verify dedicated resource identity/policies/wiring; does not prove mail delivery.

    expected is the reviewed, exact inactive template, including observer. Runtime
    environment deadlines may be refreshed separately, and are checked against pin.
    All reads are bounded by exact resource inventory, never account-wide mutation.
    """
    if config.retries.get("total_max_attempts") != 1:
        raise ValueError("no_retry_config_required")
    consumer = expected.get("Resources", {}).get("Consumer", {}).get("Properties", {})
    code = consumer.get("Code", {})
    architectures = consumer.get("Architectures", [])
    if len(architectures) != 1 or expected != template(
        pin, code.get("S3Key", ""), code.get("S3ObjectVersion"), topic_arn, architecture=architectures[0]
    ):
        raise PermissionError("reviewed_template_not_generated_from_exact_pin")

    def client(service):
        return session.client(service, region_name=REGION, config=config)

    identity = client("sts").get_caller_identity()
    if identity["Account"] != ACCOUNT:
        raise PermissionError("unexpected_account")
    cfn, iam, lam, scheduler = (client(s) for s in ["cloudformation", "iam", "lambda", "scheduler"])
    stack = cfn.describe_stacks(StackName=stack_name)["Stacks"][0]
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise PermissionError("stack_not_complete")
    deployed = cfn.get_template(StackName=stack_name, TemplateStage="Original")["TemplateBody"]
    deployed = json.loads(deployed) if isinstance(deployed, str) else deployed
    if deployed != expected:
        raise PermissionError("reviewed_template_changed")
    resources = {}
    for page in cfn.get_paginator("list_stack_resources").paginate(StackName=stack_name):
        for item in page["StackResourceSummaries"]:
            if item["ResourceStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
                raise PermissionError("resource_not_complete")
            resources[item["LogicalResourceId"]] = item
    if set(resources) != set(expected["Resources"]):
        raise PermissionError("resource_inventory_changed")

    def resolve(value):
        if isinstance(value, list):
            return [resolve(x) for x in value]
        if not isinstance(value, dict):
            return value
        if set(value) == {"Ref"}:
            return resources[value["Ref"]]["PhysicalResourceId"]
        if set(value) == {"Fn::GetAtt"}:
            logical, attribute = value["Fn::GetAtt"]
            if attribute != "Arn":
                raise ValueError("unknown_template_attribute")
            item = resources[logical]
            physical = item["PhysicalResourceId"]
            kind = item["ResourceType"]
            if kind == "AWS::IAM::Role":
                return f"arn:aws:iam::{ACCOUNT}:role/{physical}"
            if kind == "AWS::Lambda::Function":
                return f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{physical}"
            if kind == "AWS::SQS::Queue":
                return f"arn:aws:sqs:{REGION}:{ACCOUNT}:" + physical.rsplit("/", 1)[-1]
            raise ValueError("unknown_template_arn")
        return {k: resolve(v) for k, v in value.items()}

    checked = []
    for logical, definition in expected["Resources"].items():
        props = definition["Properties"]
        physical = resources[logical]["PhysicalResourceId"]
        if definition["Type"] == "AWS::IAM::Role":
            role = iam.get_role(RoleName=physical)["Role"]
            if role["AssumeRolePolicyDocument"] != resolve(props["AssumeRolePolicyDocument"]) or role.get(
                "PermissionsBoundary", {}
            ).get("PermissionsBoundaryArn") != resolve(props["PermissionsBoundary"]):
                raise PermissionError("role_trust_or_boundary_changed")
            attached = [
                p
                for page in iam.get_paginator("list_attached_role_policies").paginate(RoleName=physical)
                for p in page["AttachedPolicies"]
            ]
            if attached:
                raise PermissionError("unexpected_attached_policy")
            names = [
                n
                for page in iam.get_paginator("list_role_policies").paginate(RoleName=physical)
                for n in page["PolicyNames"]
            ]
            policies = {p["PolicyName"]: resolve(p["PolicyDocument"]) for p in props["Policies"]}
            if set(names) != set(policies):
                raise PermissionError("role_policy_inventory_changed")
            for name, document in policies.items():
                actual = iam.get_role_policy(RoleName=physical, PolicyName=name)["PolicyDocument"]
                if actual != document:
                    raise PermissionError("identity_policy_changed")
            checked.append(logical)
        elif definition["Type"] == "AWS::IAM::ManagedPolicy":
            version = iam.get_policy(PolicyArn=physical)["Policy"]["DefaultVersionId"]
            actual = iam.get_policy_version(PolicyArn=physical, VersionId=version)["PolicyVersion"][
                "Document"
            ]
            if actual != resolve(props["PolicyDocument"]):
                raise PermissionError("boundary_policy_changed")
            checked.append(logical)
    for suffix in ["", "-wd", "-obs"]:
        check_function(lam, pin, suffix, 0, topic_arn)
        name = pin.function_name + suffix
        async_config = lam.get_function_event_invoke_config(FunctionName=name, Qualifier="$LATEST")
        if (
            async_config.get("MaximumRetryAttempts") != 0
            or async_config.get("MaximumEventAgeInSeconds") != 60
            or async_config.get("DestinationConfig", {}).get("OnFailure", {}).get("Destination")
            != f"arn:aws:sqs:{REGION}:{ACCOUNT}:{pin.function_name}-failures"
        ):
            raise PermissionError("async_delivery_configuration_changed")
        mappings = [
            m
            for page in lam.get_paginator("list_event_source_mappings").paginate(FunctionName=name)
            for m in page["EventSourceMappings"]
        ]
        if mappings:
            raise PermissionError("unexpected_event_source")
        try:
            lam.get_policy(FunctionName=name)
        except lam.exceptions.ResourceNotFoundException:
            pass
        else:
            raise PermissionError("unexpected_resource_policy")
        try:
            lam.get_function_url_config(FunctionName=name)
        except lam.exceptions.ResourceNotFoundException:
            pass
        else:
            raise PermissionError("unexpected_public_url")
        group = "/aws/lambda/" + name
        groups = [
            g
            for page in client("logs").get_paginator("describe_log_groups").paginate(logGroupNamePrefix=group)
            for g in page["logGroups"]
            if g["logGroupName"] == group
        ]
        if len(groups) != 1 or groups[0].get("retentionInDays") != 14:
            raise PermissionError("log_group_retention_changed")
    for name in ["first", "final", "observe"]:
        check_schedule(scheduler, pin, name, "DISABLED")
    queue_url = resources["DeliveryFailures"]["PhysicalResourceId"]
    attrs = client("sqs").get_queue_attributes(QueueUrl=queue_url, AttributeNames=["All"])["Attributes"]
    if (
        attrs.get("SqsManagedSseEnabled") != "true"
        or attrs.get("MessageRetentionPeriod") != "1209600"
        or json.loads(attrs.get("Policy", "null"))
        != resolve(expected["Resources"]["DeliveryFailureQueuePolicy"]["Properties"]["PolicyDocument"])
    ):
        raise PermissionError("failure_queue_changed")
    alarm_names = [
        r["PhysicalResourceId"] for r in resources.values() if r["ResourceType"] == "AWS::CloudWatch::Alarm"
    ]
    alarms = client("cloudwatch").describe_alarms(AlarmNames=alarm_names)["MetricAlarms"]
    if len(alarms) != len(alarm_names):
        raise PermissionError("alarm_inventory_changed")
    expected_alarms = {
        resources[k]["PhysicalResourceId"]: resolve(d["Properties"])
        for k, d in expected["Resources"].items()
        if d["Type"] == "AWS::CloudWatch::Alarm"
    }
    for alarm in alarms:
        expected_alarm = expected_alarms[alarm["AlarmName"]]
        if any(alarm.get(k) != v for k, v in expected_alarm.items() if k != "ActionsEnabled"):
            raise PermissionError("alarm_wiring_changed")
        if alarm.get("AlarmActions") != [topic_arn] or (
            require_actions and alarm.get("ActionsEnabled") is not True
        ):
            raise PermissionError("alarm_actions_not_enabled")
    subs = [
        s
        for page in client("sns").get_paginator("list_subscriptions_by_topic").paginate(TopicArn=topic_arn)
        for s in page["Subscriptions"]
    ]
    if not any(
        s.get("Protocol") == "email"
        and s.get("Endpoint") == owner_email
        and s.get("SubscriptionArn", "").startswith("arn:")
        for s in subs
    ):
        raise PermissionError("owner_alert_subscription_missing")
    return {
        "verified": True,
        "stack_id": stack["StackId"],
        "role_policy_checks": checked,
        "alarm_names": alarm_names,
        "previously_disabled_alarms": [a["AlarmName"] for a in alarms if a.get("ActionsEnabled") is False],
        "wiring_verified": True,
        "delivery_tested": False,
        "observer": "deployed_inactive_verified",
    }
