import argparse
import json
from pathlib import Path

from .probe import measure
from .store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/copilot.db")
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser("replay")
    seed.add_argument("path")
    export = commands.add_parser("export")
    export.add_argument("path")
    probe = commands.add_parser("probe")
    probe.add_argument("target")
    probe.add_argument("--config", required=True)
    args = parser.parse_args()
    store = Store(args.db)
    if args.command == "replay":
        rows = json.loads(Path(args.path).read_text())
        for row in rows:
            row["mode"] = "replay"
            row["id"] = "replay:" + row["id"].removeprefix("replay:")
        print(json.dumps({"inserted": sum(store.put(r) for r in rows), "total": store.count()}))
    elif args.command == "export":
        print(json.dumps(store.export(args.path)))
    else:
        config = json.loads(Path(args.config).read_text())
        if not config.get("authorization_reference"):
            raise SystemExit("Missing authorization reference")
        row = measure(args.target, config["allowed_urls"], config.get("vantage", "local-unknown"))
        store.put(row)
        print(json.dumps(row))


if __name__ == "__main__":
    main()
