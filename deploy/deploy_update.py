"""Update only the existing Connectivity Copilot deployment; no credentials in source."""

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REGION = "us-east-1"
ACCOUNT = "414135856271"
BUCKET = "connectivity-copilot-414135856271-us-east-1"
RUNTIME = "connectivity_copilot-335t2IFSMl"


def aws(service, operation, **args):
    command = ["aws", service, operation, "--region", REGION, "--output", "json", "--no-cli-pager"]
    for key, value in args.items():
        command += [
            "--" + key.replace("_", "-"),
            json.dumps(value) if isinstance(value, (dict, list)) else str(value),
        ]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def package(original, target, replacements):
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
        for item in source.infolist():
            if item.filename not in replacements:
                output.writestr(item, source.read(item.filename))
        for name in replacements:
            output.write(ROOT / name, name)


def main():
    caller = aws("sts", "get-caller-identity")
    if caller["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    results = {}
    for kind, replacements in [
        ("lambda", ["cloud_runtime.py", "http_semantics.py"]),
        ("api", ["api_runtime.py", "freshness.py", "cloud_runtime.py", "http_semantics.py"]),
        ("agent", ["agent_runtime.py", "evidence.py", "http_semantics.py"]),
    ]:
        artifact = Path("/tmp") / ("copilot-" + kind + "-v2.zip")
        package("/tmp/copilot-" + ("lambda" if kind == "api" else kind) + "-v1.zip", artifact, replacements)
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        key = "artifacts/" + kind + "-" + digest[:16] + ".zip"
        aws("s3api", "put-object", bucket=BUCKET, key=key, body=str(artifact))
        results[kind] = {"key": key, "sha256": digest}
        print(json.dumps({"uploaded": kind, "key": key}), flush=True)
        if kind in {"lambda", "api"}:
            update = aws(
                "lambda",
                "update-function-code",
                function_name="connectivity-copilot-" + ("collector" if kind == "lambda" else "api"),
                s3_bucket=BUCKET,
                s3_key=key,
            )
            results[kind]["code_sha256"] = update["CodeSha256"]
        else:
            result = aws(
                "bedrock-agentcore-control",
                "update-agent-runtime",
                agent_runtime_id=RUNTIME,
                agent_runtime_artifact={
                    "codeConfiguration": {
                        "code": {"s3": {"bucket": BUCKET, "prefix": key}},
                        "runtime": "PYTHON_3_12",
                        "entryPoint": ["agent_runtime.py"],
                    }
                },
                role_arn=f"arn:aws:iam::{ACCOUNT}:role/connectivity-copilot-agent",
                network_configuration={"networkMode": "PUBLIC"},
                protocol_configuration={"serverProtocol": "HTTP"},
                environment_variables={
                    "MODEL_ID": "us.amazon.nova-lite-v1:0",
                    "TOOL_FUNCTION": "connectivity-copilot-tool",
                },
            )
            results[kind]["version"] = result["agentRuntimeVersion"]
    (ROOT / "deployment-artifacts.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
