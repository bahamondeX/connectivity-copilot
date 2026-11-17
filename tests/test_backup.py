"""Offline publication-boundary regressions using disposable Git repositories."""

import subprocess
import zipfile

import pytest

from scripts import backup


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(backup, "ROOT", root)
    backup.git("init", "-b", "main")
    backup.git("config", "user.name", "Test")
    backup.git("config", "user.email", "test@example.invalid")
    (root / "source.txt").write_text("reviewed source")
    backup.git("add", ".")
    backup.git("commit", "-m", "initial")
    return root


def commit_file(repo, path):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("synthetic test fixture, not a secret")
    backup.git("add", path)
    backup.git("commit", "-m", "fixture")


def test_bundle_excludes_private_branches_and_tags(repo, tmp_path):
    selected = backup.git("rev-parse", "HEAD")
    backup.git("checkout", "-b", "private")
    commit_file(repo, "docs/evidence/private.json")
    private = backup.git("rev-parse", "HEAD")
    backup.git("tag", "private-tag")
    backup.git("checkout", "main")
    bundle, archive = backup.create_source_artifacts(selected, tmp_path / "output")
    assert backup.git("bundle", "list-heads", str(bundle)) == f"{selected} HEAD"
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", str(bundle), str(clone)], check=True, capture_output=True)
    missing = subprocess.run(["git", "-C", str(clone), "cat-file", "-e", private], capture_output=True)
    assert missing.returncode != 0
    with zipfile.ZipFile(archive) as snapshot:
        assert snapshot.namelist() == ["source.txt"]


@pytest.mark.parametrize("deleted", [False, True])
def test_evidence_in_reachable_history_blocks_before_artifact_creation(repo, tmp_path, deleted):
    commit_file(repo, "docs/evidence/private.json")
    if deleted:
        backup.git("rm", "docs/evidence/private.json")
        backup.git("commit", "-m", "remove fixture")
    output = tmp_path / "output"
    with pytest.raises(RuntimeError, match="private evidence"):
        backup.create_source_artifacts(backup.git("rev-parse", "HEAD"), output)
    assert not output.exists()


def test_readme_is_only_allowed_evidence_file(repo):
    commit_file(repo, "docs/evidence/README.md")
    backup.guard_source_history(backup.git("rev-parse", "HEAD"))
    commit_file(repo, "docs/evidence/nested/README.md")
    with pytest.raises(RuntimeError, match="private evidence"):
        backup.guard_source_history(backup.git("rev-parse", "HEAD"))


def test_head_change_refuses_publication(repo, tmp_path):
    reviewed = backup.git("rev-parse", "HEAD")
    commit_file(repo, "new-source.txt")
    with pytest.raises(RuntimeError, match="HEAD changed"):
        backup.create_source_artifacts(reviewed, tmp_path / "output")


def test_guard_runs_before_aws_access(repo, monkeypatch):
    commit_file(repo, "docs/evidence/private.json")

    def no_aws(*args, **kwargs):
        pytest.fail("AWS must not be accessed for rejected history")

    monkeypatch.setattr(backup.boto3, "client", no_aws)
    with pytest.raises(RuntimeError, match="private evidence"):
        backup.main()
