"""Moto/private-client orchestration tests; no real resources or cloud invocation."""

import base64
import copy
import json
from dataclasses import asdict, replace
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import boto3
import pytest
from botocore.config import Config

from copilot.canary_control import sha
from copilot.proxy_store import ProxyStore
from copilot.tenant_store import TenantStore
from infra.canary_schedules import schedule_alias, schedule_name
from scripts.canary_trial import BUCKET, arm_once, bootstrap, check_fixture, fixture
from tests.test_proxy_events import event
from tests.test_proxy_store import EPOCH


@pytest.fixture
def setup(store, tenants):
    owner = tenants[0]
    host = store.create_host(owner, "https://example.com/")
    host["verification"] = {"status": "verified", "expires_at": EPOCH + 86400}
    store.hosts.put_item(Item=host)
    config = Config(retries={"total_max_attempts": 1})
    store = TenantStore(boto3.resource("dynamodb", region_name="us-east-1", config=config))
    s3 = boto3.client("s3", region_name="us-east-1", config=config)
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    value = fixture(owner.user_id, host["host_id"], event(), "a" * 64, EPOCH)
    return value, store, s3


def test_bootstrap_inert_and_no_global_writes(setup):
    value, store, s3 = setup
    result = bootstrap(value, store, s3, clock=lambda: EPOCH)
    pin = check_fixture(value)
    assert result["namespace_enabled"] is False and result["dispatchable"] is False
    items = [i for i in store.control.scan()["Items"] if i["pk"] != "SYSTEM"]
    assert len(items) == 3
    assert all("dispatch_state" not in item and "ttl" not in item for item in items)
    assert not any(item["pk"] in {"SYSTEM", "USER#" + pin.user_id} for item in items)
    source = ProxyStore(store, s3, BUCKET, clock=lambda: EPOCH)
    mapping, job = source.worker_context(pin.job_id)
    assert source._read_accepted(mapping, job["batch_id"]) == value["rows"]
    with pytest.raises(PermissionError, match="fresh_namespace"):
        bootstrap(value, store, s3, clock=lambda: EPOCH)
    assert len(s3.list_object_versions(Bucket=BUCKET)["Versions"]) == 2


def test_unverified_host_fails_before_objects(setup):
    value, store, s3 = setup
    pin = check_fixture(value)
    store.hosts.update_item(
        Key={"user_id": pin.user_id, "host_id": pin.host_id},
        UpdateExpression="SET verification=:v",
        ExpressionAttributeValues={":v": {"status": "pending"}},
    )
    with pytest.raises(store.client.exceptions.TransactionCanceledException):
        bootstrap(value, store, s3, clock=lambda: EPOCH)
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0


