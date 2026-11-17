"""Enable existing verified project schedules. Can be rerun without duplication."""

import json
from datetime import datetime, timedelta, timezone

from deploy_update import ACCOUNT, ROOT, aws


def main():
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    results = []
    for name, delay in [("connectivity-probes", 1), ("connectivity-analysis", 2)]:
        schedule = aws("scheduler", "get-schedule", name=name, group_name="connectivity-copilot")
        params = {
            "name": name,
            "group_name": "connectivity-copilot",
            "schedule_expression": schedule["ScheduleExpression"],
            "flexible_time_window": schedule["FlexibleTimeWindow"],
            "target": schedule["Target"],
            "state": "ENABLED",
        }
        if schedule["State"] != "ENABLED":
            params["start_date"] = (datetime.now(timezone.utc) + timedelta(minutes=delay)).isoformat()
            aws("scheduler", "update-schedule", **params)
        results.append({"name": name, "state": "ENABLED", "rate": schedule["ScheduleExpression"]})
    (ROOT / "enabled-schedules.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results))


if __name__ == "__main__":
    main()
