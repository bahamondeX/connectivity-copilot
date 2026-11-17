"""CREATE-only, inert Cauce control-plane release. No action occurs on import.

prepare creates a reviewed change set; execute applies that exact plan. Never
uploads artifacts, activates functions/routes/rules, invokes probes or writes event data.
"""

import argparse
import base64
import copy
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "infra"))
from apply_worker_iam import all_changes, document, identity, save, source_pin  # noqa: E402
from proxy_release import ACCOUNT, BUCKET, REGION, ROLES, S3, WG, guard_changes, template  # noqa: E402
from release_artifacts import live_template, verify_remote, verify_zip  # noqa: E402
from worker_iam_guard import digest  # noqa: E402

from copilot.proxy_queries import COLUMNS, LOCATION  # noqa: E402

STACK = "ConnectivityCopilotProxy"
API = "vlmj7ea8uh"


def probe(client, method, kwargs, missing):
    try:
        return getattr(client, method)(**kwargs)
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code not in missing:
            raise
        if code == "ValidationError" and "does not exist" not in error.response["Error"].get("Message", ""):
            raise
        return None


def stack(session):
    response = probe(
        session.client("cloudformation"), "describe_stacks", {"StackName": STACK}, {"ValidationError"}
    )
    if response is None:
        return None
    found = response["Stacks"]
    if len(found) != 1 or found[0]["StackName"] != STACK:
        raise ValueError("unexpected_proxy_stack")
    value = found[0]
    return {
        "stack_id": value["StackId"],
        "status": value["StackStatus"],
        "nonce": str(value.get("LastUpdatedTime", value["CreationTime"])),
    }


def artifact(session, release_path, *, root):
    value = json.loads(release_path.read_text())["artifacts"]["lambda"]
    required = {"file", "kind", "sha256", "key", "version_id"}
    if not required.issubset(value) or value["kind"] != "lambda" or value["version_id"] in {None, "", "null"}:
        raise ValueError("uploaded_lambda_artifact_required")
    value = {key: value[key] for key in required}
    verify_zip(value, root=root)
    s3 = session.client("s3")
    if s3.get_bucket_versioning(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT).get("Status") != "Enabled":
        raise ValueError("artifact_bucket_versioning_required")
    for version in (value["version_id"], None):
        if verify_remote(s3, value["key"], value["sha256"], version) != value["version_id"]:
            raise ValueError("artifact_latest_or_pinned_version_changed")
    return value


def build(artifact_value, root):
    generated = json.loads((root / "infra/proxy/autopilot-baseline.json").read_text())["Policies"]
    if len(generated) != 1 or generated[0]["Policy"].get("Id") != "IamPolicyAutopilot":
        raise ValueError("unedited_autopilot_document_required")
    policies = dict.fromkeys(ROLES, generated[0]["Policy"])
    desired = template(policies, artifact_value["key"], artifact_value["version_id"], api_id=API)
    # The committed reviewed plan must differ only in the concrete artifact pin.
    reviewed = json.loads((root / "infra/proxy/inactive.template.json").read_text())
    normalized = copy.deepcopy(desired)
    for kind in ROLES:
        name = "Proxy" + kind.title() + "Function"
        normalized["Resources"][name]["Properties"]["Code"] = reviewed["Resources"][name]["Properties"][
            "Code"
        ]
    if normalized != reviewed:
        raise ValueError("reviewed_inactive_template_or_boundary_changed")
    return desired


def policy_documents(desired):
    result = {}
    for name, value in desired["Resources"].items():
        if value["Type"] == "AWS::IAM::ManagedPolicy":
            result[name] = value["Properties"]["PolicyDocument"]
        elif value["Type"] == "AWS::IAM::Role":
            for policy in value["Properties"]["Policies"]:
                result[name + "/" + policy["PolicyName"]] = policy["PolicyDocument"]
    return result


def simulation_context(via_service, prefix):
    if via_service not in {f"{service}.{REGION}.amazonaws.com" for service in ("s3", "dynamodb", "sqs")}:
        raise ValueError("unreviewed_via_service_context")
    if not isinstance(prefix, str):
        raise ValueError("invalid_simulated_prefix")
    return [
        {"ContextKeyName": "kms:ViaService", "ContextKeyValues": [via_service], "ContextKeyType": "string"},
        {"ContextKeyName": "s3:prefix", "ContextKeyValues": [prefix], "ContextKeyType": "string"},
    ]


