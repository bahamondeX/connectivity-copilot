"""Reconcile CDK with the approved IAM-only plan, without rebuilding identity IAM.

Inputs here are reviewed declarations, not a claim to have read the live role.
Actual role/trust/inline/attached-policy checks remain the deployment guard's job.
"""

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from worker_iam_guard import ACCOUNT, BOUNDARY, ROLE, ROOT, desired_template, load_inputs  # noqa: E402


def reviewed_worker_resources(root=ROOT):
    approved, _, _ = load_inputs(root)
    props = approved["Properties"]
    declaration = {
        "Arn": f"arn:aws:iam::{ACCOUNT}:role/connectivity-copilot-tenant-worker",
        "Trust": copy.deepcopy(props["AssumeRolePolicyDocument"]),
        "InlinePolicyNames": ["TenantResources"],
        "Boundary": None,
    }
    planned, _ = desired_template(
        {"Resources": {ROLE: copy.deepcopy(approved)}},
        declaration,
        copy.deepcopy(props["Policies"][0]["PolicyDocument"]),
        [],
        root=root,
    )
    return {name: copy.deepcopy(planned["Resources"][name]) for name in (ROLE, BOUNDARY)}


def reconcile_worker_properties(existing, reviewed, root=ROOT):
    approved, _, _ = load_inputs(root)
    if existing != approved["Properties"]:
        raise ValueError("worker_base_identity_drift_requires_review")
    return copy.deepcopy(reviewed[ROLE]["Properties"])
