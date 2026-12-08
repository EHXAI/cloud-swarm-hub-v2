"""Comprehensive Cloud Swarm Hub v2 test suite: 50-agent scale, delivery ack/rollback, liveness, multi-verifier, gate, MCP, GitSync & DB auto-migration."""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.db import SwarmDB, utc_now
from hub.gate import execute_gate, parse_argv
from hub.git_sync import GitSyncManager
from hub.main import LiveBroker, create_app
from hub.models import NodeRegisterRequest, TaskCreateItem
from hub.router import claim_next_work

TOKEN = "v2-scale-test-token"
HEADERS = {"X-Swarm-Token": TOKEN}


def make_cfg(tmp_path: Path, **overrides: Any) -> HubConfig:
    params: dict[str, Any] = {
        "api_token": TOKEN,
        "host": "127.0.0.1",
        "port": 8000,
        "db_path": tmp_path / "swarm_v2.db",
        "routing_policy": "save_ag",
        "lease_seconds": 1200,
        "repo_dir": None,
        "worktree_dir": tmp_path / "wt",
        "base_branch": "main",
        "auto_push": False,
        "git_ssh_command": None,
        "offline_after_seconds": 180,
        "bundle_offline_after_seconds": 1800,
        "ack_timeout_seconds": 120,
        "verifier_ratio": 4,
        "max_snapshot_bytes": 1_200_000,
    }
    params.update(overrides)
    return HubConfig(**params)


