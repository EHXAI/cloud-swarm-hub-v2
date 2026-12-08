"""End-to-End Multi-Agent Swarm Simulation: 3 Antigravity Panels + 2 Muse Full-Feature Coders."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.main import create_app

TOKEN = "e2e-swarm-token"
HEADERS = {"X-Swarm-Token": TOKEN}


def test_full_multi_panel_swarm_lifecycle(tmp_path: Path) -> None:
    repo = tmp_path / "target_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Swarm"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "swarm@local"], cwd=repo, check=True)
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "wave 0 contracts"], cwd=repo, check=True, capture_output=True)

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
    client = TestClient(create_app(cfg))

    # 1. Connect 3 Antigravity Web tabs + 2 Muse Web Panel coders using Auto-Roster
    ag1 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    ag2 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-2", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    ag3 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-3", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    m1 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "tier": "fast", "role": "auto", "max_slots": 2}).json()
    m2 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-2", "provider": "muse", "tier": "fast", "role": "auto", "max_slots": 2}).json()

    assert (ag1["role"], ag2["role"], ag3["role"]) == ("coordinator", "coder", "verifier")
    assert (m1["role"], m2["role"]) == ("coder", "coder")

    # 2. User launches a Goal via Dashboard (with WebSocket subscriber connected)
    with client.websocket_connect(f"/ws?token={TOKEN}") as ws:
        initial = ws.receive_json()
        assert initial["type"] == "snapshot"

        goal = client.post(
            "/api/goals",
            headers=HEADERS,
            json={"title": "E-Commerce Backend", "description": "Core router + Auth + Orders + Catalog + Tests"},
        ).json()
        ws_evt = ws.receive_json()
        assert ws_evt["type"] == "goal_created"

        # 3. Coordinator (ag-1) wakes up and creates Wave 1 (1 architecture task + 4 full coding features)
        coord_wake = client.get("/api/next?agent_id=ag-1", headers=HEADERS).json()
        assert coord_wake["actionable"] is True
        assert "new_goal_needs_plan" in coord_wake["reason"]

        created = client.post(
            "/api/tasks",
            headers=HEADERS,
            json={
                "goal_id": goal["id"],
                "created_by": "ag-1",
                "tasks": [
                    {
                        "title": "Event Bus Core Architecture",
                        "description": "Core async bus",
                        "difficulty": "high",
                        "kind": "architecture",
                        "wave": 1,
                        "owned_paths": ["app/bus.py"],
                    },
                    {
                        "title": "Auth Service + JWT",
                        "description": "Full auth feature",
                        "difficulty": "high",
                        "kind": "feature",
                        "wave": 1,
                        "owned_paths": ["app/auth.py"],
                    },
                    {
                        "title": "Orders Service",
                        "description": "Order state machine",
                        "difficulty": "medium",
                        "kind": "feature",
                        "wave": 1,
                        "owned_paths": ["app/orders.py"],
                    },
                    {
                        "title": "Catalog Search",
                        "description": "Product filtering",
                        "difficulty": "medium",
                        "kind": "feature",
                        "wave": 1,
                        "owned_paths": ["app/catalog.py"],
                    },
                    {
                        "title": "Pricing Discount Rules",
                        "description": "Coupons & taxes",
                        "difficulty": "low",
                        "kind": "feature",
                        "wave": 1,
                        "owned_paths": ["app/pricing.py"],
                    },
                ],
            },
        ).json()["tasks"]
        assert len(created) == 5

        # 4. Parallel execution: ag-2 takes architecture, muse-1 & muse-2 shard the 4 full coding features (2 each) + receive repo snapshot!
        ag2_work = client.get("/api/next?agent_id=ag-2&mode=single", headers=HEADERS).json()
        assert len(ag2_work["tasks"]) == 1
        assert ag2_work["tasks"][0]["kind"] == "architecture"

        m1_work = client.get("/api/next?agent_id=muse-1&mode=batch&include_workspace=true", headers=HEADERS).json()
        m2_work = client.get("/api/next?agent_id=muse-2&mode=batch&include_workspace=true", headers=HEADERS).json()
        assert len(m1_work["tasks"]) == 2
        assert len(m2_work["tasks"]) == 2
        assert m1_work["workspace"] is not None
        assert "app/__init__.py" in m1_work["workspace"]["files"]

        m1_ids = [t["id"] for t in m1_work["tasks"]]
        m2_ids = [t["id"] for t in m2_work["tasks"]]
        assert set(m1_ids).isdisjoint(set(m2_ids))

        # 5. Team @mention Q&A between ag-2 and ag-1
        client.post(
            "/api/messages",
            headers=HEADERS,
            json={"sender_id": "ag-2", "kind": "question", "content": "@coordinator Should bus events include trace_id?"},
        )
        ag1_q = client.get("/api/next?agent_id=ag-1", headers=HEADERS).json()
        assert ag1_q["actionable"] is True
        assert any("trace_id" in m["content"] for m in ag1_q["messages"])

        # 6. Muse-1 and Muse-2 submit their full coding bundles in 1 shot each
        b1 = client.post(
            "/api/submit_bundle",
            headers=HEADERS,
            json={
                "agent_id": "muse-1",
                "task_ids": m1_ids,
                "summary": "Implemented auth & orders modules with full tests",
                "files": [
                    {"path": p, "action": "create", "content": f"def ready() -> bool:\n    return True  # {p}\n"}
                    for t in m1_work["tasks"]
                    for p in t["owned_paths"]
                ],
                "board_message": "@verifier Muse-1 batch ready.",
            },
        ).json()
        assert b1["syntax_ok"] is True

        b2 = client.post(
            "/api/submit_bundle",
            headers=HEADERS,
            json={
                "agent_id": "muse-2",
                "task_ids": m2_ids,
                "summary": "Implemented catalog & pricing modules",
                "files": [
                    {"path": p, "action": "create", "content": f"def ok() -> int:\n    return 200  # {p}\n"}
                    for t in m2_work["tasks"]
                    for p in t["owned_paths"]
                ],
            },
        ).json()
        assert b2["syntax_ok"] is True

        # ag-2 pushes its isolated branch and submits for review
        ag2_tid = ag2_work["tasks"][0]["id"]
        client.patch(
            f"/api/tasks/{ag2_tid}",
            headers=HEADERS,
            json={"status": "review", "branch_name": ag2_work["tasks"][0]["branch_name"], "result_summary": "Bus done"},
        )

        # 7. Verifier (ag-3) wakes up with all 5 tasks in review queue and approves them
        ver_work = client.get("/api/next?agent_id=ag-3", headers=HEADERS).json()
        assert ver_work["actionable"] is True
        assert len(ver_work["review_tasks"]) == 5
        for rt in ver_work["review_tasks"]:
            client.patch(f"/api/tasks/{rt['id']}", headers=HEADERS, json={"status": "done", "result_summary": "Merged to main"})

        # 8. Coordinator (ag-1) hits quota_exhausted -> auto-failover promotes ag-2!
        fo = client.post("/api/nodes/ag-1/quota_exhausted", headers=HEADERS, json={"reason": "rate_limit"}).json()
        assert fo["promoted_coordinator"] == "ag-2"

        # New Coordinator (ag-2) wakes up, sees all tasks done, and completes the Goal
        new_coord_wake = client.get("/api/next?agent_id=ag-2", headers=HEADERS).json()
        assert new_coord_wake["role"] == "coordinator"
        assert "all_tasks_done_review_goal" in new_coord_wake["reason"]

        done_goal = client.patch(f"/api/goals/{goal['id']}?status=completed", headers=HEADERS).json()
        assert done_goal["status"] == "completed"

        # 9. Dashboard live Role Swap between ag-2 and ag-3
        swap_res = client.post("/api/roles/swap", headers=HEADERS, json={"node_a": "ag-2", "node_b": "ag-3"}).json()
        final_roles = {n["id"]: n["role"] for n in swap_res["nodes"]}
        assert final_roles["ag-3"] == "coordinator"
        assert final_roles["ag-2"] == "verifier"