class Cloud:
    def __init__(self, pin):
        self.pin = pin
        self.meta = NS(config=NS(retries={"total_max_attempts": 1}))
        self.concurrency = {"": 0, "-wd": 0, "-obs": 0}
        self.states = {"first": "DISABLED", "final": "DISABLED", "observe": "DISABLED"}
        self.calls = []
        self.fail_schedule = False

    def get_function_configuration(self, FunctionName):
        pin = self.pin
        result = {
            "FunctionName": FunctionName,
            "Role": f"arn:aws:iam::414135856271:role/{FunctionName}",
            "CodeSha256": base64.b64encode(bytes.fromhex(pin.code_sha256)).decode(),
            "MemorySize": 512,
            "Timeout": 120 if FunctionName == pin.function_name else 30,
            "State": "Active",
            "LastUpdateStatus": "Successful",
            "Environment": {
                "Variables": {
                    "CANARY_PIN_JSON": json.dumps(asdict(pin), sort_keys=True, separators=(",", ":")),
                    "CANARY_PIN_SHA256": sha(asdict(pin)),
                }
            },
        }

        if FunctionName.endswith("-obs"):
            result["Environment"]["Variables"]["CANARY_ALERT_TOPIC_ARN"] = "topic"
        return result

    def get_function_concurrency(self, FunctionName):
        return {
            "ReservedConcurrentExecutions": self.concurrency[
                FunctionName.removeprefix(self.pin.function_name)
            ]
        }

    def put_function_concurrency(self, FunctionName, ReservedConcurrentExecutions):
        self.calls.append(("concurrency", FunctionName, ReservedConcurrentExecutions))
        self.concurrency[FunctionName.removeprefix(self.pin.function_name)] = ReservedConcurrentExecutions

    def get_schedule(self, Name, GroupName):
        pin = self.pin
        Name = schedule_alias(pin, Name)
        at = datetime.fromtimestamp(
            pin.expires + {"first": 30, "final": 150, "observe": 360}[Name], timezone.utc
        )
        suffix = "-obs" if Name == "observe" else "-wd"
        return {
            "Name": schedule_name(pin, Name),
            "GroupName": GroupName,
            "State": self.states[Name],
            "ScheduleExpression": at.strftime("at(%Y-%m-%dT%H:%M:%S)"),
            "ScheduleExpressionTimezone": "UTC",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "Arn": f"arn:aws:lambda:us-east-1:414135856271:function:{pin.function_name}{suffix}",
                "RoleArn": f"arn:aws:iam::414135856271:role/{pin.function_name}-sched",
                "Input": json.dumps({"run_id": pin.run_id}),
                "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60},
                "DeadLetterConfig": {
                    "Arn": f"arn:aws:sqs:us-east-1:414135856271:{pin.function_name}-failures"
                },
            },
        }

    def update_schedule(self, **kwargs):
        if self.fail_schedule:
            raise OSError("schedule_ack_lost")
        self.states[schedule_alias(self.pin, kwargs["Name"])] = kwargs["State"]
        self.calls.append(("schedule", kwargs["Name"], kwargs["State"]))

    def get_work_group(self, **kwargs):
        return {
            "WorkGroup": {
                "State": "ENABLED",
                "Configuration": {
                    "EnforceWorkGroupConfiguration": True,
                    "EngineVersion": {"EffectiveEngineVersion": "Athena engine version 3"},
                    "BytesScannedCutoffPerQuery": 100000000,
                },
            }
        }

    def invoke(self, **kwargs):
        self.calls.append(("invoke", kwargs))
        return {"StatusCode": 202}


def arm_setup(setup):
    value, store, s3 = setup
    bootstrap(value, store, s3, clock=lambda: EPOCH)
    value = copy.deepcopy(value)
    pin = replace(check_fixture(value), expires=EPOCH + 120)
    value["pin"] = asdict(pin)
    return value, store, Cloud(pin)


def test_arm_exactly_once_after_schedules_and_safety(setup):
    value, store, cloud = arm_setup(setup)
    receipts = []
    result = arm_once(
        value,
        store,
        cloud,
        cloud,
        cloud,
        lambda _: True,
        receipts.append,
        topic_arn="topic",
        clock=lambda: EPOCH,
    )
    assert result["status"] == "WATCHDOG_PENDING"
    assert cloud.states == {"first": "ENABLED", "final": "ENABLED", "observe": "ENABLED"}
    assert cloud.calls[-1][0] == "invoke"
    assert [r["step"] for r in receipts] == ["arm_intent", "invoke_intent", "invoke_accepted"]
    with pytest.raises(PermissionError):
        arm_once(
            value,
            store,
            cloud,
            cloud,
            cloud,
            lambda _: True,
            receipts.append,
            topic_arn="topic",
            clock=lambda: EPOCH,
        )
    assert sum(call[0] == "invoke" for call in cloud.calls) == 1


@pytest.mark.parametrize("failure", ["safety", "schedule", "receipt"])
def test_failure_before_admission_never_invokes(setup, failure):
    value, store, cloud = arm_setup(setup)
    cloud.fail_schedule = failure == "schedule"

    def persist(value):
        if failure == "receipt":
            raise OSError("receipt_failed")

    with pytest.raises((PermissionError, OSError)):
        arm_once(
            value,
            store,
            cloud,
            cloud,
            cloud,
            lambda _: failure != "safety",
            persist,
            topic_arn="topic",
            clock=lambda: EPOCH,
        )
    assert cloud.concurrency[""] == 0
    assert not any(call[0] == "invoke" for call in cloud.calls)
    pin = check_fixture(value)
    assert (
        store.control.get_item(Key={"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"})["Item"]["enabled"]
        is False
    )