def init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Swarm Test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "swarm@test.local"], cwd=repo_dir, check=True)
    (repo_dir / "src").mkdir(exist_ok=True)
    (repo_dir / "src" / "core.py").write_text("VERSION = 1\n", encoding="utf-8")
    (repo_dir / "docs.md").write_text("# Docs\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True)


@pytest.fixture(scope="module")
def shared_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("base_repo") / "repo"
    init_git_repo(repo)
    return repo


@pytest.fixture(scope="module")
def ro_client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    return TestClient(create_app(make_cfg(tmp_path_factory.mktemp("ro_hub"))))


def test_50_agent_auto_id_scaling_and_ratio_verifiers(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path, verifier_ratio=4))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    providers = ["antigravity", "muse", "claude", "gemini", "gpt"]
    registered: list[dict[str, Any]] = []
    for idx in range(50):
        prov = providers[idx % len(providers)]
        tier = "fast" if prov == "muse" else "high"
        if idx < 5 or idx >= 45:
            resp = tc.post(
                "/api/nodes/register",
                headers=HEADERS,
                json={"id": "auto", "provider": prov, "tier": tier, "role": "auto"},
            )
            assert resp.status_code == 200
            registered.append(resp.json())
        else:
            node = db.register_node(NodeRegisterRequest(id="auto", provider=prov, tier=tier, role="auto"))
            registered.append(node.model_dump(mode="json"))

    ids = [n["id"] for n in registered]
    assert len(set(ids)) == 50
    assert registered[0]["id"] == "ag-1"
    assert registered[0]["role"] == "coordinator"

    # 10 agents per provider
    assert sum(1 for i in ids if i.startswith("ag-")) == 10
    assert sum(1 for i in ids if i.startswith("muse-")) == 10
    assert sum(1 for i in ids if i.startswith("claude-")) == 10
    assert sum(1 for i in ids if i.startswith("gemini-")) == 10
    assert sum(1 for i in ids if i.startswith("gpt-")) == 10
    assert "ag-10" in ids and "muse-10" in ids and "claude-10" in ids

    metrics = tc.get("/api/metrics", headers=HEADERS).json()
    assert metrics["total_nodes"] == 50
    assert metrics["online_nodes"] == 50
    assert metrics["sleeping_nodes"] == 50
    assert metrics["by_role"]["coordinator"] == 1
    coders = metrics["by_role"]["coder"]
    verifiers = metrics["by_role"]["verifier"]
    assert coders + verifiers == 49
    # At 50th registration there were 39 coders -> 9 verifiers, so 50th became 40th coder;
    # the next non-Muse registration immediately scales verifiers to 10.
    assert verifiers >= max(1, (coders - 1) // 4)
    n51 = tc.post(
        "/api/nodes/register",
        headers=HEADERS,
        json={"id": "auto", "provider": "antigravity", "tier": "high", "role": "auto"},
    ).json()
    assert n51["id"] == "ag-11"
    assert n51["role"] == "verifier"


def test_two_phase_delivery_ack_and_lost_wakeup_rollback(tmp_path: Path) -> None:
    cfg = make_cfg(tmp_path, ack_timeout_seconds=60)
    app = create_app(cfg)
    db: SwarmDB = app.state.db
    tc = TestClient(app)

    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="ag-2", provider="antigravity", role="coder"))
    goal = db.create_goal("Ack Goal", "Delivery ack test")
    db.create_tasks_bulk(goal.id, "ag-1", [TaskCreateItem(title="Build core", description="Core module", owned_paths=["core.py"])])
    db.post_message("ag-1", "@ag-2 verify schema", kind="question")
    db.swap_roles("ag-2", new_role="coder")

    first = tc.get("/api/next?agent_id=ag-2", headers=HEADERS).json()
    assert first["actionable"] is True
    assert first["delivery_id"] is not None
    assert "role_changed:coder" in first["reason"]
    assert len(first["tasks"]) == 1
    assert first["tasks"][0]["attempt_count"] == 1
    assert any("verify schema" in m["content"] for m in first["messages"])

    # Simulate dropped SSH wakeup before ack by expiring delivery in SQLite
    expired = (utc_now() - timedelta(minutes=5)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE deliveries SET expires_at=? WHERE id=?", (expired, first["delivery_id"]))

    assert first["delivery_id"] in db.reclaim_unacked_deliveries()

    # Reconnect cleanly redelivers message, role_changed, and task
    redelivered = tc.get("/api/next?agent_id=ag-2", headers=HEADERS).json()
    assert redelivered["actionable"] is True
    assert redelivered["delivery_id"] != first["delivery_id"]
    assert "role_changed:coder" in redelivered["reason"]
    assert len(redelivered["tasks"]) == 1
    assert redelivered["tasks"][0]["attempt_count"] == 1
    assert any("verify schema" in m["content"] for m in redelivered["messages"])

    # Explicit ack works; old/duplicate acks return False
    assert tc.post(
        "/api/deliveries/ack",
        headers=HEADERS,
        json={"agent_id": "ag-2", "delivery_id": first["delivery_id"]},
    ).json() == {"acked": False}
    assert tc.post(
        "/api/deliveries/ack",
        headers=HEADERS,
        json={"agent_id": "ag-2", "delivery_id": redelivered["delivery_id"]},
    ).json() == {"acked": True}
    assert tc.post(
        "/api/deliveries/ack",
        headers=HEADERS,
        json={"agent_id": "ag-2", "delivery_id": redelivered["delivery_id"]},
    ).json() == {"acked": False}

    with db.transaction() as conn:
        conn.execute("UPDATE deliveries SET expires_at=? WHERE id=?", (expired, redelivered["delivery_id"]))
    assert db.reclaim_unacked_deliveries() == []


def test_stale_node_liveness_timeout_differentiation_and_coord_failover(tmp_path: Path) -> None:
    cfg = make_cfg(tmp_path, offline_after_seconds=120, bundle_offline_after_seconds=1800)
    app = create_app(cfg)
    db: SwarmDB = app.state.db

    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", tier="high", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="ag-2", provider="antigravity", tier="high", role="coder"))
    db.register_node(NodeRegisterRequest(id="muse-1", provider="muse", tier="fast", role="coder"))

    goal = db.create_goal("Liveness", "Stale node test")
    tasks = db.create_tasks_bulk(
        goal.id,
        "ag-1",
        [TaskCreateItem(title="Arch task", description="Arch work", kind="architecture", difficulty="high", owned_paths=["arch.py"])],
    )

    claimed = claim_next_work(db, "ag-2")
    assert len(claimed.tasks) == 1

    # Backdate ag-1 & ag-2 past 120s, muse-1 to 400s (< 1800s)
    stale_ag = (utc_now() - timedelta(seconds=200)).isoformat()
    stale_muse = (utc_now() - timedelta(seconds=400)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE nodes SET last_seen=? WHERE id IN ('ag-1', 'ag-2')", (stale_ag,))
        conn.execute("UPDATE nodes SET last_seen=? WHERE id='muse-1'", (stale_muse,))

    marked = db.reclaim_stale_nodes()
    assert set(marked) == {"ag-1", "ag-2"}
    assert db.get_node("ag-1").status == "offline"
    assert db.get_node("ag-2").status == "offline"
    assert db.get_task(tasks[0].id).status == "pending"
    assert db.get_node("muse-1").status == "sleeping"
    assert db.get_node("muse-1").role == "coordinator"


def test_multi_verifier_review_locking_and_lease_reclamation(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path))
    db: SwarmDB = app.state.db
    tc = TestClient(app)

    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="v-1", provider="antigravity", role="verifier", max_slots=1))
    db.register_node(NodeRegisterRequest(id="v-2", provider="claude", role="verifier", max_slots=1))

    goal = db.create_goal("Reviews", "Multi-verifier locking")
    tasks = db.create_tasks_bulk(
        goal.id,
        "ag-1",
        [
            TaskCreateItem(title="Low prio", description="Low task", priority=10, owned_paths=["low.py"]),
            TaskCreateItem(title="High prio", description="High task", priority=90, owned_paths=["high.py"]),
            TaskCreateItem(title="Mid prio", description="Mid task", priority=50, owned_paths=["mid.py"]),
        ],
    )
    for t in tasks:
        db.update_task(t.id, status="review", branch_name=f"swarm/c/{t.id}")

    r1 = tc.get("/api/next?agent_id=v-1", headers=HEADERS).json()
    r2 = tc.get("/api/next?agent_id=v-2", headers=HEADERS).json()
    assert len(r1["review_tasks"]) == 1
    assert len(r2["review_tasks"]) == 1
    assert r1["review_tasks"][0]["title"] == "High prio"
    assert r2["review_tasks"][0]["title"] == "Mid prio"
    assert r1["review_tasks"][0]["reviewer_id"] == "v-1"
    assert r2["review_tasks"][0]["reviewer_id"] == "v-2"

    # Finish v-2's review so v-2 becomes free, then expire v-1's review lease
    tc.patch(f"/api/tasks/{r2['review_tasks'][0]['id']}", headers=HEADERS, json={"status": "done", "reviewer_id": "v-2"})
    expired = (utc_now() - timedelta(minutes=5)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE tasks SET review_lease_expires_at=? WHERE id=?", (expired, r1["review_tasks"][0]["id"]))

    assert db.reclaim_expired_leases() == []  # review locks released without changing task status back to pending
    assert db.get_task(r1["review_tasks"][0]["id"]).reviewer_id is None

    r2_reclaim = tc.get("/api/next?agent_id=v-2", headers=HEADERS).json()
    assert len(r2_reclaim["review_tasks"]) == 1
    assert r2_reclaim["review_tasks"][0]["id"] == r1["review_tasks"][0]["id"]
    assert r2_reclaim["review_tasks"][0]["reviewer_id"] == "v-2"


def test_zero_verifier_coordinator_review_fallback(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="muse-1", provider="muse", role="coder"))
    goal = db.create_goal("Fallback", "Zero verifier fallback")
    t = db.create_tasks_bulk(goal.id, "ag-1", [TaskCreateItem(title="Auth", description="Auth module", owned_paths=["auth.py"])])[0]

    tc.patch(f"/api/tasks/{t.id}", headers=HEADERS, json={"status": "review", "branch_name": "swarm/muse-1/auth"})
    coord_wake = tc.get("/api/next?agent_id=ag-1", headers=HEADERS).json()
    assert coord_wake["actionable"] is True
    assert "review_fallback:1" in coord_wake["reason"]
    assert [rt["id"] for rt in coord_wake["review_tasks"]] == [t.id]
    assert any("@coordinator" in m["content"] for m in coord_wake["messages"])


