"""Unit tests for Locked SSH-RPC gate security, swarm_wait silent reconnect, muse_workspace pull/push, MCP, and skill installer."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.gate import execute_gate, parse_argv
from hub.main import create_app

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "swarm-teamwork" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from muse_workspace import pull_workspace, push_workspace  # noqa: E402
from swarm_wait import wait_until_actionable  # noqa: E402

TOKEN = "gate-test-token"
HEADERS = {"X-Swarm-Token": TOKEN}


def test_locked_ssh_gate_blocks_shell_injection() -> None:
    def dummy_req(method: str, path: str, body=None, timeout=30.0):
        return {"ok": True}

    for forbidden in [
        "",
        "ls -la /",
        "cat /etc/passwd",
        "bash -c id",
        "rm -rf /opt/swarm",
        "python3 -c 'import os'",
    ]:
        tokens = parse_argv(raw_command=forbidden)
        with pytest.raises(PermissionError):
            execute_gate(tokens, requester=dummy_req)

    assert execute_gate(parse_argv("swarmctl ping"), requester=dummy_req) == {"ok": True}


def test_swarm_wait_silently_recovers_from_ssh_drops() -> None:
    events = iter(
        [
            ConnectionError("ssh exit 255: Broken pipe"),
            ConnectionError("ssh exit 255: Connection reset"),
            {"actionable": False, "reason": "idle"},
            {"actionable": True, "reason": "assigned_tasks:1", "tasks": [{"id": "task-1"}]},
        ]
    )
    slept: list[float] = []

    def fake_poll() -> dict[str, Any]:
        nxt = next(events)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    result = wait_until_actionable(
        agent_id="ag-1",
        poll_fn=fake_poll,
        sleep_fn=lambda sec: slept.append(sec),
    )
    assert result["actionable"] is True
    assert result["tasks"][0]["id"] == "task-1"
    assert slept == [2.0, 4.0]


def test_muse_workspace_full_pull_code_test_push_cycle(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@local"], cwd=repo, check=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "wave0"], cwd=repo, check=True, capture_output=True)

    cfg = HubConfig(
        api_token=TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "swarm.db",
        routing_policy="save_ag",
        lease_seconds=1200,
        repo_dir=repo,
        worktree_dir=tmp_path / "wt",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
    )
    tc = TestClient(create_app(cfg))
    tc.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "role": "coordinator"})
    tc.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "role": "coder"})
    goal = tc.post("/api/goals", headers=HEADERS, json={"title": "Math", "description": "Add multiply + tests"}).json()
    tc.post(
        "/api/tasks",
        headers=HEADERS,
        json={
            "goal_id": goal["id"],
            "created_by": "ag-1",
            "tasks": [
                {
                    "title": "Implement multiply & tests",
                    "description": "Add multiply in calc.py and test_calc.py",
                    "difficulty": "medium",
                    "kind": "feature",
                    "owned_paths": ["calc.py", "test_calc.py"],
                }
            ],
        },
    )

    class AdapterClient:
        def invoke(self, gate_args, http_method, http_path, body=None, timeout=60.0):
            resp = tc.request(http_method, http_path, headers=HEADERS, json=body)
            assert resp.status_code == 200, resp.text
            return resp.json()

    workdir = tmp_path / "muse_sandbox"
    pulled = pull_workspace(AdapterClient(), "muse-1", workdir)  # type: ignore[arg-type]
    assert pulled["actionable"] is True
    assert pulled["unpacked_files"] == 1
    assert (workdir / "calc.py").exists()

    # Muse writes real feature code + unit test locally inside sandbox (0 upload prompts!)
    (workdir / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\ndef multiply(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    (workdir / "test_calc.py").write_text(
        "from calc import add, multiply\nassert add(2, 3) == 5\nassert multiply(4, 5) == 20\n",
        encoding="utf-8",
    )

    # 1-shot push runs local test and commits isolated git branch
    pushed = push_workspace(
        AdapterClient(),  # type: ignore[arg-type]
        agent_id="muse-1",
        workdir=workdir,
        summary="Added multiply() and unit tests",
        test_cmd=f"{sys.executable} test_calc.py",
        board_message="@verifier Ready for merge!",
    )
    assert pushed["syntax_ok"] is True
    assert pushed["file_count"] == 2
    assert pushed["branch_name"].startswith("swarm/muse-1/bundle-")


def test_mcp_endpoint_dashboard_and_skill_installer(tmp_path: Path) -> None:
    cfg = HubConfig(
        api_token=TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "swarm.db",
        routing_policy="save_ag",
        lease_seconds=1200,
        repo_dir=None,
        worktree_dir=tmp_path / "wt",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
    )
    tc = TestClient(create_app(cfg))

    # Dashboard static serving
    assert tc.get("/").status_code == 200
    assert "Cloud Swarm Hub" in tc.get("/").text
    assert tc.get("/static/styles.css").status_code == 200
    assert tc.get("/static/app.js").status_code == 200

    # MCP initialize -> tools/list -> tools/call
    init_res = tc.post("/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).json()
    assert init_res["result"]["serverInfo"]["name"] == "cloud-swarm-hub"

    tools_res = tc.post("/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
    tool_names = {t["name"] for t in tools_res["result"]["tools"]}
    assert {"register_node", "get_next_work", "submit_bundle", "swap_role", "report_quota_exhausted"} <= tool_names

    reg_res = tc.post(
        "/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "register_node", "arguments": {"id": "claude-1", "provider": "claude", "role": "auto"}},
        },
    ).json()
    assert reg_res["result"]["structuredContent"]["id"] == "claude-1"

    # Multi-platform skill installer
    installer = Path(__file__).resolve().parent.parent / "scripts" / "install_skills.py"
    target_proj = tmp_path / "my_proj"
    target_proj.mkdir()
    subprocess.run([sys.executable, str(installer), "--target", str(target_proj)], check=True)
    for rel in [
        ".agents/skills/swarm-teamwork/SKILL.md",
        ".gemini/skills/swarm-teamwork/SKILL.md",
        ".muse/skills/swarm-teamwork/SKILL.md",
        ".claude/skills/swarm-teamwork/SKILL.md",
        "muse_web_custom_skill.md",
    ]:
        assert (target_proj / rel).is_file(), f"Missing {rel}"


def test_secret_dashboard_path_stealth_mode(tmp_path: Path) -> None:
    slug = "s-9xK2mP7qL4vN8wR1"
    cfg = HubConfig(
        api_token=TOKEN,
        host="0.0.0.0",
        port=80,
        db_path=tmp_path / "swarm.db",
        routing_policy="save_ag",
        lease_seconds=1200,
        repo_dir=None,
        worktree_dir=tmp_path / "wt",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
        dashboard_path=slug,
    )
    tc = TestClient(create_app(cfg))

    # Scanners hitting root, docs, static, or unauthenticated health get 404
    assert tc.get("/").status_code == 404
    assert tc.get("/docs").status_code == 404
    assert tc.get("/openapi.json").status_code == 404
    assert tc.get("/static/app.js").status_code == 404
    assert tc.get("/health").status_code == 404

    # Authenticated health (used by swarm-gate ping) returns 200
    assert tc.get("/health", headers=HEADERS).status_code == 200

    # Secret URL serves the bilingual dashboard with scoped static asset paths
    dash = tc.get(f"/{slug}")
    assert dash.status_code == 200
    assert f'href="/{slug}/static/styles.css"' in dash.text
    assert f'src="/{slug}/static/app.js"' in dash.text
    assert tc.get(f"/{slug}/static/styles.css").status_code == 200
    assert tc.get(f"/{slug}/static/app.js").status_code == 200


def test_ssh_password_askpass_command_builder(tmp_path: Path) -> None:
    from swarm_client import _write_askpass, build_ssh_command_and_env

    askpass = _write_askpass(tmp_path)
    assert askpass.exists()
    cmd, env = build_ssh_command_and_env(
        target="swarm@203.0.113.10",
        remote_cmd="ping",
        password="RandPassword123456",
        askpass_script=askpass,
    )
    assert "BatchMode=no" in cmd
    assert "PreferredAuthentications=password" in cmd
    assert "-i" not in cmd
    assert env["SSH_ASKPASS"] == str(askpass)
    assert env["SSH_ASKPASS_REQUIRE"] == "force"
    assert env["_SWARM_ASKPASS_SECRET"] == "RandPassword123456"