class RefreshCloud(Cloud):
    def __init__(self, pin):
        super().__init__(pin)
        self.envs = {}
        self.expressions = {}
        self.fail_update = False

    def get_function_configuration(self, FunctionName):
        value = super().get_function_configuration(FunctionName)
        value["RevisionId"] = "revision-" + FunctionName
        if FunctionName in self.envs:
            value["Environment"] = self.envs[FunctionName]
        return value

    def update_function_configuration(self, **kwargs):
        if self.fail_update:
            raise OSError("update_failed")
        assert kwargs["RevisionId"] == "revision-" + kwargs["FunctionName"]
        self.envs[kwargs["FunctionName"]] = kwargs["Environment"]

    def get_schedule(self, Name, GroupName):
        value = super().get_schedule(Name, GroupName)
        if Name in self.expressions:
            value["ScheduleExpression"] = self.expressions[Name]
        return value

    def update_schedule(self, **kwargs):
        super().update_schedule(**kwargs)
        self.expressions[kwargs["Name"]] = kwargs["ScheduleExpression"]


def test_refresh_all_three_functions_and_schedules_stays_inert(setup):
    from scripts.canary_trial import refresh_inactive

    value, store, s3 = setup
    bootstrap(value, store, s3, clock=lambda: EPOCH)
    cloud = RefreshCloud(check_fixture(value))
    receipts = []
    changed = refresh_inactive(
        value, store, cloud, cloud, receipts.append, topic_arn="topic", clock=lambda: EPOCH
    )
    assert changed["pin"]["expires"] == EPOCH + 120
    assert len(cloud.envs) == 3 and len(cloud.expressions) == 3
    assert all(v == 0 for v in cloud.concurrency.values())
    assert all(v == "DISABLED" for v in cloud.states.values())
    assert [r["step"] for r in receipts] == ["refresh_intent", "refresh_verified"]
    assert not any(i["pk"].startswith("CANARY_RUN#") for i in store.control.scan()["Items"])


def test_failed_refresh_never_arms_or_activates(setup):
    from scripts.canary_trial import refresh_inactive

    value, store, s3 = setup
    bootstrap(value, store, s3, clock=lambda: EPOCH)
    cloud = RefreshCloud(check_fixture(value))
    cloud.fail_update = True
    receipts = []
    with pytest.raises(OSError):
        refresh_inactive(value, store, cloud, cloud, receipts.append, topic_arn="topic", clock=lambda: EPOCH)
    assert len(receipts) == 1 and receipts[0]["step"] == "refresh_intent"
    assert all(v == 0 for v in cloud.concurrency.values())
    assert all(v == "DISABLED" for v in cloud.states.values())


def test_finalize_requires_independent_log_and_actual_quiescence(setup):
    from scripts.canary_trial import finalize

    value, store, cloud = arm_setup(setup)
    pin = check_fixture(value)
    arm_once(
        value,
        store,
        cloud,
        cloud,
        cloud,
        lambda _: True,
        lambda _: None,
        topic_arn="topic",
        clock=lambda: EPOCH,
    )
    cloud.concurrency[""] = 0
    store.control.update_item(
        Key={"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"},
        UpdateExpression="SET enabled=:no",
        ExpressionAttributeValues={":no": False},
    )
    store.control.update_item(
        Key={"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"},
        UpdateExpression="SET canary_quiesced=:yes",
        ExpressionAttributeValues={":yes": True},
    )
    sqs = NS(
        get_queue_attributes=lambda **kw: {
            "Attributes": {
                "ApproximateNumberOfMessages": "0",
                "ApproximateNumberOfMessagesNotVisible": "0",
                "ApproximateNumberOfMessagesDelayed": "0",
            }
        }
    )
    logs = NS(get_paginator=lambda _: NS(paginate=lambda **kw: [{"events": []}]))
    with pytest.raises(PermissionError, match="observer_success"):
        finalize(
            value,
            store,
            cloud,
            cloud,
            cloud,
            sqs,
            logs,
            lambda _: None,
            topic_arn="topic",
            clock=lambda: EPOCH + 480,
        )
    evidence = {"canary_observer": {"run_id": pin.run_id, "status": "QUIESCENT", "checked_at": EPOCH + 480}}
    logs = NS(
        get_paginator=lambda _: NS(paginate=lambda **kw: [{"events": [{"message": json.dumps(evidence)}]}])
    )
    result = finalize(
        value,
        store,
        cloud,
        cloud,
        cloud,
        sqs,
        logs,
        lambda _: None,
        topic_arn="topic",
        clock=lambda: EPOCH + 480,
    )
    assert result["status"] == "FINALIZED_INACTIVE"
    assert result["initial_cfn_pin_drift"] is True
    assert all(c == 0 for c in cloud.concurrency.values())
    assert all(s == "DISABLED" for s in cloud.states.values())


