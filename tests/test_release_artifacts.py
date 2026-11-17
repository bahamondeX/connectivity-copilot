import copy
import io
import json
import subprocess
import zipfile

import boto3
import pytest
from moto import mock_aws

from scripts import release_artifacts as release


class Waiter:
    def wait(self, **kwargs):
        pass


class Paginator:
    def __init__(self, cfn):
        self.cfn = cfn

    def paginate(self, **kwargs):
        value = self.cfn.sets[kwargs["ChangeSetName"]]
        entries = value["entries"]
        for part in [entries[:1], entries[1:]]:
            yield {
                "StackId": value["stack"],
                "Status": "CREATE_COMPLETE",
                "ExecutionStatus": value["execution"],
                "Changes": part,
            }


class CFN:
    def __init__(self):
        self.templates = {}
        self.nonce = dict.fromkeys(release.STACKS, 0)
        self.sets = {}
        self.executed = []
        self.lose_ack = False
        for stack in release.STACKS:
            resources = {}
            for name in release.ALLOWED[stack]:
                props = {"Environment": {"Variables": {"GOOGLE": "preserve", "TenantActive": "1"}}}
                if name == "AgentRuntime":
                    props = {
                        "AgentRuntimeArtifact": {
                            "CodeConfiguration": {
                                "Code": {
                                    "S3": {"Bucket": release.BUCKET, "Prefix": "artifacts/old-agent.zip"}
                                }
                            }
                        }
                    }
                    kind = "AWS::BedrockAgentCore::Runtime"
                else:
                    props["Code"] = {"S3Bucket": release.BUCKET, "S3Key": "artifacts/old-lambda.zip"}
                    kind = "AWS::Lambda::Function"
                resources[name] = {"Type": kind, "Properties": props}
            self.templates[stack] = {"Resources": resources}

    def describe_stacks(self, StackName):
        return {
            "Stacks": [
                {
                    "StackName": StackName,
                    "StackId": StackName,
                    "StackStatus": "UPDATE_COMPLETE",
                    "CreationTime": "created",
                    "LastUpdatedTime": str(self.nonce[StackName]),
                }
            ]
        }

    def get_template(self, StackName, TemplateStage, ChangeSetName=None):
        value = self.sets[ChangeSetName]["template"] if ChangeSetName else self.templates[StackName]
        return {"TemplateBody": copy.deepcopy(value)}

    def create_change_set(self, **kwargs):
        stack = kwargs["StackName"]
        key = kwargs["ChangeSetName"]
        self.sets[key] = {
            "stack": stack,
            "template": json.loads(kwargs["TemplateBody"]),
            "execution": "AVAILABLE",
            "entries": [
                {"ResourceChange": {"LogicalResourceId": name, "Action": "Modify", "Replacement": "False"}}
                for name in sorted(release.ALLOWED[stack])
            ],
        }
        return {"Id": key}

    def get_waiter(self, name):
        return Waiter()

    def get_paginator(self, name):
        assert name == "describe_change_set"
        return Paginator(self)

    def execute_change_set(self, ChangeSetName, StackName, ClientRequestToken):
        value = self.sets[ChangeSetName]
        assert value["stack"] == StackName
        self.executed.append(StackName)
        self.templates[StackName] = copy.deepcopy(value["template"])
        self.nonce[StackName] += 1
        value["execution"] = "EXECUTE_COMPLETE"
        if self.lose_ack:
            self.lose_ack = False
            raise OSError("lost_execute_ack")


class Core:
    def __init__(self, cfn):
        self.cfn = cfn

    def get_agent_runtime(self, **kwargs):
        source = self.cfn.templates[release.STACKS[0]]["Resources"]["AgentRuntime"]["Properties"][
            "AgentRuntimeArtifact"
        ]["CodeConfiguration"]["Code"]["S3"]
        return {
            "status": "READY",
            "agentRuntimeVersion": "10",
            "agentRuntimeArtifact": {
                "codeConfiguration": {
                    "code": {
                        "s3": {
                            "bucket": source["Bucket"],
                            "prefix": source["Prefix"],
                            "versionId": source.get("VersionId"),
                        }
                    }
                }
            },
        }

    def get_agent_runtime_endpoint(self, **kwargs):
        return {
            "status": "READY",
            "liveVersion": "10",
            "targetVersion": "10",
            "agentRuntimeEndpointArn": "endpoint",
        }


class Session:
    def __init__(self, s3, cfn):
        self.clients = {"s3": s3, "cloudformation": cfn, "bedrock-agentcore-control": Core(cfn)}

    def client(self, name):
        return self.clients[name]