def simulation_cases():
    """Static adversarial inputs, never inferred from a real request or caller."""
    s3_via = f"s3.{REGION}.amazonaws.com"
    valid_prefix = "warehouse/proxy_events/"
    base = [
        ("athena", "athena:StartQueryExecution", WG, {"consumer", "purge"}),
        ("raw-put", "s3:PutObject", S3 + "/proxy-raw/iam-canary/event.json", {"ingest"}),
        ("evidence-put", "s3:PutObject", S3 + "/proxy-evidence/iam-canary/event.json", {"consumer"}),
        ("version-delete", "s3:DeleteObjectVersion", S3 + "/proxy-raw/iam-canary/event.json", {"purge"}),
        ("artifact-deny", "s3:GetObject", S3 + "/artifacts/outside-allowed-prefix.zip", set()),
        (
            "foreign-bucket-deny",
            "s3:GetObject",
            "arn:aws:s3:::unrelated-policy-simulation-only/object",
            set(),
        ),
        ("decrypt-deny", "kms:Decrypt", f"arn:aws:kms:{REGION}:{ACCOUNT}:key/outside-allowed-scope", set()),
        ("pass-role-deny", "iam:PassRole", f"arn:aws:iam::{ACCOUNT}:role/AccountFullAccessRole", set()),
    ]
    cases = [
        (name + "-via-s3", action, resource, allowed, s3_via, valid_prefix)
        for name, action, resource, allowed in base
    ]
    for name, action, resource, allowed in base:
        if name in {"artifact-deny", "decrypt-deny", "pass-role-deny"}:
            for service in ("dynamodb", "sqs"):
                cases.append(
                    (
                        name + "-via-" + service,
                        action,
                        resource,
                        allowed,
                        f"{service}.{REGION}.amazonaws.com",
                        valid_prefix,
                    )
                )
    for service in ("s3", "dynamodb", "sqs"):
        cases.append(
            (
                "data-key-deny-via-" + service,
                "kms:GenerateDataKey",
                f"arn:aws:kms:{REGION}:{ACCOUNT}:key/outside-allowed-scope",
                set(),
                f"{service}.{REGION}.amazonaws.com",
                valid_prefix,
            )
        )
    for index, (prefix, allowed) in enumerate(
        [
            ("warehouse/proxy_events/", {"consumer", "purge"}),
            ("warehouse/proxy_events/simulated-namespace/", {"consumer", "purge"}),
            ("athena-results", {"consumer", "purge"}),
            ("athena-results/simulated-query/", {"consumer", "purge"}),
            ("/", set()),
            ("warehouse/proxy_events-foreign/", set()),
            ("proxy-raw/", set()),
            ("artifacts/", set()),
        ]
    ):
        cases.append((f"list-prefix-{index}", "s3:ListBucket", S3, allowed, s3_via, prefix))
    return cases


