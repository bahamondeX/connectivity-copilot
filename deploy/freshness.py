"""Recalculate cached-evidence freshness at serving time, not at collection time."""

from datetime import datetime, timezone


def age_seconds(value, now):
    if not value:
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return None
        return max(0, (now - timestamp).total_seconds())
    except (ValueError, TypeError):
        return None


def mark_freshness(data, name, now=None):
    now = now or datetime.now(timezone.utc)
    age = age_seconds(data.get("generated_at"), now)
    budget = 1200 if name == "agent" else 900
    data["freshness"] = {
        "served_at": now.isoformat(),
        "cache_age_seconds": age,
        "stale": age is None or age > budget,
        "threshold_seconds": budget,
    }
    for fact in data.get("facts", []):
        observed_age = age_seconds(fact.get("latest"), now)
        fact["stale"] = observed_age is None or observed_age > 900
    if name == "agent":
        evidence_age = age_seconds(data.get("evidence_latest"), now)
        data["freshness"]["evidence_age_seconds"] = evidence_age
        data["freshness"]["stale_evidence"] = evidence_age is None or evidence_age > 900
    return data