@pytest.fixture
def lab(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "copilot").mkdir()
    (root / "deploy").mkdir()
    (root / "copilot/__init__.py").write_text("# verified source\n")
    for name in release.REQUIRED_DEPLOY:
        (root / "deploy" / name).write_text("# " + name + "\n")
    for args in [
        ("init", "-q"),
        ("add", "."),
        ("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "fixture"),
    ]:
        subprocess.run(["git", *args], cwd=root, check=True)
    manifest = {}
    for kind, role in [("lambda", "api"), ("agent", "agent")]:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for file in sorted(root.glob("copilot/*")):
                archive.writestr(str(file.relative_to(root)), file.read_bytes())
            for file in sorted(root.glob("deploy/*")):
                archive.writestr(file.name, file.read_bytes())
        body = buffer.getvalue()
        sha = release.digest(body)
        file = tmp_path / (kind + ".zip")
        file.write_bytes(body)
        manifest[role] = {"file": str(file), "sha256": sha, "key": f"artifacts/phase2/{kind}-{sha}.zip"}
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=release.BUCKET)
        s3.put_bucket_versioning(Bucket=release.BUCKET, VersioningConfiguration={"Status": "Enabled"})
        for kind in ["lambda", "agent"]:
            s3.put_object(
                Bucket=release.BUCKET,
                Key=f"artifacts/old-{kind}.zip",
                Body=b"rollback",
                ServerSideEncryption="AES256",
            )
        cfn = CFN()
        yield root, manifest, Session(s3, cfn), tmp_path / "receipt.json", cfn


def test_prepare_and_execute_preserve_settings_order_and_rollback_versions(lab):
    root, manifest, session, receipt, cfn = lab
    result = release.prepare(session, manifest, receipt, root=root)
    assert result["status"] == "prepared"
    assert not cfn.executed
    assert all(item["rollback"] for item in result["stacks"])
    assert result["stacks"][1]["guard"]["changes"] == 5  # both pagination pages
    assert receipt.stat().st_mode & 0o777 == 0o600
    done = release.execute(session, receipt, root=root)
    assert done["status"] == "complete"
    assert cfn.executed == list(release.STACKS)
    assert (
        cfn.templates[release.STACKS[1]]["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"][
            "GOOGLE"
        ]
        == "preserve"
    )


def test_source_or_live_stack_drift_prevents_execution(lab):
    root, manifest, session, receipt, cfn = lab
    release.prepare(session, manifest, receipt, root=root)
    cfn.nonce[release.STACKS[0]] += 1
    with pytest.raises(ValueError, match="stack_nonce"):
        release.execute(session, receipt, root=root)
    assert not cfn.executed


def test_source_zip_mismatch_prevents_any_cloud_calls(lab):
    root, manifest, session, receipt, cfn = lab
    entry = {**manifest["api"], "kind": "lambda"}
    (root / "copilot/__init__.py").write_text("uncommitted\n")
    with pytest.raises(ValueError, match="clean_committed"):
        release.prepare(session, manifest, receipt, root=root)
    with zipfile.ZipFile(entry["file"], "a") as archive:
        archive.writestr("copilot/injected.py", "# injected")
    entry["sha256"] = release.digest(open(entry["file"], "rb").read())
    entry["key"] = f"artifacts/phase2/lambda-{entry['sha256']}.zip"
    with pytest.raises(ValueError, match="first_party_source_mismatch"):
        release.verify_zip(entry, root=root)
    assert not cfn.sets


def test_immutable_upload_reuses_exact_existing_object_without_new_version(lab):
    root, manifest, session, receipt, cfn = lab
    entry = manifest["api"]
    first = release.upload_immutable(session.client("s3"), entry)
    assert release.upload_immutable(session.client("s3"), entry) == first


def test_lost_execute_ack_resumes_exact_changeset_without_second_execution(lab):
    root, manifest, session, receipt, cfn = lab
    release.prepare(session, manifest, receipt, root=root)
    cfn.lose_ack = True
    with pytest.raises(OSError, match="lost_execute_ack"):
        release.execute(session, receipt, root=root)
    assert release.execute(session, receipt, root=root)["status"] == "complete"
    assert cfn.executed == list(release.STACKS)


def test_default_endpoint_must_serve_exact_new_code_before_tenants(lab, monkeypatch):
    root, manifest, session, receipt, cfn = lab
    release.prepare(session, manifest, receipt, root=root)

    def blocked(*args, **kwargs):
        raise TimeoutError("DEFAULT_not_ready")

    monkeypatch.setattr(release, "wait_agent", blocked)
    with pytest.raises(TimeoutError, match="DEFAULT_not_ready"):
        release.execute(session, receipt, root=root)
    assert cfn.executed == [release.STACKS[0]]


def test_wait_agent_rejects_old_live_version_and_old_code():
    cfn = CFN()
    with pytest.raises(TimeoutError):
        release.wait_agent(Core(cfn), "artifacts/new.zip", "version", attempts=1, sleep=lambda _: None)
