"""Unit tests for GitSyncManager: path safety, owned_paths compliance, syntax checks, worktree commits, and snapshot export."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hub.git_sync import GitSyncManager, validate_owned_paths_compliance, validate_safe_rel_path
from hub.models import BundleFile


def init_sample_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@local"], cwd=repo_dir, check=True)
    (repo_dir / "src").mkdir()
    (repo_dir / "src" / "app.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
    (repo_dir / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial wave 0"], cwd=repo_dir, check=True, capture_output=True)


def test_path_traversal_and_git_dir_rejected() -> None:
    for bad in ["../secret.txt", "/etc/passwd", "a/../../b", ".git/config", "foo\x00bar"]:
        with pytest.raises(ValueError):
            validate_safe_rel_path(bad)
    assert validate_safe_rel_path("./src/auth/jwt.py") == "src/auth/jwt.py"


def test_owned_paths_compliance_enforced() -> None:
    ok_files = [BundleFile(path="src/auth/tokens.py", action="create", content="x = 1\n")]
    validate_owned_paths_compliance(ok_files, ["src/auth/*"])

    bad_files = [BundleFile(path="src/payments/charge.py", action="update", content="x = 1\n")]
    with pytest.raises(ValueError, match="outside assigned owned_paths"):
        validate_owned_paths_compliance(bad_files, ["src/auth/*"])


def test_worktree_bundle_commit_syntax_check_and_snapshot(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_sample_repo(repo)
    mgr = GitSyncManager(repo_dir=repo, worktree_dir=tmp_path / "wt", base_branch="main", auto_push=False)

    snap = mgr.export_workspace_snapshot()
    assert snap is not None
    assert "src/app.py" in snap.files
    assert "README.md" in snap.files

    # Invalid Python syntax is rejected without corrupting main
    bad_res = mgr.apply_bundle(
        bundle_id="bundle-bad",
        agent_id="muse-1",
        task_ids=["task-1"],
        summary="Broken syntax",
        files=[BundleFile(path="src/auth.py", action="create", content="def broken(:\n    pass\n")],
        owned_paths=["src/auth.py"],
    )
    assert bad_res.syntax_ok is False
    assert bad_res.syntax_errors

    # Valid Python module is cleanly committed to isolated branch while main stays untouched
    ok_res = mgr.apply_bundle(
        bundle_id="bundle-ok",
        agent_id="muse-1",
        task_ids=["task-1"],
        summary="Add auth module",
        files=[
            BundleFile(path="src/auth.py", action="create", content="def verify(tok: str) -> bool:\n    return bool(tok)\n"),
            BundleFile(path="src/config.json", action="create", content='{"jwt_ttl": 3600}\n'),
        ],
        owned_paths=["src/auth.py", "src/config.json"],
    )
    assert ok_res.syntax_ok is True
    assert ok_res.branch_name == "swarm/muse-1/bundle-ok"
    assert not (repo / "src" / "auth.py").exists()  # main working tree untouched

    branches = subprocess.run(["git", "branch", "--list", "swarm/*"], cwd=repo, capture_output=True, text=True, check=True).stdout
    assert "swarm/muse-1/bundle-ok" in branches
