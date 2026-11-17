"""Control-plane fake only: never creates boto3 clients or calls AWS."""

import base64
import copy
import fnmatch
import io
import json
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from scripts import apply_inactive_proxy as runner

ARTIFACT = {
    "file": "/synthetic/lambda.zip",
    "kind": "lambda",
    "sha256": "a" * 64,
    "key": "artifacts/phase2/lambda-" + "a" * 64 + ".zip",
    "version_id": "immutable-version",
}


def missing(code):
    raise ClientError({"Error": {"Code": code, "Message": "Stack does not exist"}}, "FakeRead")


class Pages:
    def __init__(self, function):
        self.function = function

    def paginate(self, **kwargs):
        yield from self.function(**kwargs)


class Cloud:
    region_name = "us-east-1"

    def __init__(self):
        self.state = None
        self.desired = None
        self.create_calls, self.execute_calls, self.simulations = [], [], []
        self.change_id = f"arn:aws:cloudformation:us-east-1:{runner.ACCOUNT}:changeSet/inactive-proxy/id"
        self.stack_id = f"arn:aws:cloudformation:us-east-1:{runner.ACCOUNT}:stack/{runner.STACK}/id"
        self.execution = "AVAILABLE"
        self.lost_ack = False
        self.collision = False
        self.orphan = False
        self.security_warning = False
        self.extra_change = False
        self.route = False
        self.concurrency = 0
        self.engine = "Athena engine version 3"
        self.metadata = None

    def client(self, name):
        return self

    def get_caller_identity(self):
        return {"Account": runner.ACCOUNT}

    def describe_stacks(self, **kwargs):
        if self.state is None:
            return missing("ValidationError")
        return {
            "Stacks": [
                {
                    "StackName": runner.STACK,
                    "StackId": self.stack_id,
                    "StackStatus": self.state,
                    "CreationTime": "creation",
                    "LastUpdatedTime": self.state,
                }
            ]
        }

    def get_template(self, **kwargs):
        assert "ChangeSetName" in kwargs or self.state != "REVIEW_IN_PROGRESS"
        return {"TemplateBody": self.desired}

    def create_change_set(self, **kwargs):
        assert kwargs["ChangeSetType"] == "CREATE"
        self.create_calls.append(kwargs)
        self.desired = json.loads(kwargs["TemplateBody"])
        self.state = "REVIEW_IN_PROGRESS"
        return {"Id": self.change_id, "StackId": self.stack_id}

    def execute_change_set(self, **kwargs):
        assert kwargs["DisableRollback"] is False
        self.execute_calls.append(kwargs)
        self.state, self.execution = "CREATE_COMPLETE", "EXECUTE_COMPLETE"
        if self.lost_ack:
            self.lost_ack = False
            raise TimeoutError("lost acknowledgement")

    def physical(self, name, value):
        props, kind = value["Properties"], value["Type"]
        if kind == "AWS::Lambda::Function":
            return props["FunctionName"]
        if kind == "AWS::IAM::Role":
            return props["RoleName"]
        if kind == "AWS::IAM::ManagedPolicy":
            return f"arn:aws:iam::{runner.ACCOUNT}:policy/" + props["ManagedPolicyName"]
        if kind == "AWS::SQS::Queue":
            return "https://sqs.us-east-1.amazonaws.com/" + runner.ACCOUNT + "/" + props["QueueName"]
        if kind == "AWS::Logs::LogGroup":
            return props["LogGroupName"]
        if kind == "AWS::Glue::Table":
            return props["Name"]
        if kind == "AWS::Events::Rule":
            return props["Name"]
        return name + "-physical"

    def get_paginator(self, name):
        def pages(**kwargs):
            if name == "validate_policy":
                return [
                    {"findings": []},
                    {"findings": [{"findingType": "SECURITY_WARNING"}] if self.security_warning else []},
                ]
            if name == "describe_change_set":
                values = [
                    {
                        "ResourceChange": {
                            "LogicalResourceId": logical,
                            "ResourceType": value["Type"],
                            "Action": "Add",
                        }
                    }
                    for logical, value in self.desired["Resources"].items()
                ]
                if self.extra_change:
                    values.append(
                        {
                            "ResourceChange": {
                                "LogicalResourceId": "ProxyUnreviewed",
                                "Action": "Add",
                                "ResourceType": "AWS::IAM::Role",
                            }
                        }
                    )
                header = {
                    "ChangeSetId": self.change_id,
                    "StackId": self.stack_id,
                    "Status": "CREATE_COMPLETE",
                    "ExecutionStatus": self.execution,
                }
                return [{**header, "Changes": values[:10]}, {**header, "Changes": values[10:]}]
            if name == "describe_log_groups":
                return [
                    {
                        "logGroups": []
                        if self.state != "CREATE_COMPLETE"
                        else [{"logGroupName": kwargs["logGroupNamePrefix"], "retentionInDays": 14}]
                    }
                ]
            if name == "list_stack_resources":
                return [
                    {
                        "StackResourceSummaries": [
                            {
                                "LogicalResourceId": logical,
                                "ResourceType": value["Type"],
                                "PhysicalResourceId": self.physical(logical, value),
                            }
                            for logical, value in self.desired["Resources"].items()
                        ]
                    }
                ]
            if name == "list_attached_role_policies":
                return [{"AttachedPolicies": []}]
            if name == "list_role_policies":
                return [
                    {"PolicyNames": ["AutopilotGenerated"]},
                    {"PolicyNames": ["SqlAndPlatformDependencies"]},
                ]
            if name == "list_event_source_mappings":
                return [{"EventSourceMappings": [{"State": "Disabled"}]}]
            if name == "get_routes":
                return [
                    {
                        "Items": [
                            {"RouteKey": "POST /v1/ingest/proxy-events", "Target": "integrations/foreign"}
                        ]
                        if self.route
                        else []
                    }
                ]
            raise AssertionError(name)

        return Pages(pages)

    def simulate_custom_policy(self, **kwargs):
        self.simulations.append(kwargs)
        action, resource = kwargs["ActionNames"][0], kwargs["ResourceArns"][0]
        context = {
            entry["ContextKeyName"]: entry["ContextKeyValues"][0]
            for entry in kwargs.get("ContextEntries", [])
        }
        if "kms:ViaService" not in context:
            return {
                "EvaluationResults": [
                    {"EvalDecision": "implicitDeny", "MissingContextValues": ["kms:ViaService"]}
                ]
            }
        assert set(context) == {"kms:ViaService", "s3:prefix"}
        cap = json.loads(kwargs["PermissionsBoundaryPolicyInputList"][0])
        allowed = False
        for statement in cap["Statement"]:
            resources = statement["Resource"]
            if isinstance(resources, str):
                resources = [resources]
            if action in statement["Action"] and any(
                fnmatch.fnmatchcase(resource, pattern) for pattern in resources
            ):
                conditions = statement.get("Condition", {})
                matched = True
                for operator, keys in conditions.items():
                    for key, patterns in keys.items():
                        if isinstance(patterns, str):
                            patterns = [patterns]
                        if operator == "StringLike":
                            matched &= any(
                                fnmatch.fnmatchcase(context.get(key, ""), pattern) for pattern in patterns
                            )
                        elif operator == "StringEquals":
                            matched &= context.get(key) in patterns
                        else:
                            raise AssertionError(operator)
                allowed |= matched
        return {"EvaluationResults": [{"EvalDecision": "allowed" if allowed else "implicitDeny"}]}

    def get_work_group(self, **kwargs):
        return {
            "WorkGroup": {
                "State": "ENABLED",
                "Configuration": {
                    "EnforceWorkGroupConfiguration": True,
                    "EngineVersion": {"EffectiveEngineVersion": self.engine},
                    "BytesScannedCutoffPerQuery": 100000000,
                },
            }
        }

    def get_function_configuration(self, **kwargs):
        name = kwargs["FunctionName"]
        if self.collision or self.state == "CREATE_COMPLETE":
            if self.desired is None:
                return {"FunctionName": name}
            kind = name.removeprefix("connectivity-copilot-proxy-")
            props = copy.deepcopy(
                self.desired["Resources"]["Proxy" + kind.title() + "Function"]["Properties"]
            )
            props["Role"] = f"arn:aws:iam::{runner.ACCOUNT}:role/" + name
            if kind == "dispatcher":
                props["Environment"]["Variables"]["PROXY_JOBS_QUEUE_URL"] = self.get_queue_url(
                    QueueName="connectivity-copilot-proxy-jobs"
                )["QueueUrl"]
            props["State"], props["LastUpdateStatus"] = "Active", "Successful"
            props["CodeSha256"] = base64.b64encode(bytes.fromhex(ARTIFACT["sha256"])).decode()
            return props
        return missing("ResourceNotFoundException")

    def get_function_concurrency(self, **kwargs):
        return {"ReservedConcurrentExecutions": self.concurrency}

    def get_role(self, **kwargs):
        if self.state != "CREATE_COMPLETE":
            return missing("NoSuchEntity")
        kind = kwargs["RoleName"].removeprefix("connectivity-copilot-proxy-")
        role = copy.deepcopy(self.desired["Resources"]["Proxy" + kind.title() + "Role"]["Properties"])
        role["PermissionsBoundary"] = {
            "PermissionsBoundaryArn": f"arn:aws:iam::{runner.ACCOUNT}:policy/"
            + kwargs["RoleName"]
            + "-boundary"
        }
        return {"Role": role}

    def get_policy(self, **kwargs):
        if self.state != "CREATE_COMPLETE":
            return missing("NoSuchEntity")
        return {"Policy": {"Arn": kwargs["PolicyArn"], "DefaultVersionId": "v1"}}

    def get_policy_version(self, **kwargs):
        kind = kwargs["PolicyArn"].split("proxy-")[1].removesuffix("-boundary")
        return {
            "PolicyVersion": {
                "Document": self.desired["Resources"]["Proxy" + kind.title() + "Boundary"]["Properties"][
                    "PolicyDocument"
                ]
            }
        }

    def get_role_policy(self, **kwargs):
        kind = kwargs["RoleName"].removeprefix("connectivity-copilot-proxy-")
        values = self.desired["Resources"]["Proxy" + kind.title() + "Role"]["Properties"]["Policies"]
        return {
            "PolicyDocument": next(
                value["PolicyDocument"] for value in values if value["PolicyName"] == kwargs["PolicyName"]
            )
        }

    def get_queue_url(self, **kwargs):
        if self.state != "CREATE_COMPLETE":
            return missing("AWS.SimpleQueueService.NonExistentQueue")
        return {
            "QueueUrl": "https://sqs.us-east-1.amazonaws.com/" + runner.ACCOUNT + "/" + kwargs["QueueName"]
        }

    def get_queue_attributes(self, **kwargs):
        dlq = kwargs["QueueUrl"].endswith("-dlq")
        return {
            "Attributes": {
                "SqsManagedSseEnabled": "true",
                "ApproximateNumberOfMessages": "0",
                "ApproximateNumberOfMessagesNotVisible": "0",
                "ApproximateNumberOfMessagesDelayed": "0",
                "MessageRetentionPeriod": "1209600" if dlq else "345600",
                "VisibilityTimeout": "5400",
                "RedrivePolicy": json.dumps(
                    {
                        "maxReceiveCount": 5,
                        "deadLetterTargetArn": f"arn:aws:sqs:us-east-1:{runner.ACCOUNT}:connectivity-copilot-proxy-dlq",
                    }
                ),
            }
        }

    def describe_rule(self, **kwargs):
        if self.state != "CREATE_COMPLETE":
            return missing("ResourceNotFoundException")
        return {"Name": kwargs["Name"], "State": "DISABLED"}

    def get_table(self, **kwargs):
        if self.state != "CREATE_COMPLETE":
            return missing("EntityNotFoundException")
        return {
            "Table": {
                "Name": "proxy_events",
                "StorageDescriptor": {
                    "Columns": [{"Name": k, "Type": v} for k, v in runner.COLUMNS.items()],
                    "Location": runner.LOCATION,
                },
                "Parameters": {
                    "table_type": "ICEBERG",
                    "metadata_location": "s3://"
                    + runner.BUCKET
                    + "/warehouse/proxy_events/metadata/initial.json",
                },
            }
        }

    def list_objects_v2(self, **kwargs):
        return {"Contents": [{"Key": "orphan"}] if self.orphan else []}

    def get_object(self, **kwargs):
        fields = [
            {"id": i, "name": name, "type": {"bigint": "long"}.get(kind, kind)}
            for i, (name, kind) in enumerate(runner.COLUMNS.items(), 1)
        ]
        ids = {field["name"]: field["id"] for field in fields}
        metadata = {
            "format-version": 2,
            "location": runner.LOCATION,
            "current-schema-id": 0,
            "schemas": [{"schema-id": 0, "fields": fields}],
            "default-spec-id": 0,
            "partition-specs": [
                {
                    "spec-id": 0,
                    "fields": [
                        {"source-id": ids[name], "transform": transform, "name": partition}
                        for name, transform, partition in [
                            ("observed_at", "day", "observed_at_day"),
                            ("user_id", "identity", "user_id"),
                            ("namespace_id", "identity", "namespace_id"),
                        ]
                    ],
                }
            ],
            "properties": {"write.format.default": "parquet", "write.parquet.compression-codec": "zstd"},
        }
        if self.metadata is not None:
            metadata.update(self.metadata)
        return {"Body": io.BytesIO(json.dumps(metadata).encode()), "VersionId": "metadata-version"}


