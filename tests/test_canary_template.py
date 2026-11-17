import json

import pytest

from infra.canary_template import template
from scripts.simulate_canary_permissions import review_pin


def build(**kw):
    pin = review_pin()
    return template(
        pin,
        "canary-artifacts/" + pin.code_sha256 + ".zip",
        "version-one",
        "arn:aws:sns:us-east-1:414135856271:verified-existing",
        **kw,
    )


def test_inactive_inventory_and_artifact_binding():
    doc = build()
    r = doc["Resources"]
    assert len(r) == 28
    assert not doc["Metadata"]["ActivationSupported"]
    for name in ["Consumer", "Watchdog", "Observer"]:
        p = r[name]["Properties"]
        assert p["ReservedConcurrentExecutions"] == 0
        assert p["Code"]["S3ObjectVersion"] == "version-one"
        assert "CANARY_PIN_SHA256" in p["Environment"]["Variables"]
    assert not any(
        x["Type"] in {"AWS::Lambda::Url", "AWS::Lambda::Permission", "AWS::Lambda::EventSourceMapping"}
        for x in r.values()
    )
    for name in ["FirstWatchdog", "FinalWatchdog", "ObserverSchedule"]:
        assert r[name]["Properties"]["State"] == "DISABLED"
        target = r[name]["Properties"]["Target"]
        assert target["RetryPolicy"]["MaximumRetryAttempts"] == 0
        assert target["DeadLetterConfig"]["Arn"].endswith("-failures")
    for name in ["UnresolvedAlarm", "WatchdogErrorAlarm", "DeliveryFailureAlarm"]:
        assert r[name]["Properties"]["ActionsEnabled"] is False


def test_scoped_roles_queue_and_retention():
    r = build()["Resources"]
    for name in ["Consumer", "Watchdog", "Scheduler", "Observer"]:
        role = r[name + "Role"]["Properties"]
        assert role["PermissionsBoundary"] == {"Ref": name + "Boundary"}
        assert len(json.dumps(role["Policies"])) < 10240
    trust = r["SchedulerRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Condition"]["StringEquals"]["aws:SourceAccount"] == "414135856271"
    assert ":schedule-group/" in trust["Condition"]["ArnEquals"]["aws:SourceArn"]
    assert r["DeliveryFailures"]["Properties"]["SqsManagedSseEnabled"]
    for name in ["ConsumerLogs", "WatchdogLogs", "DeliveryFailures"]:
        assert r[name]["DeletionPolicy"] == r[name]["UpdateReplacePolicy"] == "Retain"


def test_unpinned_artifact_rejected():
    p = review_pin()
    topic = "arn:aws:sns:us-east-1:414135856271:alerts"
    with pytest.raises(ValueError):
        template(p, "latest.zip", "v", topic)
    with pytest.raises(ValueError):
        template(p, "canary-artifacts/" + p.code_sha256 + ".zip", "null", topic)
    with pytest.raises(ValueError):
        build(architecture="guess")


def test_observer_boundary_is_read_only_except_exact_notifications():
    r = build()["Resources"]
    statements = r["ObserverBoundary"]["Properties"]["PolicyDocument"]["Statement"]
    actions = {action for statement in statements for action in statement["Action"]}
    assert actions == {
        "sts:GetCallerIdentity",
        "dynamodb:GetItem",
        "lambda:GetFunctionConcurrency",
        "athena:GetQueryExecution",
        "sqs:GetQueueAttributes",
        "sqs:SendMessage",
        "sns:Publish",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
    }
    assert (
        next(s for s in statements if "sns:Publish" in s["Action"])["Resource"]
        == "arn:aws:sns:us-east-1:414135856271:verified-existing"
    )
    assert r["ObserverSchedule"]["Properties"]["ScheduleExpression"] == "at(1970-01-01T00:06:01)"
    assert r["ObserverErrorAlarm"]["Properties"]["ActionsEnabled"] is False


def test_schedule_physical_names_unique_across_runs_and_aliases():
    from dataclasses import replace

    from infra.canary_schedules import OFFSETS, schedule_alias, schedule_name

    first = review_pin()
    run = "00000000-0000-4000-8000-000000000099"
    second = replace(first, run_id=run, function_name="connectivity-canary-" + run)
    names = set()
    for pin in [first, second]:
        doc = template(
            pin,
            "canary-artifacts/" + pin.code_sha256 + ".zip",
            "version-one",
            "arn:aws:sns:us-east-1:414135856271:verified-existing",
        )
        actual = {
            r["Properties"]["Name"]
            for r in doc["Resources"].values()
            if r["Type"] == "AWS::Scheduler::Schedule"
        }
        expected = {schedule_name(pin, alias) for alias in OFFSETS}
        assert actual == expected
        assert not names & actual
        names |= actual
        for alias in OFFSETS:
            name = schedule_name(pin, alias)
            assert len(name) <= 64
            assert schedule_alias(pin, name) == alias
    with pytest.raises(ValueError, match="foreign"):
        schedule_alias(second, schedule_name(first, "first"))
    with pytest.raises(ValueError):
        schedule_name(first, "unknown")
