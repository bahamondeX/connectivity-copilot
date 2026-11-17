"""Offline deterministic packaging using an already reviewed dependency directory.

No pip/network, no upload, no changes to existing deployment artifacts.
"""

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def package(dependencies, output):
    dependencies, output = Path(dependencies), Path(output)
    if not dependencies.is_dir() or output.exists():
        raise ValueError("existing_dependencies_and_new_output_required")
    files = {}
    handlers = {p.name for p in (ROOT / "deploy").glob("*.py")}
    for file in sorted(dependencies.rglob("*")):
        rel = file.relative_to(dependencies)
        if file.is_symlink():
            raise ValueError("dependency_symlink_forbidden")
        if file.is_file() and rel.parts[0] != "copilot" and str(rel) not in handlers:
            if "__pycache__" not in rel.parts and file.suffix != ".pyc":
                files[str(rel)] = file.read_bytes()
    for required in ("boto3/__init__.py", "botocore/__init__.py"):
        if required not in files:
            raise ValueError("reviewed_sdk_dependencies_required")
    for file in sorted((ROOT / "copilot").rglob("*")):
        if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc":
            files[str(file.relative_to(ROOT))] = file.read_bytes()
    files["canary_runtime.py"] = (ROOT / "deploy/canary_runtime.py").read_bytes()
    files["canary_observer.py"] = (ROOT / "deploy/canary_observer.py").read_bytes()
    # Exclusive create: never overwrite any artifact/work from another thread.
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return {
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "size": output.stat().st_size,
        "members": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())},
        "deployable": False,
        "reason": "requires dependency provenance, IAM and live-approval review",
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("dependencies", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(package(args.dependencies, args.output), indent=2))
