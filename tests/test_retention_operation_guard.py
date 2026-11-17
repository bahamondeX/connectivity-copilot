import base64
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

spec = importlib.util.spec_from_file_location(
    "retention_operation", Path("scripts/verify_retention_operation.py")
)
operation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(operation)


@pytest.fixture
def environment(tmp_path, monkeypatch):
    (tmp_path / "infra").mkdir()
    config = {
        "TenantActive": True,
        "RetentionEnabled": True,
        "ControlTable": "control",
        "UsersTable": "users",
        "AdminSub": "owner",
        "ServicesArtifact": "artifacts/phase2/lambda-" + "1" * 64 + ".zip",
    }
    (tmp_path / "infra/auth-config.json").write_text(json.dumps(config))
    monkeypatch.setattr(operation, "ROOT", tmp_path)
    session = Mock()
    sts, athena, lam, db, control, users = [Mock() for _ in range(6)]
    sts.get_caller_identity.return_value = {
        "Account": "414135856271",
        "Arn": "arn:aws:sts::414135856271:assumed-role/QA/check",
    }
    clients = {"sts": sts, "athena": athena, "lambda": lam}
    session.client.side_effect = lambda name, **kwargs: clients[name]
    session.resource.return_value = db
    db.Table.side_effect = lambda name: {"control": control, "users": users}[name]
    control.get_item.return_value = {"Item": {"state": "cutover", "user_id": "owner"}}
    users.get_item.return_value = {"Item": {"deleted": False}}
    monkeypatch.setattr(operation.boto3, "Session", Mock(return_value=session))
    monkeypatch.setattr(operation, "Analytics", Mock())
    counter = Mock(return_value={table: {"rows": 1, "expired": 0} for table in operation.TABLES})
    monkeypatch.setattr(operation, "counts", counter)
    return session, lam, users, counter


def test_default_mode_never_requests_a_lambda_client(environment, capsys):
    session, lam, _, _ = environment
    with patch.object(sys, "argv", ["verify_retention_operation.py"]):
        operation.main()
    assert json.loads(capsys.readouterr().out)["manual_cleanup_executed"] is False
    assert all(call.args[0] != "lambda" for call in session.client.call_args_list)
    lam.invoke.assert_not_called()


def test_deleted_owner_blocks_operation_even_with_execution_flag(environment):
    _, lam, users, counter = environment
    users.get_item.return_value = {"Item": {"deleted": True}}
    with patch.object(sys, "argv", ["verify_retention_operation.py", "--execute-approved-cleanup"]):
        with pytest.raises(AssertionError):
            operation.main()
    counter.assert_not_called()
    lam.invoke.assert_not_called()


def test_unreviewed_runtime_code_blocks_invocation(environment):
    _, lam, _, _ = environment
    lam.get_function_configuration.return_value = {
        "Handler": "tenant_workers.maintenance",
        "CodeSha256": base64.b64encode(b"unreviewed").decode(),
    }
    with patch.object(sys, "argv", ["verify_retention_operation.py", "--execute-approved-cleanup"]):
        with pytest.raises(AssertionError):
            operation.main()
    lam.invoke.assert_not_called()
