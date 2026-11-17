"""Read-only AWS custom-policy simulation. No create/update/attach/invoke APIs.

Uses conspicuously synthetic review UUIDs, not actual namespace authorization.
Does not validate effective deployed roles, trusts, SCPs or live data isolation.
"""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path

import boto3
from botocore.config import Config

from copilot.canary_control import Pin

audit = import_module("scripts.audit_canary_permissions")
boundary, matrix = audit.boundary, audit.matrix

supplement = import_module("infra.canary_supplement").supplement
ROOT = Path(__file__).resolve().parents[1]


def review_pin():
    run, user, namespace, host, job = [f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 6)]
    return Pin(
        run,
        user,
        namespace,
        host,
        job,
        "connectivity-canary-" + run,
        {
            "user_id": user,
            "namespace_id": namespace,
            "host_id": host,
            "route_id": "synthetic-review",
            "upstream_id": None,
            "transport": "unknown",
        },
        "a" * 64,
        1,
        "b" * 64,
    )


def policies(pin, kind):
    baseline = json.loads((ROOT / "docs/CANARY_IAM_BASELINE_UNAPPROVED.json").read_text())["Policies"][0][
        "Policy"
    ]
    extra = supplement(pin, kind)
    return [baseline, extra], boundary(pin, kind)


def cases(pin, kind):
    result = matrix(pin, kind)["cases"]
    name = pin.function_name + ("-wd" if kind == "watchdog" else "")
    logs = "arn:aws:logs:us-east-1:414135856271:log-group:/aws/lambda/"
    for action in ["logs:CreateLogStream", "logs:PutLogEvents"]:
        for target, allowed in [(name, True), ("connectivity-copilot-proxy-consumer", False)]:
            result.append(
                {
                    "case": action + ":" + target,
                    "action": action,
                    "resource": logs + target + ":log-stream:review",
                    "context": {},
                    "expected": allowed,
                }
            )
    glue = "arn:aws:glue:us-east-1:414135856271:"
    for action in ["glue:GetDatabase", "glue:GetTable", "glue:GetPartitions", "glue:UpdateTable"]:
        for target, allowed in [
            ("catalog", True),
            ("database/connectivity_copilot", True),
            ("database/foreign", False),
        ]:
            result.append(
                {
                    "case": action + ":" + target,
                    "action": action,
                    "resource": glue + target,
                    "context": {},
                    "expected": allowed,
                }
            )
    # Never broaden to IAM PassRole or Glue PassConnection as a side effect of
    # generic UpdateTable operation-reference variants.
    for action in ["iam:PassRole", "glue:PassConnection", "logs:CreateLogGroup", "logs:DeleteLogGroup"]:
        result.append({"case": action, "action": action, "resource": "*", "context": {}, "expected": False})
    return result


