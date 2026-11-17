import copy
from types import SimpleNamespace

import pytest

from copilot.proxy_queries import COLUMNS, LOCATION
from scripts.proxy_schema import table_plan


class MissingTable(Exception):
    pass


class GlueReadOnly:
    exceptions = SimpleNamespace(EntityNotFoundException=MissingTable)

    def __init__(self, value=None):
        self.value = value

    def get_table(self, **kwargs):
        assert kwargs == {"DatabaseName": "connectivity_copilot", "Name": "proxy_events"}
        if self.value is None:
            raise MissingTable()
        return {"Table": self.value}


def test_schema_plan_is_additive_and_rejects_incompatible_existing_tables():
    result = table_plan(GlueReadOnly())
    assert result["status"] == "create_required" and result["ddl"].startswith(
        "CREATE TABLE connectivity_copilot.proxy_events"
    )
    value = {
        "Parameters": {"table_type": "ICEBERG"},
        "StorageDescriptor": {
            "Location": LOCATION,
            "Columns": [{"Name": k, "Type": v} for k, v in COLUMNS.items()],
        },
    }
    assert table_plan(GlueReadOnly(value)) == {"status": "existing_validated"}
    for field in ["format", "location", "columns"]:
        bad = copy.deepcopy(value)
        if field == "format":
            bad["Parameters"]["table_type"] = "OTHER"
        elif field == "location":
            bad["StorageDescriptor"]["Location"] = "s3://unrelated/"
        else:
            bad["StorageDescriptor"]["Columns"].pop()
        with pytest.raises(ValueError, match="unexpected_proxy_table"):
            table_plan(GlueReadOnly(bad))
