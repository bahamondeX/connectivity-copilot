"""Packaging scaffold: requires curl bundled for the selected Lambda architecture.
Does not persist to S3 yet; do not schedule until durable storage is implemented.
"""

import json
import os

from .probe import measure


def handler(event, context):
    config = json.loads(os.environ.get("COPILOT_TARGET_CONFIG", "{}"))
    if not config.get("authorization_reference"):
        raise ValueError("Configure approved targets before invoking")
    target = event["target"]
    return measure(
        target, config.get("allowed_urls", []), os.environ.get("AWS_REGION", "unknown"), event.get("id")
    )