def test_active_task_workspace_pull_after_wait_claim(tmp_path: Path, shared_repo: Path) -> None:
    app = create_app(make_cfg(tmp_path, repo_dir=shared_repo))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="muse-1", provider="muse", role="coder", max_slots=1))
    goal = db.create_goal("Pull", "Active workspace pull")
    t = db.create_tasks_bulk(goal.id, "ag-1", [TaskCreateItem(title="Feature", description="Build feature", owned_paths=["src/feat.py"])])[0]

    # 1. swarm_wait claims task without workspace
    w1 = tc.get("/api/next?agent_id=muse-1&mode=single&include_workspace=false", headers=HEADERS).json()
    assert w1["actionable"] is True
    assert [x["id"] for x in w1["tasks"]] == [t.id]
    assert w1["workspace"] is None

    # 2. Polling again without include_workspace does not spin-wake
    w_idle = tc.get("/api/next?agent_id=muse-1&mode=single&include_workspace=false", headers=HEADERS).json()
    assert w_idle["actionable"] is False
    assert w_idle["tasks"] == []

    # 3. muse_workspace pull (include_workspace=true) gets active task + full snapshot
    pull = tc.get("/api/next?agent_id=muse-1&mode=batch&include_workspace=true", headers=HEADERS).json()
    assert pull["actionable"] is True
    assert "active_tasks:1" in pull["reason"]
    assert [x["id"] for x in pull["tasks"]] == [t.id]
    assert pull["workspace"] is not None
    assert "src/core.py" in pull["workspace"]["files"]


