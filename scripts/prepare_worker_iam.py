"""Prepare ONLY local IAM template/receipt files from fresh read-only snapshots."""

import argparse
import json
from pathlib import Path

from worker_iam_guard import desired_template, guard_iam_delta, mcp_flag_template, rollback_template


def read(path):
    value = json.loads(Path(path).read_text())
    return json.loads(value) if isinstance(value, str) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--inline", required=True)
    parser.add_argument("--attached", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--enable-mcp", action="store_true", help="Also permit ONLY TenantApi MCP_ENABLED=1")
    parser.add_argument("--changes", help="ALL ResourceChange entries from the proposed CFN change set")
    args = parser.parse_args()
    current = read(args.template)
    desired, receipt = desired_template(
        current, read(args.role), read(args.inline), read(args.attached), enable_mcp=args.enable_mcp
    )
    if args.changes:
        guard_iam_delta(current, desired, read(args.changes), enable_mcp=args.enable_mcp)
        receipt["changes_verified"] = True
    # Confirm a fresh-state rollback can preserve every unrelated field.
    rolled = rollback_template(desired, receipt)
    expected = mcp_flag_template(current) if args.enable_mcp else current
    if rolled != expected:
        raise ValueError("rollback_roundtrip_failed")
    output = Path(args.output)
    if output.exists():
        raise ValueError("refuse_overwrite_existing_plan")
    output.mkdir(parents=True)
    for name, value in [("desired-template.json", desired), ("receipt.json", receipt)]:
        (output / name).write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps({"prepared": True, "applied": False, "output": str(output)}))


if __name__ == "__main__":
    main()