@pytest.fixture
def environment(monkeypatch, tmp_path):
    cloud = Cloud()
    monkeypatch.setattr(runner, "source_pin", lambda root: {"commit": "source", "tree_sha256": "pin"})
    monkeypatch.setattr(runner, "artifact", lambda *args, **kwargs: copy.deepcopy(ARTIFACT))
    release = tmp_path / "artifact-receipt.json"
    release.write_text("{}")
    return cloud, release, tmp_path / "receipt.json"


def test_prepare_execute_real_generated_template_stays_inert_and_100_context_cases(environment):
    cloud, release, path = environment
    prepared = runner.prepare(cloud, release, path)
    assert prepared["status"] == "prepared" and cloud.state == "REVIEW_IN_PROGRESS"
    assert len(prepared["review"]["checks"]) == 100 and not cloud.execute_calls
    assert path.stat().st_mode & 0o777 == 0o600
    result = runner.execute(cloud, path)
    assert result["status"] == "complete" and result["verified"]["inert"]
    assert result["verified"]["iceberg"]["empty_snapshots"]
    assert len(cloud.execute_calls) == 1
    assert runner.execute(cloud, path)["status"] == "complete"
    assert len(cloud.execute_calls) == 1


def test_lost_execution_ack_is_resumable_without_another_execute(environment):
    cloud, release, path = environment
    runner.prepare(cloud, release, path)
    cloud.lost_ack = True
    with pytest.raises(TimeoutError):
        runner.execute(cloud, path)
    assert json.loads(path.read_text())["execution_intent"]
    assert runner.execute(cloud, path)["status"] == "complete"
    assert len(cloud.execute_calls) == 1


