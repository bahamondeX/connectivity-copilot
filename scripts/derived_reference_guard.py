"""Exact unchanged GetAtt(Arn) dependencies reported by CloudFormation.

Rules are static, reviewed call-site allowlists, never receipt/client input.
This does not authorize property edits, Ref/Sub derivations or arbitrary parents.
"""


def guard_unchanged_arn_reference(current, desired, change, *, rules, changed_parents):
    name = change.get("LogicalResourceId")
    if name not in rules:
        return False
    resource_type, detail_name, path, parent = rules[name]
    old = current.get("Resources", {}).get(name)
    new = desired.get("Resources", {}).get(name)
    if (
        not isinstance(old, dict)
        or old != new
        or old.get("Type") != resource_type
        or parent not in changed_parents
        or parent not in current.get("Resources", {})
        or parent not in desired.get("Resources", {})
        or current["Resources"][parent] == desired["Resources"][parent]
    ):
        raise ValueError("derived_reference_template_or_parent_changed")
    value = old.get("Properties", {})
    for part in path:
        if not isinstance(value, dict) or part not in value:
            raise ValueError("derived_reference_path_missing")
        value = value[part]
    if value != {"Fn::GetAtt": [parent, "Arn"]}:
        raise ValueError("derived_reference_must_be_exact_getatt_arn")
    expected_detail = {
        "Target": {"Attribute": "Properties", "Name": detail_name, "RequiresRecreation": "Never"},
        "Evaluation": "Dynamic",
        "ChangeSource": "ResourceAttribute",
        "CausingEntity": parent + ".Arn",
    }
    if (
        change.get("Action") != "Modify"
        or change.get("Replacement") != "False"
        or change.get("ResourceType") != resource_type
        or change.get("Scope") != ["Properties"]
        or change.get("Details") != [expected_detail]
    ):
        raise ValueError("unreviewed_derived_reference_details")
    return True
