"""Unit tests for Hub Core: Auto-Roster, Coding Policies, File Scope Locks, Leases, Failover, and @mentions."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.db import utc_now
from hub.main import create_app

TOKEN = "test-secret-token"
HEADERS = {"X-Swarm-Token": TOKEN}


def make_client(tmp_path: Path, policy: str = "save_ag", lease_seconds: int = 1200) -> TestClient:
    cfg = HubConfig(
        api_token=TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "swarm.db",
        routing_policy=policy,
        lease_seconds=lease_seconds,
        repo_dir=None,
        worktree_dir=tmp_path / "worktrees",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
    )
    return TestClient(create_app(cfg))


def test_auth_required_on_api(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert client.get("/health").status_code == 200
    assert client.get("/api/state").status_code == 401
    assert client.get("/api/state", headers={"X-Swarm-Token": "wrong"}).status_code == 401
    assert client.get("/api/state", headers=HEADERS).status_code == 200


def test_auto_roster_assigns_swarm_roles(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    r1 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    r2 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-2", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    r3 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-3", "provider": "antigravity", "tier": "high", "role": "auto"}).json()
    m1 = client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "tier": "fast", "role": "auto"}).json()

    assert r1["role"] == "coordinator"
    assert r1["transport"] == "git_branch"
    assert r2["role"] == "coder"
    assert r3["role"] == "verifier"
    assert m1["role"] == "coder"
    assert m1["transport"] == "bundle"
    assert m1["max_slots"] == 4


def test_save_ag_routes_full_coding_to_muse_and_enforces_file_locks(tmp_path: Path) -> None:
    client = make_client(tmp_path, policy="save_ag")
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "role": "coordinator"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-2", "provider": "antigravity", "role": "coder"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "role": "coder", "max_slots": 2})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-2", "provider": "muse", "role": "coder", "max_slots": 2})

    goal = client.post("/api/goals", headers=HEADERS, json={"title": "SaaS API", "description": "Build full API"}).json()
    client.post(
        "/api/tasks",
        headers=HEADERS,
        json={
            "goal_id": goal["id"],
            "created_by": "ag-1",
            "tasks": [
                {
                    "title": "Core DI architecture",
                    "description": "Wire app container",
                    "difficulty": "high",
                    "kind": "architecture",
                    "wave": 1,
                    "owned_paths": ["src/core/*"],
                },
                {
                    "title": "JWT auth feature",
                    "description": "Full JWT login + refresh",
                    "difficulty": "high",
                    "kind": "feature",
                    "wave": 1,
                    "owned_paths": ["src/auth/*"],
                },
                {
                    "title": "Auth middleware overlap test",
                    "description": "Overlaps src/auth/* so must not run simultaneously",
                    "difficulty": "medium",
                    "kind": "feature",
                    "wave": 1,
                    "owned_paths": ["src/auth/middleware.py"],
                },
                {
                    "title": "Billing invoices feature",
                    "description": "Full billing service + tests",
                    "difficulty": "medium",
                    "kind": "feature",
                    "wave": 1,
                    "owned_paths": ["src/billing/*"],
                },
            ],
        },
    )

    # Muse-1 claims non-overlapping full coding features (NOT architecture, and NOT overlapping src/auth/middleware.py!)
    m1_work = client.get("/api/next?agent_id=muse-1&mode=batch", headers=HEADERS).json()
    assert m1_work["actionable"] is True
    m1_titles = {t["title"] for t in m1_work["tasks"]}
    assert "Core DI architecture" not in m1_titles
    assert "JWT auth feature" in m1_titles
    assert "Billing invoices feature" in m1_titles
    assert "Auth middleware overlap test" not in m1_titles

    # Muse-2 should NOT get the overlapping auth task while muse-1 holds src/auth/*
    m2_work = client.get("/api/next?agent_id=muse-2&mode=batch", headers=HEADERS).json()
    assert m2_work["tasks"] == []

    # Antigravity coder claims the high-difficulty architecture task
    ag2_work = client.get("/api/next?agent_id=ag-2&mode=single", headers=HEADERS).json()
    assert len(ag2_work["tasks"]) == 1
    assert ag2_work["tasks"][0]["title"] == "Core DI architecture"


def test_lease_expiry_reclaims_abandoned_task(tmp_path: Path) -> None:
    client = make_client(tmp_path, lease_seconds=60)
    db = client.app.state.db  # type: ignore[attr-defined]

    client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "role": "coordinator"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "role": "coder"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-2", "provider": "muse", "role": "coder"})

    goal = client.post("/api/goals", headers=HEADERS, json={"title": "Lease test", "description": "Test lease"}).json()
    client.post(
        "/api/tasks",
        headers=HEADERS,
        json={
            "goal_id": goal["id"],
            "created_by": "ag-1",
            "tasks": [{"title": "Build parser", "description": "Parser", "difficulty": "medium", "owned_paths": ["src/p.py"]}],
        },
    )

    first = client.get("/api/next?agent_id=muse-1", headers=HEADERS).json()
    assert len(first["tasks"]) == 1
    tid = first["tasks"][0]["id"]

    # Force lease expiration in SQLite
    expired = (utc_now() - timedelta(minutes=5)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE tasks SET lease_expires_at=? WHERE id=?", (expired, tid))

    # Now muse-2 automatically reclaims the abandoned task
    second = client.get("/api/next?agent_id=muse-2", headers=HEADERS).json()
    assert len(second["tasks"]) == 1
    assert second["tasks"][0]["id"] == tid
    assert second["tasks"][0]["assigned_to"] == "muse-2"


def test_coordinator_failover_and_live_role_swap_and_mentions(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-1", "provider": "antigravity", "tier": "high", "role": "coordinator"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "ag-2", "provider": "antigravity", "tier": "high", "role": "coder"})
    client.post("/api/nodes/register", headers=HEADERS, json={"id": "muse-1", "provider": "muse", "tier": "fast", "role": "coder"})

    # @mention wakes up targeted agent
    client.post("/api/messages", headers=HEADERS, json={"sender_id": "ag-1", "kind": "question", "content": "@ag-2 check webhook schema"})
    ag2_wake = client.get("/api/next?agent_id=ag-2", headers=HEADERS).json()
    assert ag2_wake["actionable"] is True
    assert any("check webhook schema" in m["content"] for m in ag2_wake["messages"])

    # Coordinator exhausts quota -> ag-2 auto-promoted over fast muse-1
    failover = client.post("/api/nodes/ag-1/quota_exhausted", headers=HEADERS, json={"reason": "daily_limit"}).json()
    assert failover["promoted_coordinator"] == "ag-2"

    ag2_promo = client.get("/api/next?agent_id=ag-2", headers=HEADERS).json()
    assert ag2_promo["actionable"] is True
    assert ag2_promo["role"] == "coordinator"
    assert "role_changed:coordinator" in ag2_promo["reason"]

    # Live Role Swap between ag-2 and muse-1
    swapped = client.post("/api/roles/swap", headers=HEADERS, json={"node_a": "ag-2", "node_b": "muse-1"}).json()
    roles = {n["id"]: n["role"] for n in swapped["nodes"]}
    assert roles["muse-1"] == "coordinator"
    assert roles["ag-2"] == "coder"
