# ruff: noqa: F811
"""Offline entrypoint/package/inventory tests. No AWS calls."""

import json
from dataclasses import asdict
from types import SimpleNamespace as NS
from zipfile import ZipFile

import canary_runtime as runtime
import pytest

from copilot.canary_control import sha
from scripts.package_canary import package
from scripts.plan_canary_trial import plan
from tests.test_canary_control import armed as armed
from tests.test_proxy_store import proxy as proxy


def env_context(pin, kind="consumer"):
    name = pin.function_name + ("-wd" if kind == "watchdog" else "")
    return (
        {
            "CANARY_PIN_JSON": json.dumps(asdict(pin)),
            "CANARY_PIN_SHA256": sha(asdict(pin)),
            "AWS_REGION": "us-east-1",
            "AWS_LAMBDA_FUNCTION_NAME": name,
        },
        NS(
            invoked_function_arn=f"arn:aws:lambda:us-east-1:414135856271:function:{name}",
            get_remaining_time_in_millis=lambda: 120000,
        ),
    )


@pytest.mark.parametrize("kind", ["consumer", "watchdog"])
def test_environment_exact_identity(armed, kind):
    pin = armed[0].pin
    env, context = env_context(pin, kind)
    assert runtime.pinned_environment(env, context, kind) == pin
    assert len(env["AWS_LAMBDA_FUNCTION_NAME"]) <= 64
    context.invoked_function_arn += ":unapproved-alias"
    with pytest.raises(PermissionError):
        runtime.pinned_environment(env, context, kind)


@pytest.mark.parametrize("key", ["CANARY_PIN_SHA256", "AWS_REGION", "AWS_LAMBDA_FUNCTION_NAME"])
def test_bad_env_no_client_creation(armed, key):
    env, context = env_context(armed[0].pin)
    env[key] = "invalid"
    with pytest.raises(PermissionError):
        runtime.runtime({}, context, "consumer", env=env, session=object())


def test_event_cannot_override_scope(armed):
    env, context = env_context(armed[0].pin)
    with pytest.raises(PermissionError):
        runtime.runtime(
            {"run_id": armed[0].pin.run_id, "sql": "bad"}, context, "consumer", env=env, session=object()
        )


def test_endpoint_override_rejected():
    client = NS(meta=NS(endpoint_url="https://example.com", region_name="us-east-1"))
    with pytest.raises(PermissionError):
        runtime.checked_client(NS(client=lambda *a, **k: client), "sts")
    assert runtime.CONFIG.retries["total_max_attempts"] == 1
    assert runtime.CONFIG.ignore_configured_endpoint_urls is True
    assert runtime.CONFIG.read_timeout == 3


def test_wrong_sts_identity_stops_before_journal(armed):
    env, context = env_context(armed[0].pin)
    client = NS(
        meta=NS(endpoint_url="https://sts.us-east-1.amazonaws.com", region_name="us-east-1"),
        get_caller_identity=lambda: {"Account": "other"},
    )
    with pytest.raises(PermissionError, match="execution_role"):
        runtime.runtime(
            {"run_id": armed[0].pin.run_id},
            context,
            "consumer",
            env=env,
            session=NS(client=lambda *a, **k: client),
        )


def test_inert_inventory_has_no_activation_or_route(armed):
    result = plan(armed[0].pin)
    assert result["deployable"] is False
    assert result["resource_count"] == 21
    resources = result["resources"]
    for key in ("Consumer", "Watchdog"):
        assert resources[key]["concurrency"] == 0
        assert len(resources[key]["name"]) <= 64
    for key in ("FirstWatchdog", "FinalWatchdog"):
        assert resources[key]["State"] == "DISABLED"
        assert resources[key]["Target"]["RetryPolicy"]["MaximumRetryAttempts"] == 0
        assert resources[key]["Target"]["Input"] == {"run_id": armed[0].pin.run_id}


def test_package_deterministic_excludes_old_handlers(tmp_path):
    dependencies = tmp_path / "dependencies"
    for name in ("boto3", "botocore"):
        (dependencies / name).mkdir(parents=True)
        (dependencies / name / "__init__.py").write_text("# fixture only")
    (dependencies / "proxy_runtime.py").write_text("raise AssertionError('old')")
    (dependencies / "six.py").write_text("# dependency root module")
    first = package(dependencies, tmp_path / "one.zip")
    second = package(dependencies, tmp_path / "two.zip")
    assert first["sha256"] == second["sha256"]
    assert first["deployable"] is False
    with ZipFile(tmp_path / "one.zip") as archive:
        assert "canary_runtime.py" in archive.namelist()
        assert "canary_observer.py" in archive.namelist()
        assert "proxy_runtime.py" not in archive.namelist()
        assert "six.py" in archive.namelist()
    with pytest.raises(ValueError):
        package(dependencies, tmp_path / "one.zip")


def test_package_rejects_symlink(tmp_path):
    dependencies = tmp_path / "dependencies"
    dependencies.mkdir()
    (dependencies / "foreign").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        package(dependencies, tmp_path / "one.zip")


def test_actual_sdk_uses_regional_s3_without_network(monkeypatch):
    import boto3

    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    session = boto3.Session(aws_access_key_id="offline-test", aws_secret_access_key="offline-test")
    client = runtime.checked_client(session, "s3")
    assert client.meta.endpoint_url == "https://s3.us-east-1.amazonaws.com"
    assert client.meta.config.s3["us_east_1_regional_endpoint"] == "regional"