def review(session, desired):
    documents = policy_documents(desired)
    findings = {}
    analyzer, iam = session.client("accessanalyzer"), session.client("iam")
    for name, policy in documents.items():
        found = []
        for index, page in enumerate(
            analyzer.get_paginator("validate_policy").paginate(
                policyDocument=json.dumps(policy), policyType="IDENTITY_POLICY", locale="EN"
            )
        ):
            if index >= 100:
                raise ValueError("validation_page_limit")
            found.extend(page.get("findings", []))
        if any(item.get("findingType") not in {"WARNING", "SUGGESTION"} for item in found):
            raise ValueError("policy_error_or_security_warning:" + name)
        findings[name] = found
    known_context = {"kms:ViaService", "s3:prefix"}
    for policy in documents.values():
        for statement in policy.get("Statement", []):
            for conditions in statement.get("Condition", {}).values():
                if not isinstance(conditions, dict) or not set(conditions).issubset(known_context):
                    raise ValueError("unreviewed_simulation_context_key")
    cases = simulation_cases()
    checks = []
    for kind in ROLES:
        name = "Proxy" + kind.title()
        policies = [
            json.dumps(value["PolicyDocument"])
            for value in desired["Resources"][name + "Role"]["Properties"]["Policies"]
        ]
        cap = json.dumps(documents[name + "Boundary"])
        for case_id, action, resource, allowed, via, prefix in cases:
            context = simulation_context(via, prefix)
            response = iam.simulate_custom_policy(
                PolicyInputList=policies,
                PermissionsBoundaryPolicyInputList=[cap],
                ActionNames=[action],
                ResourceArns=[resource],
                ContextEntries=context,
            )
            results = response.get("EvaluationResults", [])
            if (
                response.get("IsTruncated")
                or len(results) != 1
                or response.get("MissingContextValues")
                or results[0].get("MissingContextValues")
                or any(
                    item.get("MissingContextValues") for item in results[0].get("ResourceSpecificResults", [])
                )
            ):
                raise ValueError("incomplete_policy_simulation")
            decision = results[0]["EvalDecision"]
            if decision not in {"allowed", "implicitDeny", "explicitDeny"} or (
                (decision == "allowed") != (kind in allowed)
            ):
                raise ValueError("policy_simulation_failed")
            checks.append(
                {
                    "role": kind,
                    "case_id": case_id,
                    "action": action,
                    "resource": resource,
                    "context": context,
                    "expected": "allowed" if kind in allowed else "denied",
                    "decision": decision,
                    "passed": True,
                }
            )
            if len(checks) % 20 == 0:
                progress("iam-simulation", f"{len(checks)}/{len(ROLES) * len(cases)}")
    return {
        "policy_hashes": {name: digest(value) for name, value in documents.items()},
        "findings": findings,
        "checks": checks,
        "passed": len(checks) == len(ROLES) * len(cases),
        "context_strategy": "adversarial_static_complete_not_actual_request_context",
        "expected_checks": len(ROLES) * len(cases),
        "limitation": "Custom-policy simulation is not live role/SCP/resource-policy or tenant-isolation proof",
    }


def owned_resources(session, state, desired):
    if state is None or state["status"] == "REVIEW_IN_PROGRESS":
        # CREATE previews have an empty stack and may not expose GetTemplate
        # until execution. Their exact template is checked by change-set ARN.
        return {}
    cfn = session.client("cloudformation")
    if live_template(cfn, STACK) != desired:
        raise ValueError("existing_proxy_stack_not_exact_plan")
    result = {}
    for index, page in enumerate(
        cfn.get_paginator("list_stack_resources").paginate(StackName=state["stack_id"])
    ):
        if index >= 100:
            raise ValueError("stack_resource_page_limit")
        for value in page.get("StackResourceSummaries", []):
            name = value["LogicalResourceId"]
            if (
                name not in desired["Resources"]
                or name in result
                or value["ResourceType"] != desired["Resources"][name]["Type"]
            ):
                raise ValueError("foreign_owned_resource")
            if value.get("PhysicalResourceId"):
                result[name] = value["PhysicalResourceId"]
    return result


