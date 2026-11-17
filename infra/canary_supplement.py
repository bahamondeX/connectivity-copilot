"""Explicit transitive SQL and Lambda log grants absent from SDK static analysis.

Not a replacement for the generated SDK identity policy or independent boundary.
No policy attachment/client creation. SQL/Iceberg metadata rights remain shared.
"""

from .proxy_release import allow, document, sql_permissions


def supplement(pin, kind):
    pin.validate()
    if kind not in {"consumer", "watchdog"}:
        raise ValueError("unknown_canary_role")
    function = pin.function_name + ("-wd" if kind == "watchdog" else "")
    statements = sql_permissions()
    for statement in statements:
        statement["Action"] = [action for action in statement["Action"] if action != "s3:DeleteObject"]
    statements.append(
        allow(
            ["logs:CreateLogStream", "logs:PutLogEvents"],
            f"arn:aws:logs:us-east-1:414135856271:log-group:/aws/lambda/{function}:log-stream:*",
        )
    )
    return document(statements)