def test_bulk_tasks_key_deps_cycles_and_overlap_validation(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="muse-1", provider="muse", role="coder", max_slots=4))
    goal_id = db.create_goal("DAG", "Deps & overlap validation").id
    goal = {"id": goal_id}

    # Unknown dep -> 400
    assert (
        tc.post(
            "/api/tasks",
            headers=HEADERS,
            json={
                "goal_id": goal["id"],
                "created_by": "ag-1",
                "tasks": [{"key": "a", "title": "Bad", "description": "Unknown dep", "depends_on": ["missing"]}],
            },
        ).status_code
        == 400
    )

    # Cycle -> 400
    assert (
        tc.post(
            "/api/tasks",
            headers=HEADERS,
            json={
                "goal_id": goal["id"],
                "created_by": "ag-1",
                "tasks": [
                    {"key": "a", "title": "Task A", "description": "Desc A", "depends_on": ["b"], "owned_paths": ["a.py"]},
                    {"key": "b", "title": "Task B", "description": "Desc B", "depends_on": ["a"], "owned_paths": ["b.py"]},
                ],
            },
        ).status_code
        == 400
    )

    # Same-wave owned_paths overlap with allow_same_wave_overlap=False -> 400
    assert (
        tc.post(
            "/api/tasks",
            headers=HEADERS,
            json={
                "goal_id": goal["id"],
                "created_by": "ag-1",
                "allow_same_wave_overlap": False,
                "tasks": [
                    {"title": "Overlap 1", "description": "Desc 1", "wave": 1, "owned_paths": ["src/*"]},
                    {"title": "Overlap 2", "description": "Desc 2", "wave": 1, "owned_paths": ["src/app.py"]},
                ],
            },
        ).status_code
        == 400
    )

    # Valid symbolic key depends_on resolves to task ID
    created = tc.post(
        "/api/tasks",
        headers=HEADERS,
        json={
            "goal_id": goal["id"],
            "created_by": "ag-1",
            "allow_same_wave_overlap": False,
            "tasks": [
                {"key": "step1", "title": "Step 1", "description": "First step", "wave": 1, "owned_paths": ["s1.py"]},
                {"key": "step2", "title": "Step 2", "description": "Second step", "wave": 1, "depends_on": ["step1"], "owned_paths": ["s2.py"]},
            ],
        },
    ).json()["tasks"]
    assert created[1]["depends_on"] == [created[0]["id"]]

    # Only step1 is unlocked initially
    w1 = tc.get("/api/next?agent_id=muse-1&mode=batch", headers=HEADERS).json()
    assert [t["id"] for t in w1["tasks"]] == [created[0]["id"]]

    # Completing step1 unlocks step2
    tc.patch(f"/api/tasks/{created[0]['id']}", headers=HEADERS, json={"status": "done"})
    w2 = tc.get("/api/next?agent_id=muse-1&mode=batch", headers=HEADERS).json()
    assert [t["id"] for t in w2["tasks"]] == [created[1]["id"]]