def run(session, output, *, pin=None, template=None):
    if output.exists():
        raise ValueError("refuse_overwrite_receipt")
    config = Config(connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 1})
    identity = session.client("sts", region_name="us-east-1", config=config).get_caller_identity()
    if identity.get("Account") != "414135856271":
        raise PermissionError("unexpected_account")
    iam = session.client("iam", region_name="us-east-1", config=config)
    analyzer = session.client("accessanalyzer", region_name="us-east-1", config=config)
    is_review = pin is None
    pin = review_pin() if pin is None else pin
    pin.validate()
    receipt = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "account": identity["Account"],
        "cloud_resources_changed": False,
        "synthetic_scope_only": True,
        "real_pin_supplied": not is_review,
        "run_id": pin.run_id,
        "effective_role_permissions_verified": False,
        "checks": [],
        "validation": {},
    }
    for kind in ["consumer", "watchdog", "observer", "scheduler"] if template else ["consumer", "watchdog"]:
        if template:
            logical = kind.title()
            identity_policies = [
                p["PolicyDocument"] for p in template["Resources"][logical + "Role"]["Properties"]["Policies"]
            ]
            cap = template["Resources"][logical + "Boundary"]["Properties"]["PolicyDocument"]
        else:
            identity_policies, cap = policies(pin, kind)
        for name, doc in [
            *[("identity" + str(i), p) for i, p in enumerate(identity_policies)],
            ("boundary", cap),
        ]:
            response = analyzer.validate_policy(
                policyDocument=json.dumps(doc), policyType="IDENTITY_POLICY", locale="EN"
            )
            if response.get("nextToken"):
                raise ValueError("validation_incomplete")
            receipt["validation"][kind + ":" + name] = response.get("findings", [])
        receipt[kind + "_policy_hash"] = hashlib.sha256(
            json.dumps([*identity_policies, cap], sort_keys=True).encode()
        ).hexdigest()
        if kind in {"consumer", "watchdog"}:
            checks = cases(pin, kind)
        else:
            function = f"arn:aws:lambda:us-east-1:414135856271:function:{pin.function_name}"
            checks = []
            for action, resource, expected in (
                [
                    ("lambda:GetFunctionConcurrency", function, True),
                    ("lambda:PutFunctionConcurrency", function, False),
                    (
                        "athena:StartQueryExecution",
                        "arn:aws:athena:us-east-1:414135856271:workgroup/connectivity-copilot",
                        False,
                    ),
                    (
                        "dynamodb:PutItem",
                        "arn:aws:dynamodb:us-east-1:414135856271:table/connectivity-copilot-control",
                        False,
                    ),
                ]
                if kind == "observer"
                else [
                    ("lambda:InvokeFunction", function + "-wd", True),
                    ("lambda:InvokeFunction", function + "-obs", True),
                    ("lambda:InvokeFunction", function, False),
                ]
            ):
                checks.append(
                    {
                        "case": action + resource,
                        "action": action,
                        "resource": resource,
                        "expected": expected,
                        "context": {},
                    }
                )
        for case in checks:
            context = [
                {"ContextKeyName": key, "ContextKeyValues": value, "ContextKeyType": "stringList"}
                for key, value in case["context"].items()
            ]
            response = iam.simulate_custom_policy(
                PolicyInputList=[json.dumps(doc) for doc in identity_policies],
                PermissionsBoundaryPolicyInputList=[json.dumps(cap)],
                ActionNames=[case["action"]],
                ResourceArns=[case["resource"]],
                ContextEntries=context,
            )
            result = response.get("EvaluationResults", [])
            if response.get("IsTruncated") or len(result) != 1:
                raise ValueError("simulation_incomplete")
            decision = result[0]["EvalDecision"]
            missing = result[0].get("MissingContextValues", [])
            receipt["checks"].append(
                {
                    "kind": kind,
                    "case": case["case"],
                    "decision": decision,
                    "missing_context": missing,
                    "pass": (decision == "allowed") == case["expected"]
                    and (not case["expected"] or not missing),
                }
            )
    receipt["passed"] = all(c["pass"] for c in receipt["checks"]) and not any(
        f["findingType"] in {"ERROR", "SECURITY_WARNING"} for v in receipt["validation"].values() for f in v
    )
    with output.open("x") as file:
        json.dump(receipt, file, indent=2)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pin", type=Path)
    parser.add_argument("--template", type=Path)
    args = parser.parse_args()
    pin_data = json.loads(args.pin.read_text()) if args.pin else None
    selected_pin = Pin(**pin_data.get("pin", pin_data)) if pin_data else None
    selected_template = json.loads(args.template.read_text()) if args.template else None
    result = run(
        boto3.Session(region_name="us-east-1"), args.output, pin=selected_pin, template=selected_template
    )
    print(
        json.dumps(
            {
                "passed": result["passed"],
                "checks": len(result["checks"]),
                "failed": [c for c in result["checks"] if not c["pass"]],
                "finding_types": {k: [f["findingType"] for f in v] for k, v in result["validation"].items()},
            }
        )
    )
