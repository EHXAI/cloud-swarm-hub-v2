"""Safe Git worktree bundle processor, syntax validator, and Muse workspace snapshot exporter."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hub.db import normalize_rel_path, path_matches_pattern
from hub.models import BundleFile, WorkspaceSnapshot

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    ".next",
}
MAX_SINGLE_FILE_BYTES = 120_000
MAX_SNAPSHOT_CACHE_ENTRIES = 16


@dataclass
class BundleApplyResult:
    branch_name: str | None
    pushed: bool
    syntax_ok: bool
    syntax_errors: list[str]


def validate_safe_rel_path(path: str) -> str:
    """Reject path traversal, absolute paths, .git internals, and null bytes."""
    if "\x00" in path:
        raise ValueError(f"Invalid null byte in path: {path!r}")
    raw = path.strip().replace("\\", "/")
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError(f"Absolute paths are forbidden: {path!r}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError(f"Empty path is forbidden: {path!r}")
    if any(p == ".." for p in parts):
        raise ValueError(f"Path traversal ('..') is forbidden: {path!r}")
    if parts[0] == ".git":
        raise ValueError(f"Modifying '.git' is forbidden: {path!r}")
    return "/".join(parts)


def validate_owned_paths_compliance(files: list[BundleFile], owned_paths: list[str]) -> None:
    """Enforce that every submitted file stays inside assigned owned_paths (when defined)."""
    if not owned_paths:
        return
    for item in files:
        safe_path = validate_safe_rel_path(item.path)
        if not any(path_matches_pattern(safe_path, allowed) for allowed in owned_paths):
            raise ValueError(
                f"File '{safe_path}' is outside assigned owned_paths {owned_paths}."
            )


def run_syntax_checks(files: list[BundleFile], root_dir: Path | None = None) -> list[str]:
    """Run fast, low-memory syntax validation on submitted source files."""
    errors: list[str] = []
    node_bin = shutil.which("node")
    bash_bin = shutil.which("bash")

    for item in files:
        if item.action == "delete":
            continue
        safe_path = validate_safe_rel_path(item.path)
        suffix = Path(safe_path).suffix.lower()

        if suffix == ".py":
            try:
                ast.parse(item.content, filename=safe_path)
            except SyntaxError as exc:
                errors.append(f"{safe_path}:{exc.lineno}: {exc.msg}")
        elif suffix == ".json":
            try:
                json.loads(item.content)
            except json.JSONDecodeError as exc:
                errors.append(f"{safe_path}:{exc.lineno}: {exc.msg}")
        elif suffix in {".js", ".mjs", ".cjs"} and node_bin and root_dir is not None:
            target = root_dir / safe_path
            if target.exists():
                proc = subprocess.run(
                    [node_bin, "--check", str(target)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if proc.returncode != 0:
                    msg = (proc.stderr or proc.stdout).strip().splitlines()[:2]
                    errors.append(f"{safe_path}: {' | '.join(msg)}")
        elif suffix == ".sh" and bash_bin and root_dir is not None:
            target = root_dir / safe_path
            if target.exists():
                proc = subprocess.run(
                    [bash_bin, "-n", str(target)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if proc.returncode != 0:
                    msg = (proc.stderr or proc.stdout).strip().splitlines()[:2]
                    errors.append(f"{safe_path}: {' | '.join(msg)}")
    return errors


class GitSyncManager:
    """Manages isolated git worktrees for Muse bundle commits and codebase snapshot exports."""

    def __init__(
        self,
        repo_dir: Path | None,
        worktree_dir: Path,
        base_branch: str = "main",
        auto_push: bool = False,
        git_ssh_command: str | None = None,
    ) -> None:
        self.repo_dir = Path(repo_dir) if repo_dir else None
        self.worktree_dir = Path(worktree_dir)
        self.base_branch = base_branch
        self.auto_push = auto_push
        self.git_ssh_command = git_ssh_command
        # LRU snapshot cache keyed by (commit_sha, sorted include_paths,
        # max_total_bytes). The lock is held while building a snapshot so
        # parallel pulls on the same commit share one build instead of
        # spawning duplicate `git show` subprocesses per file.
        self._snapshot_cache: OrderedDict[
            tuple[str, tuple[str, ...], int], WorkspaceSnapshot
        ] = OrderedDict()
        self._snapshot_cache_lock = threading.Lock()

    def is_configured(self) -> bool:
        if not self.repo_dir or not self.repo_dir.exists():
            return False
        return (self.repo_dir / ".git").exists() or (self.repo_dir / "HEAD").exists()

    def _git_env(self) -> dict[str, str]:
        env = os.environ.copy()
        if self.git_ssh_command:
            env["GIT_SSH_COMMAND"] = self.git_ssh_command
        env.setdefault("GIT_AUTHOR_NAME", "Cloud Swarm Bot")
        env.setdefault("GIT_AUTHOR_EMAIL", "swarm-bot@localhost")
        env.setdefault("GIT_COMMITTER_NAME", "Cloud Swarm Bot")
        env.setdefault("GIT_COMMITTER_EMAIL", "swarm-bot@localhost")
        return env

    def _run_git(self, args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        target_cwd = cwd or self.repo_dir
        assert target_cwd is not None
        return subprocess.run(
            ["git", *args],
            cwd=str(target_cwd),
            env=self._git_env(),
            capture_output=True,
            text=True,
            check=check,
            timeout=60,
        )

    def _resolve_base_ref(self) -> str:
        # Try local branch first, then HEAD
        for ref in (self.base_branch, f"origin/{self.base_branch}", "HEAD"):
            proc = self._run_git(["rev-parse", "--verify", ref], check=False)
            if proc.returncode == 0:
                return ref
        raise RuntimeError(f"Could not resolve base branch '{self.base_branch}' in {self.repo_dir}")

    def apply_bundle(
        self,
        bundle_id: str,
        agent_id: str,
        task_ids: list[str],
        summary: str,
        files: list[BundleFile],
        owned_paths: list[str],
    ) -> BundleApplyResult:
        """Validate files, check syntax, and commit to an isolated git branch if repo is configured."""
        for f in files:
            validate_safe_rel_path(f.path)
        validate_owned_paths_compliance(files, owned_paths)

        if not self.is_configured():
            syntax_errors = run_syntax_checks(files, root_dir=None)
            return BundleApplyResult(
                branch_name=f"swarm/{agent_id}/{bundle_id}",
                pushed=False,
                syntax_ok=len(syntax_errors) == 0,
                syntax_errors=syntax_errors,
            )

        assert self.repo_dir is not None
        self.worktree_dir.mkdir(parents=True, exist_ok=True)
        branch_name = f"swarm/{agent_id}/{bundle_id}"
        wt_path = self.worktree_dir / bundle_id

        if self.auto_push:
            self._run_git(["fetch", "origin", self.base_branch], check=False)

        base_ref = self._resolve_base_ref()
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)
        self._run_git(["worktree", "prune"], check=False)
        self._run_git(["worktree", "add", "-B", branch_name, str(wt_path), base_ref])

        pushed = False
        try:
            for item in files:
                rel = validate_safe_rel_path(item.path)
                dest = wt_path / rel
                if item.action == "delete":
                    if dest.exists():
                        dest.unlink()
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(item.content, encoding="utf-8")

            syntax_errors = run_syntax_checks(files, root_dir=wt_path)
            if syntax_errors:
                return BundleApplyResult(
                    branch_name=branch_name,
                    pushed=False,
                    syntax_ok=False,
                    syntax_errors=syntax_errors,
                )

            self._run_git(["add", "-A"], cwd=wt_path)
            status = self._run_git(["status", "--porcelain"], cwd=wt_path).stdout.strip()
            if status:
                commit_msg = f"swarm({agent_id}): {summary}\n\nBundle: {bundle_id}\nTasks: {', '.join(task_ids)}"
                self._run_git(["commit", "-m", commit_msg], cwd=wt_path)

            if self.auto_push:
                push_proc = self._run_git(["push", "-u", "origin", branch_name], cwd=wt_path, check=False)
                pushed = push_proc.returncode == 0

            return BundleApplyResult(
                branch_name=branch_name,
                pushed=pushed,
                syntax_ok=True,
                syntax_errors=[],
            )
        finally:
            self._run_git(["worktree", "remove", "--force", str(wt_path)], check=False)
            if wt_path.exists():
                shutil.rmtree(wt_path, ignore_errors=True)

    @staticmethod
    def _copy_snapshot(snapshot: WorkspaceSnapshot) -> WorkspaceSnapshot:
        """Return an independent copy so callers cannot mutate the cache."""
        return WorkspaceSnapshot(
            base_branch=snapshot.base_branch,
            commit_sha=snapshot.commit_sha,
            files=dict(snapshot.files),
            truncated=snapshot.truncated,
        )

    def export_workspace_snapshot(
        self,
        max_total_bytes: int = 1_200_000,
        include_paths: list[str] | None = None,
    ) -> WorkspaceSnapshot | None:
        """Export tracked text files from base branch so Muse can code & test locally in 1 pull.

        Snapshots are cached (bounded LRU) per
        ``(commit_sha, tuple(sorted(include_paths or [])), max_total_bytes)``
        so parallel pulls on the same commit reuse one snapshot instead of
        spawning ``git show`` once per file per pull. When ``include_paths``
        is given, only files matching any pattern (via
        ``path_matches_pattern``) are exported.
        """
        if not self.is_configured():
            return None

        base_ref = self._resolve_base_ref()
        sha = self._run_git(["rev-parse", base_ref]).stdout.strip()
        patterns = tuple(sorted(include_paths or []))
        cache_key = (sha, patterns, max_total_bytes)

        # Hold the lock across the build: concurrent pulls for the same
        # commit then wait for the first build and hit the cache, rather
        # than each spawning their own per-file `git show` subprocesses.
        with self._snapshot_cache_lock:
            cached = self._snapshot_cache.get(cache_key)
            if cached is not None:
                self._snapshot_cache.move_to_end(cache_key)
                return self._copy_snapshot(cached)

            ls_proc = self._run_git(["ls-tree", "-r", "--name-only", base_ref])
            paths = [p.strip() for p in ls_proc.stdout.splitlines() if p.strip()]

            files: dict[str, str] = {}
            total_bytes = 0
            truncated = False

            for rel in paths:
                norm = normalize_rel_path(rel)
                parts = set(norm.split("/"))
                if parts & SKIP_DIRS:
                    continue
                if patterns and not any(
                    path_matches_pattern(norm, pattern) for pattern in patterns
                ):
                    continue
                show_proc = subprocess.run(
                    ["git", "show", f"{base_ref}:{rel}"],
                    cwd=str(self.repo_dir),
                    env=self._git_env(),
                    capture_output=True,
                    timeout=15,
                )
                if show_proc.returncode != 0:
                    continue
                raw = show_proc.stdout
                if len(raw) > MAX_SINGLE_FILE_BYTES or b"\x00" in raw:
                    continue
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if total_bytes + len(raw) > max_total_bytes:
                    truncated = True
                    break
                files[norm] = text
                total_bytes += len(raw)

            snapshot = WorkspaceSnapshot(
                base_branch=self.base_branch,
                commit_sha=sha,
                files=files,
                truncated=truncated,
            )
            self._snapshot_cache[cache_key] = self._copy_snapshot(snapshot)
            self._snapshot_cache.move_to_end(cache_key)
            while len(self._snapshot_cache) > MAX_SNAPSHOT_CACHE_ENTRIES:
                self._snapshot_cache.popitem(last=False)
            return snapshot

    def check_merge_conflicts(self, branch_name: str) -> dict[str, Any]:
        """Pre-check whether ``branch_name`` merges cleanly into the base branch.

        Uses ``git merge-tree --write-tree --name-only <base> <branch>``,
        which performs the merge in-core without touching the working tree
        or index. Falls back to a clean result (with an explanatory
        ``detail``) when the repo is not configured or the installed git
        lacks ``--write-tree`` support, so callers never deadlock on an old
        git; a genuinely missing branch is reported as not clean.
        """
        if not self.is_configured():
            return {
                "clean": True,
                "conflicts": [],
                "detail": "repo not configured; merge pre-check skipped",
            }

        branch = (branch_name or "").strip()
        if not branch or branch.startswith("-"):
            return {
                "clean": False,
                "conflicts": [],
                "detail": f"invalid branch name: {branch_name!r}",
            }

        try:
            base_ref = self._resolve_base_ref()
        except RuntimeError as exc:
            return {"clean": True, "conflicts": [], "detail": f"merge pre-check skipped: {exc}"}

        exists = self._run_git(
            ["rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}"], check=False
        )
        if exists.returncode != 0:
            return {
                "clean": False,
                "conflicts": [],
                "detail": f"branch not found: {branch}",
            }

        proc = self._run_git(
            ["merge-tree", "--write-tree", "--name-only", base_ref, branch],
            check=False,
        )
        if proc.returncode == 0:
            return {
                "clean": True,
                "conflicts": [],
                "detail": f"{branch} merges cleanly into {base_ref}",
            }
        if proc.returncode == 1:
            # --name-only output: tree OID, then conflicted paths, then a
            # blank line followed by informational messages.
            lines = proc.stdout.splitlines()
            conflicts: list[str] = []
            for line in lines[1:]:
                if not line.strip():
                    break
                conflicts.append(line.strip())
            detail = (
                f"{branch} conflicts with {base_ref} in "
                f"{len(conflicts)} file(s): {', '.join(conflicts)}"
                if conflicts
                else f"{branch} conflicts with {base_ref}"
            )
            return {"clean": False, "conflicts": conflicts, "detail": detail}

        detail_text = (proc.stderr or proc.stdout).strip()
        lowered = detail_text.lower()
        if "write-tree" in lowered or "unknown option" in lowered or "usage:" in lowered:
            return {
                "clean": True,
                "conflicts": [],
                "detail": "git merge-tree --write-tree unsupported; merge pre-check skipped",
            }
        return {
            "clean": False,
            "conflicts": [],
            "detail": detail_text or f"merge-tree failed (rc={proc.returncode})",
        }

    def repo_info(self) -> dict[str, Any]:
        """Return repo health info for dashboards and coordinator diagnostics."""
        info: dict[str, Any] = {
            "configured": self.is_configured(),
            "base_branch": self.base_branch,
            "commit_sha": None,
            "branch_count": 0,
            "remote_url": None,
        }
        if not info["configured"]:
            return info

        try:
            base_ref = self._resolve_base_ref()
            sha = self._run_git(["rev-parse", base_ref], check=False).stdout.strip()
            info["commit_sha"] = sha or None
        except RuntimeError:
            info["commit_sha"] = None

        branches = self._run_git(
            ["branch", "--list", "--format=%(refname:short)"], check=False
        )
        if branches.returncode == 0:
            info["branch_count"] = len(
                [line for line in branches.stdout.splitlines() if line.strip()]
            )

        remote = self._run_git(["remote", "get-url", "origin"], check=False)
        if remote.returncode == 0 and remote.stdout.strip():
            info["remote_url"] = remote.stdout.strip()
        return info

    def cleanup_merged_branches(self, prefix: str = "swarm/") -> list[str]:
        """Delete local branches under ``prefix`` already merged into the base.

        Safety: only branches starting with ``prefix`` are considered, the
        base branch and the currently checked-out branch are never deleted,
        and deletion uses ``git branch -d`` (which itself refuses unmerged
        branches). Returns the names actually deleted.
        """
        if not self.is_configured() or not prefix or prefix.startswith("-"):
            return []

        try:
            base_ref = self._resolve_base_ref()
        except RuntimeError:
            return []

        merged = self._run_git(
            ["branch", "--merged", base_ref, "--format=%(refname:short)"],
            check=False,
        )
        if merged.returncode != 0:
            return []

        current = self._run_git(["branch", "--show-current"], check=False).stdout.strip()
        deleted: list[str] = []
        for line in merged.stdout.splitlines():
            branch = line.strip().lstrip("* ").strip()
            if not branch or not branch.startswith(prefix):
                continue
            if branch in {self.base_branch, base_ref, current}:
                continue
            proc = self._run_git(["branch", "-d", branch], check=False)
            if proc.returncode == 0:
                deleted.append(branch)
        return deleted