def collision_check(session, desired, state=None):
    owned = owned_resources(session, state, desired)
    cfn_owned = {}

    def record(name, physical):
        if physical is not None:
            if owned.get(name) != physical:
                raise ValueError("unowned_named_resource_collision:" + name)
            cfn_owned[name] = physical

    iam, lam = session.client("iam"), session.client("lambda")
    for kind in ROLES:
        prefix, name = "Proxy" + kind.title(), "connectivity-copilot-proxy-" + kind
        fn = probe(lam, "get_function_configuration", {"FunctionName": name}, {"ResourceNotFoundException"})
        record(prefix + "Function", fn["FunctionName"] if fn else None)
        role = probe(iam, "get_role", {"RoleName": name}, {"NoSuchEntity", "NoSuchEntityException"})
        record(prefix + "Role", role["Role"]["RoleName"] if role else None)
        arn = f"arn:aws:iam::{ACCOUNT}:policy/{name}-boundary"
        policy = probe(iam, "get_policy", {"PolicyArn": arn}, {"NoSuchEntity", "NoSuchEntityException"})
        record(prefix + "Boundary", policy["Policy"]["Arn"] if policy else None)
        groups = (
            session.client("logs")
            .get_paginator("describe_log_groups")
            .paginate(logGroupNamePrefix="/aws/lambda/" + name)
        )
        found = []
        for index, page in enumerate(groups):
            if index >= 100:
                raise ValueError("log_group_page_limit")
            found += [
                value["logGroupName"]
                for value in page.get("logGroups", [])
                if value["logGroupName"] == "/aws/lambda/" + name
            ]
        if len(found) > 1:
            raise ValueError("duplicate_log_group")
        record(prefix + "Log", found[0] if found else None)
    for logical, name in [
        ("ProxyJobsQueue", "connectivity-copilot-proxy-jobs"),
        ("ProxyDeadLetterQueue", "connectivity-copilot-proxy-dlq"),
    ]:
        value = probe(
            session.client("sqs"),
            "get_queue_url",
            {"QueueName": name, "QueueOwnerAWSAccountId": ACCOUNT},
            {"AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"},
        )
        record(logical, value["QueueUrl"] if value else None)
    for kind in ("dispatcher", "purge"):
        name = "connectivity-copilot-proxy-" + kind
        value = probe(
            session.client("events"), "describe_rule", {"Name": name}, {"ResourceNotFoundException"}
        )
        record("Proxy" + kind.title() + "Schedule", value["Name"] if value else None)
    table = probe(
        session.client("glue"),
        "get_table",
        {"DatabaseName": "connectivity_copilot", "Name": "proxy_events"},
        {"EntityNotFoundException"},
    )
    record("ProxyEventsTable", table["Table"]["Name"] if table else None)
    if table is None:
        objects = session.client("s3").list_objects_v2(
            Bucket=BUCKET, Prefix="warehouse/proxy_events/", MaxKeys=1, ExpectedBucketOwner=ACCOUNT
        )
        if objects.get("Contents"):
            raise ValueError("orphan_proxy_warehouse_prefix")
    return cfn_owned


def engine_guard(session):
    value = session.client("athena").get_work_group(WorkGroup="connectivity-copilot")["WorkGroup"]
    config = value.get("Configuration", {})
    if (
        value.get("State") != "ENABLED"
        or config.get("EnforceWorkGroupConfiguration") is not True
        or config.get("EngineVersion", {}).get("EffectiveEngineVersion") != "Athena engine version 3"
        or type(config.get("BytesScannedCutoffPerQuery")) is not int
        or not 1 <= config["BytesScannedCutoffPerQuery"] <= 100000000
    ):
        raise ValueError("existing_workgroup_engine_or_cost_guard_invalid")


def checked_changes(session, receipt):
    cfn = session.client("cloudformation")
    status, values = all_changes(cfn, receipt["change_set"], receipt["stack_id"])
    if status["ChangeSetId"] != receipt["change_set"] or status["Status"] != "CREATE_COMPLETE":
        raise ValueError("changeset_not_ready")
    saved = document(
        cfn.get_template(
            ChangeSetName=receipt["change_set"], StackName=receipt["stack_id"], TemplateStage="Original"
        )["TemplateBody"]
    )
    if saved != receipt["desired"]:
        raise ValueError("saved_changeset_template_changed")
    guard_changes(values)
    seen = set()
    for item in values:
        value = item["ResourceChange"]
        name = value["LogicalResourceId"]
        if (
            name in seen
            or name not in saved["Resources"]
            or value.get("ResourceType") != saved["Resources"][name]["Type"]
        ):
            raise ValueError("unexpected_proxy_changeset_resource")
        seen.add(name)
    if seen != set(saved["Resources"]):
        raise ValueError("incomplete_proxy_additions")
    return status, digest(values)