def test_live_safety_rejects_arbitrary_or_mutated_template_before_cloud(setup):
    from infra.canary_template import template
    from scripts.canary_live_safety import preflight

    value, _, _ = setup
    pin = check_fixture(value)
    topic = "arn:aws:sns:us-east-1:414135856271:existing"
    expected = template(pin, "canary-artifacts/" + pin.code_sha256 + ".zip", "version", topic)
    expected["Resources"]["Consumer"]["Properties"]["ReservedConcurrentExecutions"] = 1
    with pytest.raises(PermissionError, match="exact_pin"):
        preflight(
            None,
            pin,
            expected,
            "stack",
            topic,
            "owner@example.invalid",
            config=Config(retries={"total_max_attempts": 1}),
        )


@pytest.mark.parametrize(
    "failure",
    [
        None,
        "early",
        "missing_log",
        "other_issue",
        "visible",
        "inflight",
        "delayed",
        "ledger",
        "pin",
        "controls",
        "receipt",
        "schedule",
    ],
)
def test_failed_closeout_strict_evidence_and_no_success(setup, failure):
    from scripts.canary_failed_closeout import QUEUE_COUNTS, failed_closeout

    value, store, cloud = arm_setup(setup)
    pin = check_fixture(value)
    arm_once(
        value,
        store,
        cloud,
        cloud,
        cloud,
        lambda _: True,
        lambda _: None,
        topic_arn="topic",
        clock=lambda: EPOCH,
    )
    cloud.concurrency[""] = 0
    for prefix, ident, field in [
        ("INGEST_NS#", pin.namespace_id, "enabled"),
        ("INGEST_JOB#", pin.job_id, "canary_quiesced"),
    ]:
        store.control.update_item(
            Key={"pk": prefix + ident, "sk": "META"},
            UpdateExpression="SET " + field + "=:v",
            ExpressionAttributeValues={":v": field == "canary_quiesced"},
        )
    counts = dict(QUEUE_COUNTS)
    for case, key in [
        ("visible", "ApproximateNumberOfMessages"),
        ("inflight", "ApproximateNumberOfMessagesNotVisible"),
        ("delayed", "ApproximateNumberOfMessagesDelayed"),
    ]:
        if failure == case:
            counts[key] = "2"
    sqs = NS(get_queue_attributes=lambda **kw: {"Attributes": counts})
    report = {
        "run_id": pin.run_id,
        "status": "INCIDENT",
        "checked_at": EPOCH + 480,
        "issues": ["failure_queue_not_empty_or_unknown"],
    }
    if failure == "other_issue":
        report["issues"].append("unknown_query_id")
    events = [] if failure == "missing_log" else [{"message": json.dumps({"canary_observer": report})}]
    logs = NS(get_paginator=lambda _: NS(paginate=lambda **kw: [{"events": events}]))
    if failure in {"ledger", "pin"}:
        key = {"pk": "CANARY_RUN#" + pin.run_id, "sk": "META"}
        item = store.control.get_item(Key=key)["Item"]
        state = json.loads(item["payload"])
        if failure == "ledger":
            state["counts"]["start"] = 1
        else:
            state["pin_hash"] = "0" * 64
        item["payload"] = json.dumps(state)
        store.control.put_item(Item=item)
    if failure == "controls":
        cloud.concurrency[""] = 1
    if failure == "schedule":
        cloud.states["observe"] = "UNKNOWN"
    cloud.calls.clear()
    receipts = []

    def persist(record):
        if failure == "receipt":
            raise OSError("disk_failed")
        receipts.append(record)

    def call():
        return failed_closeout(
            value,
            store,
            cloud,
            cloud,
            cloud,
            sqs,
            logs,
            persist,
            topic_arn="topic",
            clock=lambda: EPOCH + (479 if failure == "early" else 480),
        )

    if failure:
        with pytest.raises((PermissionError, OSError)):
            call()
        assert not cloud.calls
    else:
        result = call()
        assert result["status"] == "FAILED_CLOSED_RESTORED"
        assert result["workload_succeeded"] is False
        assert result["queue_counts"] == QUEUE_COUNTS
        assert all(c == 0 for c in cloud.concurrency.values())
        assert all(s == "DISABLED" for s in cloud.states.values())
        assert [r["step"] for r in receipts] == ["failed_closeout_intent", "failed_closeout_verified"]
