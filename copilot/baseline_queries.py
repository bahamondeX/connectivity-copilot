"""Read-only baseline plans with server-owned tables and exact tenant/host scope."""

from datetime import timedelta

from .baselines import MAX_ROWS, baseline_snapshot, utc
from .identity import subject
from .tenant_queries import identifier


def historical_query(principal, host_id, *, window_start, window_end, namespace_id=None, limit=MAX_ROWS):
    start, end = utc(window_start), utc(window_end)
    if not start < end or end - start > timedelta(days=7):
        raise ValueError("Invalid bounded history")
    if type(limit) is not int or not 1 <= limit <= MAX_ROWS:
        raise ValueError("Invalid row limit")
    table = "connectivity_copilot.tenant_measurements"
    scope = f"user_id='{subject(principal.user_id)}' AND host_id='{identifier(host_id)}' AND scope='tenant'"
    if namespace_id is not None:
        table = "connectivity_copilot.proxy_events"
        scope += f" AND namespace_id='{identifier(namespace_id)}'"

    def stamp(value):
        # Canonical datetime formatting only; no caller-supplied SQL fragments.
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")

    sql = (
        f"SELECT * FROM {table} WHERE {scope} AND observed_at>=TIMESTAMP '{stamp(start)}' "
        f"AND observed_at<TIMESTAMP '{stamp(end)}' ORDER BY observed_at,id LIMIT {limit + 1}"
    )
    return {
        "sql": sql,
        "limit": limit,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "host_id": host_id,
        "namespace_id": namespace_id,
    }


def read_baseline(
    principal,
    host_id,
    *,
    reader,
    authorize,
    window_start,
    split_at,
    window_end,
    namespace_id=None,
    expected_interval_seconds=None,
):
    """Lambda/tool adapter; caller supplies trusted authorization and bounded reader.

    authorize must reject deleted/foreign/unapproved host/namespace mappings both
    before and after query. reader(sql, max_rows) must cap pagination in memory
    and return (query_id, query_statistics, rows). Workgroup scan-byte controls
    remain mandatory; LIMIT limits returned rows, not billed scan bytes.
    """
    plan = historical_query(
        principal, host_id, window_start=window_start, window_end=window_end, namespace_id=namespace_id
    )
    authorize(principal, host_id, namespace_id)
    query_id, statistics, rows = reader(plan["sql"], plan["limit"] + 1)
    if len(rows) > plan["limit"]:
        raise ValueError("Incomplete bounded window")
    authorize(principal, host_id, namespace_id)
    if any(
        row.get("host_id") != host_id
        or (namespace_id is not None and row.get("namespace_id") != namespace_id)
        for row in rows
    ):
        raise PermissionError("Host/namespace boundary failed")
    split = utc(split_at)
    history = [row for row in rows if utc(row["observed_at"]) < split]
    current = [row for row in rows if utc(row["observed_at"]) >= split]
    snapshot = baseline_snapshot(
        principal,
        history,
        current,
        window_start=window_start,
        split_at=split_at,
        window_end=window_end,
        source="probe" if namespace_id is None else "cauce",
        expected_interval_seconds=expected_interval_seconds,
    )
    snapshot.update(query_id=identifier(query_id), query_statistics=statistics, truncated_possible=False)
    return snapshot