def verify_iceberg(session):
    table = session.client("glue").get_table(DatabaseName="connectivity_copilot", Name="proxy_events")[
        "Table"
    ]
    columns = {value["Name"]: value["Type"] for value in table["StorageDescriptor"]["Columns"]}
    params = table.get("Parameters", {})
    if (
        columns != COLUMNS
        or params.get("table_type", "").upper() != "ICEBERG"
        or table["StorageDescriptor"]["Location"].rstrip("/") != LOCATION.rstrip("/")
    ):
        raise ValueError("glue_iceberg_schema_or_location_mismatch")
    parsed = urlsplit(params.get("metadata_location", ""))
    key = parsed.path.lstrip("/")
    if (
        parsed.scheme != "s3"
        or parsed.netloc != BUCKET
        or parsed.query
        or parsed.fragment
        or not key.startswith("warehouse/proxy_events/metadata/")
        or ".." in key.split("/")
    ):
        raise ValueError("unsafe_iceberg_metadata_location")
    response = session.client("s3").get_object(Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT)
    with response["Body"] as body:
        data = body.read(1048577)
    if len(data) > 1048576:
        raise ValueError("iceberg_metadata_size_limit")
    metadata = json.loads(data)
    schemas = [
        schema
        for schema in metadata.get("schemas", [])
        if schema["schema-id"] == metadata.get("current-schema-id")
    ]
    if len(schemas) != 1:
        raise ValueError("iceberg_current_schema_missing")
    fields = schemas[0]["fields"]
    actual = {value["name"]: value["type"] for value in fields}
    expected = {name: {"bigint": "long", "int": "int"}.get(kind, kind) for name, kind in COLUMNS.items()}
    ids = {value["name"]: value["id"] for value in fields}
    specs = [
        spec
        for spec in metadata.get("partition-specs", [])
        if spec["spec-id"] == metadata.get("default-spec-id")
    ]
    if len(specs) != 1:
        raise ValueError("iceberg_partition_spec_missing")
    partitions = {(part["source-id"], part["transform"], part["name"]) for part in specs[0]["fields"]}
    wanted = {
        (ids.get("observed_at"), "day", "observed_at_day"),
        (ids.get("user_id"), "identity", "user_id"),
        (ids.get("namespace_id"), "identity", "namespace_id"),
    }
    if (
        metadata.get("format-version") != 2
        or metadata.get("location", "").rstrip("/") != LOCATION.rstrip("/")
        or actual != expected
        or len(fields) != len(expected)
        or len({field["id"] for field in fields}) != len(fields)
        or partitions != wanted
        or len(specs[0]["fields"]) != 3
        or metadata.get("properties", {}).get("write.format.default") != "parquet"
        or metadata.get("properties", {}).get("write.parquet.compression-codec") != "zstd"
        or metadata.get("snapshots")
        or metadata.get("current-snapshot-id") not in {None, -1}
    ):
        raise ValueError("iceberg_metadata_not_expected_empty_v2_table")
    fresh = session.client("glue").get_table(DatabaseName="connectivity_copilot", Name="proxy_events")[
        "Table"
    ]
    if fresh.get("Parameters", {}).get("metadata_location") != params["metadata_location"]:
        raise ValueError("iceberg_metadata_pointer_changed_during_read")
    if response.get("VersionId") in {None, "", "null"}:
        raise ValueError("versioned_iceberg_metadata_required")
    return {
        "metadata_key": key,
        "metadata_sha256": hashlib.sha256(data).hexdigest(),
        "metadata_version_id": response.get("VersionId"),
        "format_version": 2,
        "partitions": sorted([list(item) for item in partitions]),
        "empty_snapshots": True,
    }


