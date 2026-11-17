"""Server-built SQL. LLM-provided SQL/table names and tenant selectors are not accepted."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from .identity import subject

TABLE = "connectivity_copilot.tenant_measurements"


def identifier(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid identifier")
    return value


def measurement_query(principal, hours=24, host_id=None, limit=10000, now=None):
    user = subject(principal.user_id)
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError("Window must be 1..168 hours")
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError("Limit must be 1..10000")
    end = now or datetime.now(timezone.utc)
    end = end.replace(microsecond=(end.microsecond // 1000) * 1000)
    start = end - timedelta(hours=hours)

    def timestamp(value):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    where = f"user_id = '{user}' AND scope = 'tenant' AND observed_at >= TIMESTAMP '{timestamp(start)}' AND observed_at < TIMESTAMP '{timestamp(end)}'"
    if host_id is not None:
        where += f" AND host_id = '{identifier(host_id)}'"
    return {
        "sql": f"SELECT * FROM {TABLE} WHERE {where} ORDER BY observed_at DESC LIMIT {limit + 1}",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "limit": limit,
    }


def evidence_key(principal, query_id):
    return f"tenant-evidence/{subject(principal.user_id)}/{identifier(query_id)}.json"


def cache_key(principal, name):
    if name not in {"overview", "measurements", "diagnosis", "agent"}:
        raise ValueError("Unknown cache")
    return f"tenant-cache/{subject(principal.user_id)}/{name}.json"
