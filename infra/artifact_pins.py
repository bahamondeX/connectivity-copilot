"""Pure code-location reconciliation after a verified version-pinned release."""

import copy
import re


def version(config, key):
    value = config[key]
    if not isinstance(value, str) or not value.strip() or value == "null" or len(value) > 1024:
        raise ValueError("invalid_artifact_version:" + key)
    return value


def services_code(config, bucket, logical=None):
    prefix = {"TenantApi": "Api", "TenantWorker": "Worker"}.get(logical)
    if prefix and (prefix + "Artifact" in config or prefix + "ArtifactVersion" in config):
        key = config.get(prefix + "Artifact", "")
        if not isinstance(key, str) or not re.fullmatch(r"artifacts/[a-zA-Z0-9/_-]+[a-f0-9]{64}\.zip", key):
            raise ValueError("content_addressed_resource_artifact_required")
        if prefix + "ArtifactVersion" not in config:
            raise ValueError("resource_artifact_version_required")
        return {
            "S3Bucket": bucket,
            "S3Key": key,
            "S3ObjectVersion": version(config, prefix + "ArtifactVersion"),
        }
    code = {"S3Bucket": bucket, "S3Key": config["ServicesArtifact"]}
    if "ServicesArtifactVersion" in config:
        code["S3ObjectVersion"] = version(config, "ServicesArtifactVersion")
    return code


def agent_code(existing, manifest, config):
    code = copy.deepcopy(existing)
    code["Prefix"] = manifest["agent"]["key"]
    # Never retain a base-template version belonging to a different build key.
    code.pop("VersionId", None)
    if "AgentArtifactVersion" in config:
        if config.get("AgentArtifactKey") != code["Prefix"]:
            raise ValueError("agent_artifact_version_key_mismatch")
        code["VersionId"] = version(config, "AgentArtifactVersion")
    return code
