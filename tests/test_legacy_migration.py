import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from copilot.identity import Principal

spec = importlib.util.spec_from_file_location("legacy_migration", Path("scripts/migrate_legacy.py"))
migration = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(Path("scripts").resolve()), *sys.path]):
    spec.loader.exec_module(migration)


def test_migration_is_closed_to_original_targets_validated_ids_and_one_cutoff():
    a = Principal("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    hosts = {url: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" for url in migration.TARGETS}
    cutoff = datetime(2026, 11, 16, 12, 30, 0, tzinfo=timezone.utc)
    queries = migration.migration_sql(a, hosts, cutoff)
    assert all("2026-11-16 12:30:00.000" in sql for sql in queries.values())
    assert all("user_id" in sql for name, sql in queries.items() if name != "count_source")
    assert "WHEN NOT MATCHED" in queries["merge"] and "WHEN MATCHED" not in queries["merge"]
    assert queries["merge"].startswith("MERGE INTO connectivity_copilot.tenant_measurements")
    assert "scope = 'tenant'" in queries["count_target"]
    assert "LEFT JOIN connectivity_copilot.tenant_measurements" in queries["missing"]
    for bad_hosts in [
        {},
        {**hosts, "https://foreign.invalid/": hosts[migration.TARGETS[0]]},
        {**hosts, migration.TARGETS[0]: "x'; DROP TABLE data"},
    ]:
        with pytest.raises(ValueError):
            migration.migration_sql(a, bad_hosts, cutoff)
    with pytest.raises(ValueError):
        migration.migration_sql(Principal("x'; SELECT *"), hosts, cutoff)


def test_unconfirmed_existing_owner_is_not_confirmed_or_given_a_new_password(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "unconfirmed-owner",
                    "UserStatus": "UNCONFIRMED",
                    "Attributes": [{"Name": "email_verified", "Value": "false"}],
                }
            ]
        }
    ]
    with pytest.raises(ValueError, match="verify/recover"):
        migration.owner(cognito, {"UserPoolId": "pool"}, store)
    cognito.admin_create_user.assert_not_called()
    cognito.admin_set_user_password.assert_not_called()


def test_deleted_owner_marker_prevents_automatic_history_reassignment(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [{"Users": []}]
    store.control.put_item(
        Item={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION", "user_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
    )
    with pytest.raises(ValueError, match="reassignment"):
        migration.owner(cognito, {"UserPoolId": "pool"}, store)
    cognito.admin_create_user.assert_not_called()
