"""Distinguish first-hop HTTP observations from application availability."""


def classify_http(code):
    if 200 <= code < 300:
        return "ok"
    if 300 <= code < 400:
        return "redirect"
    return "http_error"


def is_redirect(row):
    code = row.get("http_status")
    return code is not None and 300 <= code < 400


def is_failure(row):
    return row.get("status") not in {"ok", "redirect"}