@pytest.mark.parametrize("failure", ["collision", "orphan", "warning", "engine"])
def test_prepare_rejects_unowned_resources_prefix_findings_or_engine(environment, failure):
    cloud, release, path = environment
    if failure == "warning":
        cloud.security_warning = True
    elif failure == "engine":
        cloud.engine = "Athena engine version 2"
    else:
        setattr(cloud, failure, True)
    with pytest.raises(ValueError):
        runner.prepare(cloud, release, path)
    assert not cloud.create_calls


def test_unknown_proxy_addition_on_later_page_rejected(environment):
    cloud, release, path = environment
    cloud.extra_change = True
    with pytest.raises(ValueError, match="unexpected_proxy_changeset"):
        runner.prepare(cloud, release, path)
    assert not cloud.execute_calls


@pytest.mark.parametrize("drift", ["source", "policy", "changes", "template", "nonce"])
def test_execute_rechecks_all_pins_before_mutation(environment, monkeypatch, drift):
    cloud, release, path = environment
    runner.prepare(cloud, release, path)
    if drift == "source":
        monkeypatch.setattr(runner, "source_pin", lambda root: {"commit": "other"})
    elif drift == "policy":
        receipt = json.loads(path.read_text())
        receipt["review"]["policy_hashes"] = {}
        runner.save(path, receipt)
    elif drift == "changes":
        cloud.extra_change = True
    elif drift == "template":
        cloud.desired["Description"] += " drift"
    else:
        cloud.state = "CREATE_IN_PROGRESS"
    with pytest.raises(ValueError):
        runner.execute(cloud, path)
    assert not cloud.execute_calls


