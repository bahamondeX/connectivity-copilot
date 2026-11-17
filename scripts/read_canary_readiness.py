"""Read-only deployed dependencies/roles/alert readiness. Never creates resources.

Returns only permission/state facts; never reads object contents, secrets, contact
endpoints, Lambda environment values or application user records.
"""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ACCOUNT = "414135856271"
REGION = "us-east-1"
STACK = "ConnectivityCopilotProxyRecovery"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def pages(client, operation, **kwargs):
    for i, page in enumerate(client.get_paginator(operation).paginate(**kwargs)):
        if i >= 20:
            raise ValueError("read_page_bound")
        yield page


def inactive(facts):
    return (
        facts["stack"]["status"] == "CREATE_COMPLETE"
        and len(facts["resources"]) == 21
        and len(facts["functions"]) == 4
        and len(facts["schedules"]) == 2
        and len(facts["event_mappings"]) == 1
        and all(f["concurrency"] == 0 for f in facts["functions"])
        and all(s["state"] == "DISABLED" for s in facts["schedules"])
        and all(m["state"] == "Disabled" for m in facts["event_mappings"])
    )


def snapshot(session):
    cfg = Config(connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 1})

    def client(name):
        return session.client(name, region_name=REGION, config=cfg)

    if client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise PermissionError("unexpected_account")
    cfn, iam, lam = client("cloudformation"), client("iam"), client("lambda")
    stack = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    resources = [
        r for p in pages(cfn, "list_stack_resources", StackName=STACK) for r in p["StackResourceSummaries"]
    ]
    out: dict[str, Any] = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "cloud_resources_changed": False,
        "stack": {"id": stack["StackId"], "status": stack["StackStatus"]},
        "resources": [
            {"logical_id": r["LogicalResourceId"], "type": r["ResourceType"], "id": r["PhysicalResourceId"]}
            for r in resources
        ],
        "functions": [],
        "roles": [],
        "schedules": [],
        "event_mappings": [],
        "limitations": [],
        "alerts": {},
    }
    for r in resources:
        rid, kind = r["PhysicalResourceId"], r["ResourceType"]
        if kind == "AWS::Lambda::Function":
            config = lam.get_function_configuration(FunctionName=rid)
            out["functions"].append(
                {
                    "name": config["FunctionName"],
                    "arn": config["FunctionArn"],
                    "role": config["Role"],
                    "code_sha256": config["CodeSha256"],
                    "state": config["State"],
                    "last_update": config["LastUpdateStatus"],
                    "concurrency": lam.get_function_concurrency(FunctionName=rid).get(
                        "ReservedConcurrentExecutions"
                    ),
                }
            )
        elif kind == "AWS::Lambda::EventSourceMapping":
            mapping = lam.get_event_source_mapping(UUID=rid)
            out["event_mappings"].append(
                {"id": rid, "state": mapping["State"], "function": mapping["FunctionArn"]}
            )
        elif kind == "AWS::Scheduler::Schedule":
            group, name = rid.split("/", 1) if "/" in rid else ("default", rid)
            sched = client("scheduler").get_schedule(Name=name, GroupName=group)
            out["schedules"].append({"arn": sched["Arn"], "state": sched["State"]})
        elif kind == "AWS::Events::Rule":
            rule = client("events").describe_rule(Name=rid)
            out["schedules"].append({"arn": rule["Arn"], "state": rule["State"], "kind": "EventBridgeRule"})
        elif kind == "AWS::IAM::Role":
            role = iam.get_role(RoleName=rid)["Role"]
            inline_names = [
                n for p in pages(iam, "list_role_policies", RoleName=rid) for n in p["PolicyNames"]
            ]
            inline = {
                n: iam.get_role_policy(RoleName=rid, PolicyName=n)["PolicyDocument"] for n in inline_names
            }
            attached = [
                v
                for p in pages(iam, "list_attached_role_policies", RoleName=rid)
                for v in p["AttachedPolicies"]
            ]
            boundary_arn = role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn")
            boundary = None
            if boundary_arn:
                version = iam.get_policy(PolicyArn=boundary_arn)["Policy"]["DefaultVersionId"]
                boundary = iam.get_policy_version(PolicyArn=boundary_arn, VersionId=version)["PolicyVersion"][
                    "Document"
                ]
            report: dict[str, Any] = {
                "name": rid,
                "arn": role["Arn"],
                "trust": role["AssumeRolePolicyDocument"],
                "inline_hashes": {n: digest(v) for n, v in inline.items()},
                "attached": attached,
                "boundary_arn": boundary_arn,
                "boundary_hash": digest(boundary),
                "simulations": [],
            }
            # Actual role policy simulation, not a workload invocation. Deliberately
            # includes a foreign DDB key to show this is NOT canary/tenant isolation.
            for action, resource, context in [
                (
                    "glue:UpdateTable",
                    f"arn:aws:glue:{REGION}:{ACCOUNT}:table/connectivity_copilot/proxy_events",
                    [],
                ),
                (
                    "logs:PutLogEvents",
                    f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/{rid}:log-stream:review",
                    [],
                ),
                ("iam:PutRolePolicy", role["Arn"], []),
                ("bedrock:InvokeModel", "arn:aws:bedrock:us-east-1::foundation-model/review", []),
                (
                    "dynamodb:UpdateItem",
                    f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/connectivity-copilot-control",
                    [
                        {
                            "ContextKeyName": "dynamodb:LeadingKeys",
                            "ContextKeyValues": ["INGEST_NS#foreign-review"],
                            "ContextKeyType": "stringList",
                        }
                    ],
                ),
            ]:
                try:
                    result = iam.simulate_principal_policy(
                        PolicySourceArn=role["Arn"],
                        ActionNames=[action],
                        ResourceArns=[resource],
                        ContextEntries=context,
                    )
                    if result.get("IsTruncated") or len(result.get("EvaluationResults", [])) != 1:
                        raise ValueError("principal_simulation_incomplete")
                    report["simulations"].append({"action": action, "result": result["EvaluationResults"][0]})
                except ClientError as error:
                    report["simulations"].append(
                        {"action": action, "error_code": error.response["Error"]["Code"]}
                    )
            out["roles"].append(report)
    # Discover names only; do not create prospective canary IDs or read env/data.
    out["dedicated_canary_functions"] = [
        f["FunctionArn"]
        for p in pages(lam, "list_functions")
        for f in p["Functions"]
        if f["FunctionName"].startswith("connectivity-canary-")
    ]
    try:
        sns = client("sns")
        topics = [t["TopicArn"] for p in pages(sns, "list_topics") for t in p["Topics"]]
        out["alerts"]["topics"] = []
        for arn in topics:
            # Retain counts/protocol only, never recipient endpoint/contact data.
            subscriptions = [
                s for p in pages(sns, "list_subscriptions_by_topic", TopicArn=arn) for s in p["Subscriptions"]
            ]
            out["alerts"]["topics"].append(
                {
                    "arn": arn,
                    "confirmed_count": sum(
                        s["SubscriptionArn"].startswith("arn:aws:sns:") for s in subscriptions
                    ),
                    "protocols": sorted({s["Protocol"] for s in subscriptions}),
                    "delivery_verified": False,
                }
            )
    except ClientError as error:
        out["alerts"]["error_code"] = error.response["Error"]["Code"]
    cw = client("cloudwatch")
    try:
        out["alerts"]["alarms"] = [
            {
                "name": a["AlarmName"],
                "enabled": a["ActionsEnabled"],
                "state": a["StateValue"],
                "actions": a.get("AlarmActions", []),
            }
            for p in pages(cw, "describe_alarms")
            for a in p.get("MetricAlarms", [])
            if "connectivity" in a["AlarmName"].lower() or "canary" in a["AlarmName"].lower()
        ]
    except ClientError as error:
        out["alerts"]["alarm_error_code"] = error.response["Error"]["Code"]
    out["inactive_verified"] = inactive(out)
    out["limitations"] = [
        "No dedicated canary namespace/job has been created or authorized by this read.",
        "Principal simulation does not execute the operation or prove all effective SCP/session/resource policy effects.",
        "SNS subscription existence is not proof of intended recipient identity or successful delivery.",
    ]
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("refuse_overwrite_receipt")
    result = snapshot(boto3.Session(region_name=REGION))
    with args.output.open("x") as file:
        json.dump(result, file, indent=2, default=str)
    print(
        json.dumps(
            {
                "stack": result["stack"],
                "inactive_verified": result["inactive_verified"],
                "roles": len(result["roles"]),
                "dedicated_canary_functions": result["dedicated_canary_functions"],
                "alerts": result["alerts"],
            }
        )
    )
