"""Closed CloudFormation artifact dependency graph; never authorizes IAM edits."""

LINKS = {
    "TenantSchedule": ("TenantDispatcher", "TenantScheduleRole", "connectivity-copilot-tenant-scheduler"),
    "TenantRetentionSchedule": (
        "TenantMaintenance",
        "TenantMaintenanceScheduleRole",
        "connectivity-copilot-tenant-maintenance-scheduler",
    ),
}


def detail(property_name, parent):
    return {
        "Target": {"Attribute": "Properties", "Name": property_name, "RequiresRecreation": "Never"},
        "Evaluation": "Dynamic",
        "ChangeSource": "ResourceAttribute",
        "CausingEntity": parent + ".Arn",
    }


def unchanged(current, desired, name, kind):
    old = current.get("Resources", {}).get(name)
    if not isinstance(old, dict) or old != desired.get("Resources", {}).get(name) or old.get("Type") != kind:
        raise ValueError("artifact_graph_resource_changed:" + name)
    return old["Properties"]


def exact_change(change, kind, details):
    if (
        change.get("Action") != "Modify"
        or change.get("Replacement") != "False"
        or change.get("Scope") != ["Properties"]
        or change.get("ResourceType") != kind
    ):
        raise ValueError("artifact_graph_change_shape")
    actual = change.get("Details", [])
    if len(actual) != len(details) or any(actual.count(expected) != 1 for expected in details):
        raise ValueError("artifact_graph_detail_set")


def validated_graph_nodes(current, desired, changes, changed_parents):
    entries = {}
    for item in changes:
        change = item.get("ResourceChange", {})
        name = change.get("LogicalResourceId")
        if name in entries:
            raise ValueError("duplicate_changeset_resource")
        entries[name] = change
    valid = set()
    for schedule, (function, role, role_name) in LINKS.items():
        if role in entries:
            if function not in changed_parents:
                raise ValueError("artifact_graph_function_parent_missing")
            props = unchanged(current, desired, role, "AWS::IAM::Role")
            try:
                reference = props["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError("artifact_graph_policy_path") from exc
            if props.get("RoleName") != role_name or reference != {"Fn::GetAtt": [function, "Arn"]}:
                raise ValueError("artifact_graph_role_reference")
            exact_change(entries[role], "AWS::IAM::Role", [detail("Policies", function)])
            valid.add(role)
        if schedule in entries:
            if role not in valid or function not in changed_parents:
                raise ValueError("artifact_graph_role_parent_missing")
            props = unchanged(current, desired, schedule, "AWS::Scheduler::Schedule")
            target = props.get("Target", {})
            if target.get("Arn") != {"Fn::GetAtt": [function, "Arn"]} or target.get("RoleArn") != {
                "Fn::GetAtt": [role, "Arn"]
            }:
                raise ValueError("artifact_graph_schedule_references")
            exact_change(
                entries[schedule],
                "AWS::Scheduler::Schedule",
                [detail("Target", function), detail("Target", role)],
            )
            valid.add(schedule)
    return valid