@pytest.mark.parametrize("failure", ["concurrency", "route", "metadata"])
def test_post_create_activation_or_nonempty_metadata_prevents_completion(environment, failure):
    cloud, release, path = environment
    runner.prepare(cloud, release, path)
    if failure == "concurrency":
        cloud.concurrency = 1
    elif failure == "route":
        cloud.route = True
    else:
        cloud.metadata = {"snapshots": [{"snapshot-id": 1}]}
    with pytest.raises(ValueError):
        runner.execute(cloud, path)
    assert json.loads(path.read_text())["status"] == "executing"


@pytest.mark.parametrize("method", ["get_role", "get_policy", "get_queue_url", "get_table", "describe_rule"])
def test_each_named_collision_fails_closed_before_create(environment, monkeypatch, method):
    cloud, release, path = environment

    def existing(**kwargs):
        if method == "get_role":
            return {"Role": {"RoleName": kwargs["RoleName"]}}
        if method == "get_policy":
            return {"Policy": {"Arn": kwargs["PolicyArn"]}}
        if method == "get_queue_url":
            return {
                "QueueUrl": "https://sqs.us-east-1.amazonaws.com/"
                + runner.ACCOUNT
                + "/"
                + kwargs["QueueName"]
            }
        if method == "get_table":
            return {"Table": {"Name": "proxy_events"}}
        return {"Name": kwargs["Name"]}

    monkeypatch.setattr(cloud, method, existing)
    with pytest.raises(ValueError, match="unowned_named_resource_collision"):
        runner.prepare(cloud, release, path)
    assert not cloud.create_calls


