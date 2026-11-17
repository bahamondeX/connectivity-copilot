"""Independent candidate permission boundary, NOT an identity policy or deployment.

Caps the unapproved Autopilot identity baseline. SQL still touches shared Iceberg
metadata; this is not tenant isolation. Real IAM simulation is a release gate.
"""

from .proxy_release import DDB, S3, WG, allow, document, sql_permissions


def keys(values):
    return {
        "ForAllValues:StringEquals": {"dynamodb:LeadingKeys": values},
        "Null": {"dynamodb:LeadingKeys": "false"},
    }


def boundary(pin, kind):
    pin.validate()
    if kind not in {"consumer", "watchdog"}:
        raise ValueError("unknown_canary_role")
    journal = "CANARY_RUN#" + pin.run_id
    namespace = "INGEST_NS#" + pin.namespace_id
    job = "INGEST_JOB#" + pin.job_id
    budget = "CANARY_BUDGET#" + pin.run_id
    receipt = f"INGEST#{pin.user_id}#{pin.namespace_id}"
    function = pin.function_name + ("-wd" if kind == "watchdog" else "")
    statements = [
        allow(["sts:GetCallerIdentity"], "*"),
        allow(
            ["dynamodb:GetItem"],
            DDB + "control",
            keys([journal, namespace, job] + ([receipt] if kind == "consumer" else [])),
        ),
        allow(["dynamodb:PutItem"], DDB + "control", keys([journal])),
        allow(
            ["dynamodb:UpdateItem"],
            DDB + "control",
            keys([namespace, job] + ([budget] if kind == "consumer" else [])),
        ),
        allow(
            ["logs:CreateLogStream", "logs:PutLogEvents"],
            f"arn:aws:logs:us-east-1:414135856271:log-group:/aws/lambda/{function}:*",
        ),
        allow(
            ["athena:GetWorkGroup", "athena:StartQueryExecution", "athena:GetQueryExecution"]
            + (["athena:GetQueryResults"] if kind == "consumer" else ["athena:StopQueryExecution"]),
            WG,
        ),
    ]
    if kind == "consumer":
        statements.extend(
            [
                allow(
                    ["dynamodb:GetItem", "dynamodb:ConditionCheckItem"],
                    [DDB + "users", DDB + "hosts"],
                    keys([pin.user_id]),
                ),
                allow(["dynamodb:ConditionCheckItem"], DDB + "control", keys([namespace, "SYSTEM"])),
                allow(
                    ["s3:GetObject", "s3:GetObjectVersion"],
                    [
                        S3 + f"/proxy-raw/{pin.user_id}/{pin.namespace_id}/*",
                        S3 + f"/proxy-evidence/{pin.user_id}/{pin.namespace_id}/*",
                    ],
                ),
                allow(["s3:PutObject"], S3 + f"/proxy-evidence/{pin.user_id}/{pin.namespace_id}/*"),
            ]
        )
    else:
        statements.append(
            allow(
                [
                    "lambda:GetFunctionConfiguration",
                    "lambda:GetFunctionConcurrency",
                    "lambda:PutFunctionConcurrency",
                ],
                f"arn:aws:lambda:us-east-1:414135856271:function:{pin.function_name}",
            )
        )
    # The fixed INSERT-only SQL still needs shared table metadata/storage access.
    # Intentionally no delete allowance; if Athena needs delete for a real write,
    # fail closed and review rather than silently broadening this boundary.
    for statement in sql_permissions():
        statement["Action"] = [a for a in statement["Action"] if a != "s3:DeleteObject"]
        statements.append(statement)
    return document(statements)
