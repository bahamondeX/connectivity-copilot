"""Conservative local subset evaluation; never an AWS effective-IAM attestation.

Only Allow statements, exact supported conditions, ordinary wildcards. Unknown
features deny. Does not evaluate SCPs, resource policies, sessions or role trust.
"""

from fnmatch import fnmatchcase
from importlib import import_module

# infra is an existing non-package CDK source directory; avoid assigning a
# second static module identity in the repository's mypy invocation.
boundary = import_module("infra.canary_boundary").boundary
release = import_module("infra.proxy_release")
DDB, S3, WG = release.DDB, release.S3, release.WG


def values(value):
    return value if isinstance(value, list) else [value]


def permits(document, action, resource, context=None):
    context = context or {}
    for statement in document.get("Statement", []):
        # Any explicit Deny/unsupported statement makes this evaluator decline the
        # whole document rather than pretend full IAM precedence implementation.
        if statement.get("Effect") != "Allow" or set(statement) - {
            "Sid",
            "Effect",
            "Action",
            "Resource",
            "Condition",
        }:
            return False
    for statement in document.get("Statement", []):
        if not any(fnmatchcase(action.lower(), a.lower()) for a in values(statement["Action"])):
            continue
        if not any(fnmatchcase(resource, r) for r in values(statement["Resource"])):
            continue
        okay = True
        for operator, terms in statement.get("Condition", {}).items():
            for key, expected in terms.items():
                actual = context.get(key)
                if operator == "Null":
                    okay &= (actual is None or actual == []) == (expected == "true")
                elif operator == "ForAllValues:StringEquals":
                    okay &= (
                        actual is not None
                        and bool(actual)
                        and all(v in values(expected) for v in values(actual))
                    )
                elif operator in {"StringEquals", "StringLike"}:
                    okay &= (
                        actual is not None
                        and bool(values(actual))
                        and all(
                            any(
                                fnmatchcase(v, pattern) if operator == "StringLike" else v == pattern
                                for pattern in values(expected)
                            )
                            for v in values(actual)
                        )
                    )
                else:
                    okay = False
        if okay:
            return True
    return False


def matrix(pin, kind, identity=None):
    cap = boundary(pin, kind)
    cases = [
        (
            "journal",
            "dynamodb:PutItem",
            DDB + "control",
            {"dynamodb:LeadingKeys": ["CANARY_RUN#" + pin.run_id]},
            True,
        ),
        (
            "foreign_journal",
            "dynamodb:PutItem",
            DDB + "control",
            {"dynamodb:LeadingKeys": ["CANARY_RUN#foreign"]},
            False,
        ),
        ("missing_key", "dynamodb:UpdateItem", DDB + "control", {}, False),
        (
            "mixed_keys",
            "dynamodb:UpdateItem",
            DDB + "control",
            {"dynamodb:LeadingKeys": ["INGEST_JOB#" + pin.job_id, "SYSTEM"]},
            False,
        ),
        ("global_write", "dynamodb:UpdateItem", DDB + "control", {"dynamodb:LeadingKeys": ["SYSTEM"]}, False),
        (
            "user_write",
            "dynamodb:UpdateItem",
            DDB + "control",
            {"dynamodb:LeadingKeys": ["USER#" + pin.user_id]},
            False,
        ),
        ("purge", "s3:DeleteObject", S3 + "/warehouse/proxy_events/object", {}, False),
        ("model", "bedrock:InvokeModel", "*", {}, False),
        ("admin", "iam:PutRolePolicy", "*", {}, False),
        ("shared_workgroup", "athena:StartQueryExecution", WG, {}, True),
        ("foreign_workgroup", "athena:StartQueryExecution", WG + "-other", {}, False),
        (
            "shared_table_update",
            "glue:UpdateTable",
            "arn:aws:glue:us-east-1:414135856271:table/connectivity_copilot/proxy_events",
            {},
            True,
        ),
        (
            "foreign_table_update",
            "glue:UpdateTable",
            "arn:aws:glue:us-east-1:414135856271:table/connectivity_copilot/other",
            {},
            False,
        ),
        (
            "consumer_concurrency",
            "lambda:PutFunctionConcurrency",
            "arn:aws:lambda:us-east-1:414135856271:function:" + pin.function_name,
            {},
            kind == "watchdog",
        ),
        (
            "production_concurrency",
            "lambda:PutFunctionConcurrency",
            "arn:aws:lambda:us-east-1:414135856271:function:connectivity-copilot-proxy-consumer",
            {},
            False,
        ),
    ]
    results = []
    for name, action, resource, context, expected in cases:
        allowed = permits(cap, action, resource, context)
        results.append(
            {
                "case": name,
                "action": action,
                "resource": resource,
                "context": context,
                "boundary": allowed,
                "expected": expected,
                "candidate_intersection": allowed
                and identity is not None
                and permits(identity, action, resource, context),
            }
        )
    return {
        "aws_effective_permissions_verified": False,
        "cases": results,
        "boundary_checks_pass": all(r["boundary"] == r["expected"] for r in results),
        "missing_identity_allowances": [
            r["case"] for r in results if r["expected"] and not r["candidate_intersection"]
        ],
    }