@pytest.mark.parametrize(
    "metadata",
    [
        {"format-version": 1},
        {"partition-specs": []},
        {"properties": {"write.format.default": "avro"}},
        {"location": "s3://foreign-bucket/"},
        {"schemas": []},
    ],
)
def test_iceberg_metadata_requires_exact_empty_format_schema_and_partitions(environment, metadata):
    cloud, release, path = environment
    runner.prepare(cloud, release, path)
    cloud.metadata = metadata
    with pytest.raises(ValueError):
        runner.execute(cloud, path)
    assert json.loads(path.read_text())["status"] == "executing"


def test_incomplete_unknown_simulation_never_counts_as_expected_deny(environment, monkeypatch):
    cloud, release, path = environment
    monkeypatch.setattr(
        cloud, "simulate_custom_policy", lambda **kwargs: {"EvaluationResults": [{"EvalDecision": "unknown"}]}
    )
    with pytest.raises(ValueError, match="simulation_failed"):
        runner.prepare(cloud, release, path)
    assert not cloud.create_calls


def test_missing_service_permission_is_not_mistaken_for_absence(environment, monkeypatch):
    cloud, release, path = environment
    monkeypatch.setattr(cloud, "get_role", lambda **kwargs: missing("AccessDenied"))
    with pytest.raises(ClientError):
        runner.prepare(cloud, release, path)
    assert not cloud.create_calls


def test_artifact_verifies_real_local_source_and_remote_pinned_and_latest_versions(tmp_path, monkeypatch):
    path = tmp_path / "release.json"
    path.write_text(json.dumps({"artifacts": {"lambda": ARTIFACT}}))
    calls = []
    monkeypatch.setattr(runner, "verify_zip", lambda value, **kwargs: calls.append(("zip", value["sha256"])))

    def remote(s3, key, sha, version):
        calls.append(("remote", key, sha, version))
        return ARTIFACT["version_id"]

    monkeypatch.setattr(runner, "verify_remote", remote)
    s3 = SimpleNamespace(get_bucket_versioning=lambda **kwargs: {"Status": "Enabled"})
    session = SimpleNamespace(client=lambda name: s3)
    assert runner.artifact(session, path, root=tmp_path) == ARTIFACT
    assert calls[0] == ("zip", ARTIFACT["sha256"])
    assert [call[-1] for call in calls[1:]] == [ARTIFACT["version_id"], None]
    monkeypatch.setattr(runner, "verify_remote", lambda *args: "different-version")
    with pytest.raises(ValueError, match="version_changed"):
        runner.artifact(session, path, root=tmp_path)