def test_priority_capabilities_max_retries_drain_and_delete(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="c-py", provider="muse", role="coder", max_slots=1, capabilities=["python"]))
    db.register_node(NodeRegisterRequest(id="c-rs", provider="muse", role="coder", max_slots=1, capabilities=["python", "rust"]))

    goal = db.create_goal("Routing", "Capabilities & retries")
    db.create_tasks_bulk(
        goal.id,
        "ag-1",
        [
            TaskCreateItem(title="Low", description="Low task", priority=20, owned_paths=["low.py"], max_retries=1),
            TaskCreateItem(title="Rust", description="Rust task", priority=90, owned_paths=["lib.rs"], required_capabilities=["rust"]),
            TaskCreateItem(title="HighPy", description="Py task", priority=80, owned_paths=["py.py"]),
        ],
    )

    # c-py cannot claim Rust -> gets HighPy (prio 80 > 20)
    w_py = tc.get("/api/next?agent_id=c-py&mode=single", headers=HEADERS).json()
    assert [t["title"] for t in w_py["tasks"]] == ["HighPy"]

    # c-rs gets Rust (prio 90)
    w_rs = tc.get("/api/next?agent_id=c-rs&mode=single", headers=HEADERS).json()
    assert [t["title"] for t in w_rs["tasks"]] == ["Rust"]

    # Finish HighPy, fail Low on max_retries=1
    tc.patch(f"/api/tasks/{w_py['tasks'][0]['id']}", headers=HEADERS, json={"status": "done"})
    w_low = tc.get("/api/next?agent_id=c-py&mode=single", headers=HEADERS).json()
    assert [t["title"] for t in w_low["tasks"]] == ["Low"]
    tc.patch(f"/api/tasks/{w_low['tasks'][0]['id']}", headers=HEADERS, json={"status": "failed", "feedback": "broken"})
    assert tc.get("/api/next?agent_id=c-py&mode=single", headers=HEADERS).json()["tasks"] == []

    # Drain c-py -> cannot pick up new tasks
    extra = db.create_tasks_bulk(goal.id, "ag-1", [TaskCreateItem(title="Extra", description="Extra task", owned_paths=["ex.py"])])[0]
    drain = tc.post("/api/nodes/c-py/drain", headers=HEADERS)
    assert drain.status_code == 200 and drain.json()["status"] == "draining"
    assert tc.get("/api/next?agent_id=c-py&mode=single", headers=HEADERS).json()["tasks"] == []

    # Delete task & node
    assert tc.delete(f"/api/tasks/{extra.id}", headers=HEADERS).json() == {"deleted": True}
    assert tc.delete(f"/api/tasks/{extra.id}", headers=HEADERS).status_code == 404
    assert tc.delete("/api/nodes/c-rs", headers=HEADERS).json() == {"deleted": True}
    assert tc.delete("/api/nodes/c-rs", headers=HEADERS).status_code == 404


def test_repo_free_bundle_retrieval_and_shared_blackboard_context(tmp_path: Path) -> None:
    app = create_app(make_cfg(tmp_path, repo_dir=None))
    db: SwarmDB = app.state.db
    tc = TestClient(app)
    db.register_node(NodeRegisterRequest(id="ag-1", provider="antigravity", role="coordinator"))
    db.register_node(NodeRegisterRequest(id="muse-1", provider="muse", role="coder"))
    goal = db.create_goal("RepoFree", "Bundle + context")
    t = db.create_tasks_bulk(goal.id, "ag-1", [TaskCreateItem(title="Module", description="Create mod", owned_paths=["mod.py"])])[0]

    tc.put("/api/context/contracts", headers=HEADERS, json={"value": "class Foo: pass", "updated_by": "ag-1"})
    assert tc.get("/api/context/contracts", headers=HEADERS).json()["value"] == "class Foo: pass"
    assert len(tc.get("/api/context", headers=HEADERS).json()) == 1

    nxt = tc.get("/api/next?agent_id=muse-1", headers=HEADERS).json()
    assert nxt["context"] == {"contracts": "class Foo: pass"}

    submitted = tc.post(
        "/api/submit_bundle",
        headers=HEADERS,
        json={
            "agent_id": "muse-1",
            "task_ids": [t.id],
            "summary": "Created mod.py",
            "files": [{"path": "mod.py", "action": "create", "content": "def ping() -> str:\n    return 'pong'\n"}],
        },
    ).json()
    assert submitted["pushed"] is False
    detail = tc.get(f"/api/bundles/{submitted['id']}", headers=HEADERS).json()
    assert len(detail["files"]) == 1
    assert detail["files"][0]["path"] == "mod.py"
    assert "pong" in detail["files"][0]["content"]

    assert tc.delete("/api/context/contracts", headers=HEADERS).json() == {"deleted": True}
    assert tc.get("/api/context/contracts", headers=HEADERS).status_code == 404