def verify_inert(session, receipt):
    desired = receipt["desired"]
    state = stack(session)
    if (
        state is None
        or state["status"] != "CREATE_COMPLETE"
        or live_template(session.client("cloudformation"), STACK) != desired
    ):
        raise ValueError("proxy_stack_not_exact_complete_plan")
    present = collision_check(session, desired, state)
    named_types = {
        "AWS::Lambda::Function",
        "AWS::IAM::Role",
        "AWS::IAM::ManagedPolicy",
        "AWS::Logs::LogGroup",
        "AWS::SQS::Queue",
        "AWS::Events::Rule",
        "AWS::Glue::Table",
    }
    if set(present) != {name for name, value in desired["Resources"].items() if value["Type"] in named_types}:
        raise ValueError("named_proxy_resource_missing")
    lam, iam = session.client("lambda"), session.client("iam")
    for kind in ROLES:
        prefix, name = "Proxy" + kind.title(), "connectivity-copilot-proxy-" + kind
        fn = lam.get_function_configuration(FunctionName=name)
        expected = desired["Resources"][prefix + "Function"]["Properties"]
        concurrency = lam.get_function_concurrency(FunctionName=name)
        if (
            concurrency.get("ReservedConcurrentExecutions") != 0
            or fn.get("Handler") != expected["Handler"]
            or fn.get("State") != "Active"
            or fn.get("LastUpdateStatus") != "Successful"
            or fn.get("Role") != f"arn:aws:iam::{ACCOUNT}:role/{name}"
            or any(fn.get(key) != expected[key] for key in ("Runtime", "Timeout", "MemorySize"))
            or fn.get("Environment", {}).get("Variables")
            != {
                **expected["Environment"]["Variables"],
                **(
                    {
                        "PROXY_JOBS_QUEUE_URL": session.client("sqs").get_queue_url(
                            QueueName="connectivity-copilot-proxy-jobs", QueueOwnerAWSAccountId=ACCOUNT
                        )["QueueUrl"]
                    }
                    if kind == "dispatcher"
                    else {}
                ),
            }
            or fn.get("CodeSha256") != base64.b64encode(bytes.fromhex(receipt["artifact"]["sha256"])).decode()
        ):
            raise ValueError("proxy_function_not_inert_exact_artifact")
        role = iam.get_role(RoleName=name)["Role"]
        arn = f"arn:aws:iam::{ACCOUNT}:policy/{name}-boundary"
        if (
            role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn") != arn
            or document(role["AssumeRolePolicyDocument"])
            != desired["Resources"][prefix + "Role"]["Properties"]["AssumeRolePolicyDocument"]
        ):
            raise ValueError("proxy_role_boundary_or_trust_mismatch")
        attached = [
            item
            for page in iam.get_paginator("list_attached_role_policies").paginate(RoleName=name)
            for item in page.get("AttachedPolicies", [])
        ]
        names = [
            item
            for page in iam.get_paginator("list_role_policies").paginate(RoleName=name)
            for item in page.get("PolicyNames", [])
        ]
        expected_policies = {
            value["PolicyName"]: value["PolicyDocument"]
            for value in desired["Resources"][prefix + "Role"]["Properties"]["Policies"]
        }
        if attached or set(names) != set(expected_policies) or len(names) != len(expected_policies):
            raise ValueError("proxy_role_policy_names_drift")
        for policy_name, policy in expected_policies.items():
            if (
                document(iam.get_role_policy(RoleName=name, PolicyName=policy_name)["PolicyDocument"])
                != policy
            ):
                raise ValueError("proxy_inline_policy_drift")
        version = iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"]
        boundary_doc = document(
            iam.get_policy_version(PolicyArn=arn, VersionId=version)["PolicyVersion"]["Document"]
        )
        if (
            boundary_doc != desired["Resources"][prefix + "Boundary"]["Properties"]["PolicyDocument"]
            or iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"] != version
        ):
            raise ValueError("proxy_boundary_document_drift")
    for kind in ("dispatcher", "purge"):
        if (
            session.client("events").describe_rule(Name="connectivity-copilot-proxy-" + kind)["State"]
            != "DISABLED"
        ):
            raise ValueError("proxy_rule_activated")
    mappings = [
        item
        for page in lam.get_paginator("list_event_source_mappings").paginate(
            FunctionName="connectivity-copilot-proxy-consumer"
        )
        for item in page.get("EventSourceMappings", [])
    ]
    if len(mappings) != 1 or mappings[0]["State"] != "Disabled":
        raise ValueError("proxy_consumer_mapping_not_disabled")
    ownership = owned_resources(session, state, desired)
    if set(ownership) != set(desired["Resources"]):
        raise ValueError("incomplete_proxy_resource_ownership")
    for logical, name in [
        ("ProxyJobsQueue", "connectivity-copilot-proxy-jobs"),
        ("ProxyDeadLetterQueue", "connectivity-copilot-proxy-dlq"),
    ]:
        attrs = session.client("sqs").get_queue_attributes(
            QueueUrl=ownership[logical], AttributeNames=["All"]
        )["Attributes"]
        expected_queue = desired["Resources"][logical]["Properties"]
        if (
            attrs.get("SqsManagedSseEnabled") != "true"
            or attrs.get("Policy")
            or attrs.get("MessageRetentionPeriod") != str(expected_queue["MessageRetentionPeriod"])
            or any(
                attrs.get(key) is None or int(attrs[key]) != 0
                for key in (
                    "ApproximateNumberOfMessages",
                    "ApproximateNumberOfMessagesNotVisible",
                    "ApproximateNumberOfMessagesDelayed",
                )
            )
        ):
            raise ValueError("queue_not_empty_private_encrypted_plan")
        if logical == "ProxyJobsQueue":
            redrive = json.loads(attrs.get("RedrivePolicy", "{}"))
            if (
                attrs.get("VisibilityTimeout") != "5400"
                or redrive.get("maxReceiveCount") not in {5, "5"}
                or redrive.get("deadLetterTargetArn")
                != f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-proxy-dlq"
            ):
                raise ValueError("jobs_queue_redrive_or_visibility_drift")
    integrations = {
        physical
        for logical, physical in owned_resources(session, state, desired).items()
        if logical == "ProxyIngressIntegration"
    }
    for page in session.client("apigatewayv2").get_paginator("get_routes").paginate(ApiId=API):
        if any(
            route.get("Target", "").removeprefix("integrations/") in integrations
            or route.get("RouteKey", "").startswith(("POST /v1/ingest/", "ANY /v1/ingest/"))
            for route in page.get("Items", [])
        ):
            raise ValueError("proxy_ingest_route_activated")
    engine_guard(session)
    return {"state": state, "inert": True, "iceberg": verify_iceberg(session)}


