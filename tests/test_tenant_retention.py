import importlib.util
from pathlib import Path
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location("tenant_retention", Path("scripts/tenant_retention.py"))
retention = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retention)


def test_retention_preserves_unrelated_rules_and_never_expires_live_iceberg():
    unrelated = {
        "ID": "other-project-policy",
        "Status": "Enabled",
        "Filter": {"Prefix": "unrelated/"},
        "Expiration": {"Days": 365},
    }
    s3 = Mock()
    s3.get_bucket_lifecycle_configuration.side_effect = [
        {"Rules": [unrelated]},
        {"Rules": [unrelated, *retention.rules()]},
    ]
    retention.apply(s3)
    written = s3.put_bucket_lifecycle_configuration.call_args.kwargs["LifecycleConfiguration"]["Rules"]
    assert written[0] == unrelated
    warehouse = next(rule for rule in written if rule["Filter"]["Prefix"] == "warehouse/tenant_measurements/")
    assert "Expiration" not in warehouse
    assert warehouse["NoncurrentVersionExpiration"]["NoncurrentDays"] == 7