def test_join_prompt_endpoint_all_providers(ro_client: TestClient) -> None:
    for provider in ["antigravity", "muse", "claude", "gemini", "gpt", "custom"]:
        resp = ro_client.post(
            "/api/join-prompt",
            headers=HEADERS,
            json={"provider": provider, "role": "auto"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider"] == provider
        assert data["agent_id"] == "auto"
        assert "--id auto" in data["cli_snippet"] or "auto" in data["cli_snippet"]
        assert len(data["prompt"]) > 40


def test_targeted_live_broker_no_thundering_herd() -> None:
    async def _run() -> None:
        broker = LiveBroker()
        v0 = broker.version

        # Launch 5 sleeping agents concurrently
        waiters = {
            "ag-2": asyncio.create_task(broker.wait_for_agent("ag-2", "coder", since_version=v0, timeout=1.0)),
            "muse-1": asyncio.create_task(broker.wait_for_agent("muse-1", "coder", since_version=v0, timeout=1.0)),
            "muse-2": asyncio.create_task(broker.wait_for_agent("muse-2", "coder", since_version=v0, timeout=1.0)),
            "ver-1": asyncio.create_task(broker.wait_for_agent("ver-1", "verifier", since_version=v0, timeout=1.0)),
            "ag-1": asyncio.create_task(broker.wait_for_agent("ag-1", "coordinator", since_version=v0, timeout=1.0)),
        }
        await asyncio.sleep(0.003)

        # Target ONLY ag-2 -> others stay asleep!
        broker.notify_targets({"ag-2"})
        await asyncio.sleep(0.004)
        assert waiters["ag-2"].done() and waiters["ag-2"].result() is True
        for other in ("muse-1", "muse-2", "ver-1", "ag-1"):
            assert not waiters[other].done()

        # Target ONLY verifier role -> ver-1 wakes, coders & coordinator stay asleep!
        broker.notify_targets({"verifier"})
        await asyncio.sleep(0.004)
        assert waiters["ver-1"].done() and waiters["ver-1"].result() is True
        for other in ("muse-1", "muse-2", "ag-1"):
            assert not waiters[other].done()

        # Empty target set wakes nobody
        broker.notify_targets(set())
        await asyncio.sleep(0.004)
        for other in ("muse-1", "muse-2", "ag-1"):
            assert not waiters[other].done()

        # Broadcast to all wakes remaining sleepers cleanly
        broker.notify_targets({"all"})
        results = await asyncio.gather(*waiters.values())
        assert all(results)

    asyncio.run(_run())


def test_gate_v2_commands_and_injection_blocking() -> None:
    calls: list[tuple[str, str, Any]] = []

    def fake_req(method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        calls.append((method, path, body))
        return {"ok": True}

    assert execute_gate(parse_argv("register --id auto --provider muse --capabilities py,sql --tags fast"), requester=fake_req) == {"ok": True}
    assert calls[-1] == (
        "POST",
        "/api/nodes/register",
        {
            "id": "auto",
            "name": None,
            "provider": "muse",
            "tier": "high",
            "role": "auto",
            "transport": None,
            "max_slots": 1,
            "capabilities": ["py", "sql"],
            "tags": ["fast"],
        },
    )

    assert execute_gate(parse_argv("ack --agent ag-2 --delivery deliv-1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("POST", "/api/deliveries/ack", {"agent_id": "ag-2", "delivery_id": "deliv-1"})

    assert execute_gate(parse_argv("drain --agent muse-1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("POST", "/api/nodes/muse-1/drain", {})

    assert execute_gate(parse_argv("deregister --agent muse-1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("DELETE", "/api/nodes/muse-1", None)

    assert execute_gate(parse_argv("bundle-get --id bundle-1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("GET", "/api/bundles/bundle-1", None)

    assert execute_gate(parse_argv("context-set --key k1 --value v1 --sender ag-1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("PUT", "/api/context/k1", {"value": "v1", "updated_by": "ag-1"})

    assert execute_gate(parse_argv("context-get --key k1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("GET", "/api/context/k1", None)

    assert execute_gate(parse_argv("context-list"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("GET", "/api/context", None)

    assert execute_gate(parse_argv("context-delete --key k1"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("DELETE", "/api/context/k1", None)

    assert execute_gate(parse_argv("task-cancel --id task-9"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("DELETE", "/api/tasks/task-9", None)

    assert execute_gate(parse_argv("metrics"), requester=fake_req) == {"ok": True}
    assert calls[-1] == ("GET", "/api/metrics", None)

    for bad in ["metrics && id", "ack; rm -rf /", "context-list | cat", "cat /etc/shadow", "python3 -c 'import os'"]:
        with pytest.raises(PermissionError):
            execute_gate(parse_argv(bad), requester=fake_req)


def test_mcp_v2_tools_end_to_end(tmp_path: Path) -> None:
    with TestClient(create_app(make_cfg(tmp_path))) as tc:
        tools_res = tc.post("/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
        names = {t["name"] for t in tools_res["result"]["tools"]}
        assert {
            "ack_delivery",
            "deregister_node",
            "drain_node",
            "get_bundle",
            "set_context",
            "get_context",
            "list_context",
            "cancel_task",
            "get_metrics",
        } <= names

        def mcp_call(cid: int, tool: str, args: dict[str, Any]) -> dict[str, Any]:
            res = tc.post(
                "/mcp",
                headers=HEADERS,
                json={"jsonrpc": "2.0", "id": cid, "method": "tools/call", "params": {"name": tool, "arguments": args}},
            ).json()
            assert "result" in res, res
            return res["result"]["structuredContent"]

        reg = mcp_call(2, "register_node", {"id": "auto", "provider": "claude", "role": "auto"})
        assert reg["id"] == "claude-1"

        ctx = mcp_call(3, "set_context", {"key": "schema", "value": "v2", "updated_by": "claude-1"})
        assert ctx["value"] == "v2"
        assert mcp_call(4, "get_context", {"key": "schema"})["value"] == "v2"
        assert len(mcp_call(5, "list_context", {})["entries"]) == 1

        # Create goal + task via REST, claim via MCP, ack via MCP, submit bundle, inspect via get_bundle
        goal = tc.post("/api/goals", headers=HEADERS, json={"title": "MCP", "description": "MCP v2 tools"}).json()
        task = mcp_call(
            6,
            "create_tasks",
            {"goal_id": goal["id"], "created_by": "claude-1", "tasks": [{"title": "MCP T1", "description": "Test MCP", "owned_paths": ["m.py"]}]},
        )["tasks"][0]
        mcp_call(7, "register_node", {"id": "auto", "provider": "muse", "role": "auto"})
        nxt = mcp_call(8, "get_next_work", {"agent_id": "muse-1"})
        assert nxt["delivery_id"] is not None
        assert mcp_call(9, "ack_delivery", {"agent_id": "muse-1", "delivery_id": nxt["delivery_id"]}) == {"acked": True}
        b = mcp_call(
            10,
            "submit_bundle",
            {
                "agent_id": "muse-1",
                "task_ids": [task["id"]],
                "summary": "Done",
                "files": [{"path": "m.py", "action": "create", "content": "x = 1\n"}],
            },
        )
        assert len(mcp_call(11, "get_bundle", {"bundle_id": b["id"]})["files"]) == 1
        assert mcp_call(12, "drain_node", {"agent_id": "muse-1"})["status"] == "draining"
        assert mcp_call(13, "get_metrics", {})["bundles_total"] == 1
        assert mcp_call(14, "cancel_task", {"task_id": task["id"]})["deleted"] is True
        assert mcp_call(15, "deregister_node", {"agent_id": "muse-1"})["deleted"] is True


def test_git_sync_v2_cache_scoped_conflicts_info_cleanup(
    tmp_path: Path, shared_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(shared_repo, repo)
    mgr = GitSyncManager(repo_dir=repo, worktree_dir=tmp_path / "wt", base_branch="main", auto_push=False)

    info = mgr.repo_info()
    assert info["configured"] is True
    assert info["base_branch"] == "main"
    assert info["commit_sha"] is not None
    assert info["branch_count"] >= 1

    # Scoped snapshot export
    scoped = mgr.export_workspace_snapshot(include_paths=["src/*"])
    assert scoped is not None
    assert list(scoped.files.keys()) == ["src/core.py"]

    # Full snapshot populates LRU cache; second call on same commit avoids git show subprocesses
    full1 = mgr.export_workspace_snapshot()
    assert full1 is not None and "docs.md" in full1.files

    orig_run = subprocess.run
    show_calls: list[list[str]] = []

    def spy_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, list) and len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "show":
            show_calls.append(cmd)
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy_run)
    full2 = mgr.export_workspace_snapshot()
    assert full2 is not None and full2.files == full1.files
    assert show_calls == []
    monkeypatch.undo()

    # Merge conflict pre-check: clean vs conflicting branch
    subprocess.run(["git", "checkout", "-b", "swarm/ag-2/clean", "main"], cwd=repo, check=True, capture_output=True)
    (repo / "clean.txt").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "clean branch"], cwd=repo, check=True, capture_output=True)

    subprocess.run(["git", "checkout", "-b", "swarm/ag-2/conflict", "main"], cwd=repo, check=True, capture_output=True)
    (repo / "src" / "core.py").write_text("VERSION = 99\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "conflict branch"], cwd=repo, check=True, capture_output=True)

    subprocess.run(["git", "checkout", "main"], cwd=repo, check=True, capture_output=True)
    (repo / "src" / "core.py").write_text("VERSION = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "main diverged"], cwd=repo, check=True, capture_output=True)

    # Create a merged branch to test cleanup_merged_branches
    subprocess.run(["git", "branch", "swarm/ag-2/merged", "main"], cwd=repo, check=True, capture_output=True)

    assert mgr.check_merge_conflicts("swarm/ag-2/clean")["clean"] is True
    conflict_res = mgr.check_merge_conflicts("swarm/ag-2/conflict")
    assert conflict_res["clean"] is False
    assert "src/core.py" in conflict_res["conflicts"]

    cleaned = mgr.cleanup_merged_branches(prefix="swarm/")
    assert "swarm/ag-2/merged" in cleaned
    assert "swarm/ag-2/conflict" not in cleaned


def test_v1_to_v2_sqlite_schema_auto_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE nodes (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL,
            tier TEXT NOT NULL, role TEXT NOT NULL, transport TEXT NOT NULL,
            status TEXT NOT NULL, max_slots INTEGER NOT NULL,
            capabilities_json TEXT NOT NULL, last_seen TEXT NOT NULL,
            created_at TEXT NOT NULL, role_changed_unread INTEGER NOT NULL DEFAULT 0,
            last_read_msg_seq INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE goals (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
            repo_url TEXT, status TEXT NOT NULL, current_wave INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, title TEXT NOT NULL,
            description TEXT NOT NULL, difficulty TEXT NOT NULL, kind TEXT NOT NULL,
            wave INTEGER NOT NULL, status TEXT NOT NULL, owned_paths_json TEXT NOT NULL,
            depends_on_json TEXT NOT NULL, preferred_provider TEXT,
            acceptance_criteria TEXT, assigned_to TEXT, branch_name TEXT,
            result_summary TEXT, feedback TEXT, lease_expires_at TEXT,
            created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE bundles (
            id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, task_ids_json TEXT NOT NULL,
            summary TEXT NOT NULL, branch_name TEXT, pushed INTEGER NOT NULL DEFAULT 0,
            syntax_ok INTEGER NOT NULL DEFAULT 1, syntax_errors_json TEXT NOT NULL,
            file_count INTEGER NOT NULL DEFAULT 0, files_json TEXT NOT NULL,
            test_command TEXT, test_output TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE messages (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
            sender_id TEXT NOT NULL, recipient_id TEXT, mentions_json TEXT NOT NULL,
            kind TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """
    )
    now = utc_now().isoformat()
    conn.execute(
        "INSERT INTO nodes VALUES ('ag-1','ag-1','antigravity','high','coordinator','git_branch','sleeping',1,'[]',?,?,0,0)",
        (now, now),
    )
    conn.execute("INSERT INTO goals VALUES ('goal-1','Legacy','Legacy goal',NULL,'active',1,?,?)", (now, now))
    conn.execute(
        "INSERT INTO tasks VALUES ('task-1','goal-1','Legacy task','Legacy desc','medium','feature',1,'pending','[\"x.py\"]','[]',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'ag-1',?,?)",
        (now, now),
    )
    conn.commit()
    conn.close()

    # Auto-migration is idempotent across repeated SwarmDB init calls
    db = SwarmDB(db_path)
    db = SwarmDB(db_path)

    nodes = db.list_nodes()
    assert len(nodes) == 1
    assert nodes[0].tags == []
    assert nodes[0].tasks_completed == 0

    tasks = db.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].priority == 50
    assert tasks[0].max_retries == 3

    # Verify v2 features work seamlessly on migrated DB
    db.set_context("migrated", "yes", "ag-1")
    ag2 = db.register_node(NodeRegisterRequest(id="auto", provider="antigravity", role="auto"))
    assert ag2.id == "ag-2"
    w = claim_next_work(db, "ag-2")
    assert w.delivery_id is not None
    assert db.ack_delivery("ag-2", w.delivery_id) is True
    assert db.get_metrics(repo_configured=False).context_entries == 1