def prepare(session, release_path, receipt_path, *, root=ROOT, sleep=time.sleep):
    identity(session)
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ValueError("receipt_exists_choose_new_path")
    source = source_pin(root)
    artifact_value = artifact(session, release_path, root=root)
    desired = build(artifact_value, root)
    current = stack(session)
    if current is not None:
        raise ValueError("proxy_stack_already_exists_use_its_original_receipt_for_recovery")
    collision_check(session, desired)
    engine_guard(session)
    reviewed = review(session, desired)
    body = json.dumps(desired, separators=(",", ":"))
    if len(body.encode()) > 51200:
        raise ValueError("inline_template_size_limit")
    if stack(session) is not None or source_pin(root) != source:
        raise ValueError("source_or_stack_changed_before_proxy_prepare")
    collision_check(session, desired)
    nonce = uuid.uuid4().hex
    receipt = {
        "schema_version": "inactive-proxy-1",
        "status": "preparing",
        "source": source,
        "artifact_receipt": str(release_path.resolve()),
        "artifact": artifact_value,
        "desired": desired,
        "template_sha256": digest(desired),
        "review": reviewed,
        "change_set": "inactive-proxy-" + nonce,
        "execution_intent": False,
        "create_token": nonce,
        "absence_verified": True,
    }
    save(receipt_path, receipt)
    cfn = session.client("cloudformation")
    response = cfn.create_change_set(
        StackName=STACK,
        ChangeSetName=receipt["change_set"],
        ChangeSetType="CREATE",
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        ClientToken=nonce,
    )
    receipt.update(change_set=response["Id"], stack_id=response["StackId"])
    save(receipt_path, receipt)
    for _ in range(30):
        status, _ = all_changes(cfn, receipt["change_set"], receipt["stack_id"])
        progress("prepare", status["Status"])
        if status["Status"] == "CREATE_COMPLETE":
            break
        if status["Status"] not in {"CREATE_PENDING", "CREATE_IN_PROGRESS"}:
            raise ValueError("proxy_changeset_creation_failed")
        sleep(2)
    else:
        raise TimeoutError("proxy_changeset_not_ready_receipt_preserved")
    status, receipt["changes_sha256"] = checked_changes(session, receipt)
    state = stack(session)
    if (
        status["ExecutionStatus"] != "AVAILABLE"
        or state is None
        or state["stack_id"] != receipt["stack_id"]
        or state["status"] != "REVIEW_IN_PROGRESS"
    ):
        raise ValueError("proxy_preview_not_inert_review_state")
    if source_pin(root) != source:
        raise ValueError("source_changed_during_prepare")
    collision_check(session, desired, state)
    receipt.update(status="prepared", review_state=state)
    save(receipt_path, receipt)
    return receipt


def progress(phase, status):
    print(json.dumps({"operation": "inactive-proxy", "phase": phase, "status": status}), flush=True)