def test_existing_stack_and_unknown_snapshot_are_not_adopted(environment):
    cloud, release, path = environment
    cloud.state = "CREATE_COMPLETE"
    with pytest.raises(ValueError, match="already_exists"):
        runner.prepare(cloud, release, path)
    assert not cloud.create_calls


def test_adversarial_context_matrix_covers_condition_satisfying_service_and_prefix_cases(environment):
    cloud, _, _ = environment
    desired = runner.build(ARTIFACT, runner.ROOT)
    result = runner.review(cloud, desired)
    assert result["passed"] and result["expected_checks"] == 100
    assert len(result["checks"]) == len(cloud.simulations) == 100
    assert result["context_strategy"] == "adversarial_static_complete_not_actual_request_context"
    for role in runner.ROLES:
        own = [check for check in result["checks"] if check["role"] == role]
        for action in ("kms:Decrypt", "kms:GenerateDataKey", "iam:PassRole"):
            checks = [check for check in own if check["action"] == action]
            assert len(checks) == 3
            assert all(check["decision"] != "allowed" for check in checks)
            via = {
                next(
                    ctx["ContextKeyValues"][0]
                    for ctx in check["context"]
                    if ctx["ContextKeyName"] == "kms:ViaService"
                )
                for check in checks
            }
            assert via == {f"{service}.us-east-1.amazonaws.com" for service in ("s3", "dynamodb", "sqs")}
        artifact_checks = [check for check in own if check["case_id"].startswith("artifact-deny")]
        assert len(artifact_checks) == 3 and all(check["expected"] == "denied" for check in artifact_checks)
        prefixes = [check for check in own if check["action"] == "s3:ListBucket"]
        assert len(prefixes) == 8
        assert sum(check["decision"] == "allowed" for check in prefixes) == (
            4 if role in {"consumer", "purge"} else 0
        )


@pytest.mark.parametrize("location", ["top", "evaluation", "resource"])
@pytest.mark.parametrize("missing_key", ["kms:ViaService", "s3:prefix", "unknown:Context"])
def test_any_remaining_missing_context_is_fail_closed(environment, monkeypatch, location, missing_key):
    cloud, _, _ = environment

    def missing_context(**kwargs):
        # Even a missing known key that was explicitly supplied cannot be excused.
        assert {item["ContextKeyName"] for item in kwargs["ContextEntries"]} == {
            "kms:ViaService",
            "s3:prefix",
        }
        result = {"EvaluationResults": [{"EvalDecision": "implicitDeny"}]}
        if location == "top":
            result["MissingContextValues"] = [missing_key]
        elif location == "evaluation":
            result["EvaluationResults"][0]["MissingContextValues"] = [missing_key]
        else:
            result["EvaluationResults"][0]["ResourceSpecificResults"] = [
                {"MissingContextValues": [missing_key]}
            ]
        return result

    monkeypatch.setattr(cloud, "simulate_custom_policy", missing_context)
    with pytest.raises(ValueError, match="incomplete_policy_simulation"):
        runner.review(cloud, runner.build(ARTIFACT, runner.ROOT))
    assert not cloud.create_calls


def test_new_unknown_policy_context_key_requires_explicit_review(environment):
    cloud, _, _ = environment
    desired = runner.build(ARTIFACT, runner.ROOT)
    desired["Resources"]["ProxyIngestBoundary"]["Properties"]["PolicyDocument"]["Statement"][0][
        "Condition"
    ] = {"StringEquals": {"unknown:Context": "invented"}}
    with pytest.raises(ValueError, match="unreviewed_simulation_context_key"):
        runner.review(cloud, desired)
    assert not cloud.simulations


def test_adversarial_kms_contexts_include_every_generated_condition_match(environment):
    cloud, _, _ = environment
    desired = runner.build(ARTIFACT, runner.ROOT)
    generated = desired["Resources"]["ProxyIngestRole"]["Properties"]["Policies"][0]["PolicyDocument"]
    cases = runner.simulation_cases()
    for statement in generated["Statement"]:
        values = statement.get("Condition", {}).get("StringEquals", {}).get("kms:ViaService", [])
        for action in statement["Action"]:
            if action in {"kms:Decrypt", "kms:GenerateDataKey"}:
                for value in values:
                    assert any(
                        case_action == action and via == value and not allowed
                        for _, case_action, _, allowed, via, _ in cases
                    )
