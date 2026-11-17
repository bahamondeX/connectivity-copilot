"""Fresh pinned Linux wheels, not patched copies of previous deployment ZIPs."""

import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"


def main():
    BUILD.mkdir(exist_ok=True)
    manifest = {}
    for kind, platform in [("lambda", "x86_64-manylinux_2_28"), ("agent", "aarch64-manylinux_2_28")]:
        target = BUILD / kind
        # Only this generated dependency directory may be replaced.
        if target.exists():
            shutil.rmtree(target)
        target.mkdir()
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--no-config",
                "--target",
                str(target),
                "--python",
                __import__("sys").executable,
                "--python-platform",
                platform,
                "--only-binary",
                ":all:",
                "-r",
                str(ROOT / f"requirements-{kind}.lock"),
            ],
            check=True,
        )
        for source in (ROOT / "deploy").glob("*.py"):
            if source.name.startswith("test_") or source.name not in {
                "cloud_runtime.py",
                "api_runtime.py",
                "safe_probe.py",
                "evidence.py",
                "http_semantics.py",
                "freshness.py",
                "agent_runtime.py",
                "tenant_api.py",
                "auth_triggers.py",
                "tenant_workers.py",
                "proxy_ingest_api.py",
                "proxy_management.py",
                "proxy_runtime.py",
                "mcp_api.py",
                "mcp_readers.py",
            }:
                continue
            shutil.copyfile(source, target / source.name)
        shutil.copytree(ROOT / "copilot", target / "copilot", ignore=shutil.ignore_patterns("__pycache__"))
        artifact = BUILD / f"{kind}.zip"
        with zipfile.ZipFile(artifact, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(target.rglob("*")):
                if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc":
                    info = zipfile.ZipInfo(str(file.relative_to(target)), date_time=(2026, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o644 << 16
                    archive.writestr(info, file.read_bytes())
        sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
        item = {"key": f"artifacts/phase2/{kind}-{sha}.zip", "sha256": sha, "file": str(artifact)}
        for role in ["collector", "tool", "api"] if kind == "lambda" else ["agent"]:
            manifest[role] = item
    (BUILD / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: {"sha256": v["sha256"]} for k, v in manifest.items()}))


if __name__ == "__main__":
    main()