def execute(session, receipt_path, *, root=ROOT, sleep=time.sleep):
    identity(session)
    if receipt_path.is_symlink() or receipt_path.stat().st_mode & 0o077:
        raise ValueError("private_receipt_required")
    receipt = json.loads(receipt_path.read_text())
    if receipt.get("schema_version") != "inactive-proxy-1" or receipt.get("status") not in {
        "prepared",
        "executing",
        "complete",
    }:
        raise ValueError("prepared_proxy_receipt_required")
    if source_pin(root) != receipt["source"]:
        raise ValueError("source_changed_since_proxy_prepare")
    artifact_value = artifact(session, Path(receipt["artifact_receipt"]), root=root)
    desired = build(artifact_value, root)
    if (
        artifact_value != receipt["artifact"]
        or desired != receipt["desired"]
        or digest(desired) != receipt["template_sha256"]
    ):
        raise ValueError("saved_proxy_plan_or_artifact_changed")
    engine_guard(session)
    if receipt["status"] == "complete":
        final = verify_inert(session, receipt)
        if final["state"] != receipt["verified"]["state"]:
            raise ValueError("completed_proxy_stack_changed")
        return receipt
    reviewed = review(session, desired)
    if reviewed["policy_hashes"] != receipt["review"]["policy_hashes"]:
        raise ValueError("proxy_policy_hash_changed")
    status, changes_hash = checked_changes(session, receipt)
    if changes_hash != receipt["changes_sha256"]:
        raise ValueError("proxy_change_pages_changed")
    state = stack(session)
    if state is None or state["stack_id"] != receipt["stack_id"]:
        raise ValueError("proxy_stack_identity_changed")
    collision_check(session, desired, state)
    if status["ExecutionStatus"] == "AVAILABLE":
        if state != receipt["review_state"]:
            raise ValueError("proxy_preview_nonce_changed")
        if source_pin(root) != receipt["source"]:
            raise ValueError("source_changed_before_proxy_execution")
        receipt.update(
            status="executing",
            execution_intent=True,
            execute_token="execute-" + hashlib.sha256(receipt["change_set"].encode()).hexdigest(),
        )
        save(receipt_path, receipt)
        session.client("cloudformation").execute_change_set(
            ChangeSetName=receipt["change_set"],
            StackName=receipt["stack_id"],
            ClientRequestToken=receipt["execute_token"],
            DisableRollback=False,
        )
    elif not receipt["execution_intent"] or status["ExecutionStatus"] not in {
        "EXECUTE_IN_PROGRESS",
        "EXECUTE_COMPLETE",
    }:
        raise ValueError("unexpected_proxy_execution_state")
    for _ in range(180):
        current = stack(session)
        if current is None or current["stack_id"] != receipt["stack_id"]:
            raise ValueError("proxy_stack_disappeared")
        progress("execute", current["status"])
        if current["status"] == "CREATE_COMPLETE":
            break
        if current["status"] != "CREATE_IN_PROGRESS":
            raise ValueError("proxy_stack_creation_failed_or_rolled_back")
        sleep(5)
    else:
        raise TimeoutError("proxy_creation_in_progress_resume_same_receipt")
    status, final_hash = checked_changes(session, receipt)
    if status["ExecutionStatus"] != "EXECUTE_COMPLETE" or final_hash != receipt["changes_sha256"]:
        raise ValueError("proxy_changeset_execution_incomplete")
    receipt.update(status="complete", verified=verify_inert(session, receipt))
    save(receipt_path, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "execute"])
    parser.add_argument(
        "--artifact-receipt", type=Path, help="prepare: receipt with verified uploaded lambda version"
    )
    parser.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "prepare" and not args.artifact_receipt:
        parser.error("prepare requires --artifact-receipt")
    session = boto3.Session(region_name=REGION)
    session._session.set_default_client_config(
        Config(connect_timeout=5, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 3})
    )
    result = (
        prepare(session, args.artifact_receipt, args.receipt)
        if args.action == "prepare"
        else execute(session, args.receipt)
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "receipt": str(args.receipt),
                "stack_id": result.get("stack_id"),
                "inert": result.get("verified", {}).get("inert", False),
            }
        )
    )


if __name__ == "__main__":
    main()
