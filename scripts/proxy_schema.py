"""Read/plan only. No executable cloud mutation entry point."""

from copilot.proxy_queries import COLUMNS, LOCATION, ddl


def table_plan(glue):
    try:
        table = glue.get_table(DatabaseName="connectivity_copilot", Name="proxy_events")["Table"]
    except glue.exceptions.EntityNotFoundException:
        return {"status": "create_required", "ddl": ddl()}
    actual = {col["Name"]: col["Type"] for col in table["StorageDescriptor"]["Columns"]}
    if (
        table["Parameters"].get("table_type", "").upper() != "ICEBERG"
        or table["StorageDescriptor"].get("Location", "").rstrip("/") != LOCATION.rstrip("/")
        or actual != COLUMNS
    ):
        raise ValueError("unexpected_proxy_table")
    return {"status": "existing_validated"}
