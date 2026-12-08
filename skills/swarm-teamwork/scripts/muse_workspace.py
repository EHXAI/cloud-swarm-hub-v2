#!/usr/bin/env python3
"""Full-feature coding workspace manager for Muse AI (`pull` -> local TDD -> 1-shot `push`).

Minimizes external approval prompts in Muse Web Panel:
1. `pull`: 1 read call fetches assigned coding tasks + full codebase snapshot into `--workdir`.
2. Muse writes real multi-file features & tests locally inside `--workdir` (0 upload requests!).
3. `push`: computes exact diff against baseline, runs optional local test command, and sends
   all created/updated/deleted files + test logs + board message in 1 single `submit-bundle` call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from swarm_client import SwarmClient  # noqa: E402

SESSION_FILE = ".muse_session.json"
IGNORE_PARTS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    SESSION_FILE,
}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _scan_workdir(workdir: Path) -> dict[str, tuple[str, str]]:
    """Return {rel_path: (sha256, utf8_text)} for all text files inside workdir."""
    found: dict[str, tuple[str, str]] = {}
    if not workdir.exists():
        return found
    for path in sorted(workdir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(workdir).as_posix()
        parts = set(rel.split("/"))
        if parts & IGNORE_PARTS:
            continue
        raw = path.read_bytes()
        if b"\x00" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        found[rel] = (_sha256_text(text), text)
    return found


def pull_workspace(client: SwarmClient, agent_id: str, workdir: Path) -> dict[str, Any]:
    """Claim assigned Muse coding tasks and unpack full repo snapshot into `workdir`."""
    gate = ["next", "--agent", agent_id, "--mode", "batch", "--include-workspace"]
    res = client.invoke(
        gate_args=gate,
        http_method="GET",
        http_path=f"/api/next?agent_id={agent_id}&mode=batch&include_workspace=true",
    )

    if not res.get("actionable"):
        return {"actionable": False, "reason": res.get("reason", "idle"), "tasks": []}

    workdir.mkdir(parents=True, exist_ok=True)
    baseline_hashes: dict[str, str] = {}
    workspace = res.get("workspace")
    if workspace and isinstance(workspace.get("files"), dict):
        for rel_path, content in workspace["files"].items():
            clean_rel = rel_path.lstrip("/")
            if ".." in clean_rel.split("/"):
                continue
            target = workdir / clean_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            baseline_hashes[clean_rel] = _sha256_text(content)

    tasks = res.get("tasks") or []
    session = {
        "agent_id": agent_id,
        "role": res.get("role"),
        "routing_policy": res.get("routing_policy"),
        "goal": res.get("goal"),
        "task_ids": [t["id"] for t in tasks],
        "tasks": tasks,
        "messages": res.get("messages") or [],
        "baseline_hashes": baseline_hashes,
        "commit_sha": (workspace or {}).get("commit_sha"),
    }
    (workdir / SESSION_FILE).write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "actionable": True,
        "reason": res.get("reason"),
        "workdir": str(workdir),
        "unpacked_files": len(baseline_hashes),
        "task_ids": session["task_ids"],
        "tasks": tasks,
        "messages": session["messages"],
    }


def compute_bundle_diff(workdir: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Compare current workdir contents against baseline snapshot hashes."""
    session_path = workdir / SESSION_FILE
    if not session_path.exists():
        raise FileNotFoundError(f"No {SESSION_FILE} found in {workdir}. Run `pull` first.")
    session = json.loads(session_path.read_text(encoding="utf-8"))
    baseline: dict[str, str] = session.get("baseline_hashes", {})
    current = _scan_workdir(workdir)

    changes: list[dict[str, str]] = []
    for rel, (digest, content) in current.items():
        if rel not in baseline:
            changes.append({"path": rel, "action": "create", "content": content})
        elif baseline[rel] != digest:
            changes.append({"path": rel, "action": "update", "content": content})

    for rel in sorted(baseline.keys()):
        if rel not in current:
            changes.append({"path": rel, "action": "delete", "content": ""})

    return session, changes


def push_workspace(
    client: SwarmClient,
    agent_id: str,
    workdir: Path,
    summary: str,
    test_cmd: str | None = None,
    board_message: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Optionally run local tests inside `workdir`, then submit all file diffs in 1 bundle call."""
    session, changes = compute_bundle_diff(workdir)
    task_ids = session.get("task_ids") or []
    if not task_ids:
        raise ValueError("No assigned task_ids found in session.")

    test_output: str | None = None
    if test_cmd:
        proc = subprocess.run(
            test_cmd,
            shell=True,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=180,
        )
        test_output = (proc.stdout + "\n" + proc.stderr).strip()[-15000:]
        if proc.returncode != 0 and not force:
            raise RuntimeError(
                f"Local tests failed (rc={proc.returncode}); aborting push so you can fix first:\n{test_output}"
            )

    payload = {
        "agent_id": agent_id,
        "task_ids": task_ids,
        "summary": summary,
        "test_command": test_cmd,
        "test_output": test_output,
        "files": changes,
        "board_message": board_message,
    }
    return client.invoke(
        gate_args=["submit-bundle"],
        http_method="POST",
        http_path="/api/submit_bundle",
        body=payload,
        timeout=120.0,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Muse full-coding workspace pull/push tool")
    parser.add_argument("--ssh", default=None)
    parser.add_argument("--password", default=None)
    parser.add_argument("--key", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--hub-url", default=None)
    parser.add_argument("--token", default=None)

    sub = parser.add_subparsers(dest="action", required=True)

    p_pull = sub.add_parser("pull")
    p_pull.add_argument("--agent", default=os.environ.get("SWARM_AGENT_ID", ""), required=False)
    p_pull.add_argument("--workdir", default="./muse_work")

    p_push = sub.add_parser("push")
    p_push.add_argument("--agent", default=os.environ.get("SWARM_AGENT_ID", ""), required=False)
    p_push.add_argument("--workdir", default="./muse_work")
    p_push.add_argument("--summary", required=True)
    p_push.add_argument("--test-cmd", default=None)
    p_push.add_argument("--board-message", default=None)
    p_push.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    if not args.agent:
        parser.error("Provide --agent or set SWARM_AGENT_ID.")

    client = SwarmClient(
        ssh_target=args.ssh,
        ssh_key=args.key,
        ssh_password=args.password,
        ssh_port=args.port,
        hub_url=args.hub_url,
        token=args.token,
    )

    if args.action == "pull":
        result = pull_workspace(client, args.agent, Path(args.workdir))
    else:
        result = push_workspace(
            client=client,
            agent_id=args.agent,
            workdir=Path(args.workdir),
            summary=args.summary,
            test_cmd=args.test_cmd,
            board_message=args.board_message,
            force=args.force,
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
