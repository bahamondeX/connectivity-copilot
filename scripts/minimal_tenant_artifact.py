"""Offline template/changeset guard. Never uploads or calls AWS."""

import argparse
import json
from pathlib import Path

from scripts.active_release_guard import artifact_template, guard_active_release

STACK = "ConnectivityCopilotTenants"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("code", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--resources", nargs="+", choices=["TenantApi", "TenantWorker"], required=True)
    parser.add_argument("--changes", type=Path, help="JSON array of ALL change-set entries, across pages")
    args = parser.parse_args()
    current = json.loads(args.current.read_text())
    desired = artifact_template(
        STACK, current, json.loads(args.code.read_text()), None, resources=args.resources
    )
    changes = json.loads(args.changes.read_text()) if args.changes else []
    proof = guard_active_release(STACK, current, desired, changes, resources=args.resources)
    # Refuse to replace an existing template/evidence file.
    with args.output.open("x") as output:
        output.write(json.dumps(desired, indent=2) + "\n")
    print(json.dumps({**proof, "selected_resources": args.resources, "cloud_actions": False}))


if __name__ == "__main__":
    main()
