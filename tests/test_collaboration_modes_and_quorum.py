"""Collaboration modes + parallel weighted multi-verifier quorum.

Covers Goal section 5: real swarm/teamwork/high_precision modes, weighted
verifier auto-scoring, simultaneous parallel leasing (strong-first and
busy-strong fallback across 10+ verifiers), blind review isolation,
straggler reclaim, small-pool coordinator fallback, wait-for-all barrier
with approve_with_nits, exact 3 -> 2 -> weighted-vote escalation with the
Hard Objective Gate and coordinator tie-break, teamwork wave gating, and
gate/CLI/MCP wiring for mode/node-update/task-verify.
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.db import SwarmDB
from hub.gate import execute_gate, parse_argv
from hub.main import create_app
from hub.models import (
    NodeRegisterRequest,
    TaskCreateItem,
    TaskVerifyRequest,
    compute_default_verifier_score,
    compute_default_verify_targets,
)
from hub.router import claim_next_work

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "swarm-teamwork" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import swarm_client  # noqa: E402

TOKEN = "test-token"
HEADERS = {"X-Swarm-Token": TOKEN}


# ---------------------------------------------------------------- helpers
def make_db(tmp_path: Path) -> SwarmDB:
    return SwarmDB(tmp_path / "swarm.db")


def make_client(tmp_path: Path) -> TestClient:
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
    return TestClient(create_app(cfg))


def reg(
    db: SwarmDB,
    node_id: str,
    provider: str = "muse",
    role: str = "coder",
    tier: str = "fast",
    model: str | None = None,
    score: int | None = None,
    max_slots: int = 1,
):
    return db.register_node(
        NodeRegisterRequest(
            id=node_id,
            provider=provider,  # type: ignore[arg-type]
            role=role,  # type: ignore[arg-type]
            tier=tier,  # type: ignore[arg-type]
            model_name=model,
            verifier_score=score,
            max_slots=max_slots,
        )
    )


def base_roster(db: SwarmDB) -> None:
    reg(db, "coord-1", provider="antigravity", role="coordinator", tier="high")
    reg(db, "coder-1", provider="muse", role="coder")


def make_task(
    db: SwarmDB,
    *,
    difficulty: str = "medium",
    wave: int = 1,
    required: int | None = None,
    passes: int | None = None,
    path: str = "src/a.py",
    title: str = "Task one",
):
    goal = db.create_goal(f"Goal {title}", "desc")
    item = TaskCreateItem(
        title=title,
        description="desc",
        difficulty=difficulty,  # type: ignore[arg-type]
        wave=wave,
        owned_paths=[path],
        required_verify_score=required,
        min_verify_passes=passes,
    )
    return db.create_tasks_bulk(goal.id, "coord-1", [item])[0]


def to_review(db: SwarmDB, task_id: str, coder: str = "coder-1"):
    return db.update_task(
        task_id=task_id,
        status="review",
        assigned_to=coder,
        result_summary="handoff summary",
    )


def verify(db: SwarmDB, task_id: str, verifier: str, verdict: str, **kw: Any):
    return db.submit_task_verification(
        task_id,
        TaskVerifyRequest(verifier_id=verifier, verdict=verdict, **kw),  # type: ignore[arg-type]
    )


def claim(db: SwarmDB, agent: str, mode: str = "single"):
    return claim_next_work(db=db, agent_id=agent, mode=mode)


def leased_ids(db: SwarmDB, task_id: str) -> list[str]:
    return [
        v.verifier_id
        for v in db.list_task_verifications(task_id)
        if v.verdict == "leased"
    ]


def mcp_call(tc: TestClient, cid: int, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = tc.post(
        "/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": cid,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        },
    ).json()
    assert "result" in res, res
    return res["result"]["structuredContent"]


# ------------------------------------------------------------------- modes
def test_mode_persistence_and_verify_targets(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    assert db.get_collaboration_mode() == "swarm"
    assert db.set_collaboration_mode("high_precision") == "high_precision"

    conn = sqlite3.connect(str(tmp_path / "swarm.db"))
    row = conn.execute(
        "SELECT value FROM settings WHERE key='collaboration_mode'"
    ).fetchone()
    conn.close()
    assert row[0] == "high_precision"

    # A fresh SwarmDB on the same file sees the persisted mode.
    assert SwarmDB(tmp_path / "swarm.db").get_collaboration_mode() == "high_precision"
    with pytest.raises(ValueError):
        db.set_collaboration_mode("bogus")  # type: ignore[arg-type]

    assert compute_default_verify_targets("swarm", "high") == (2, 1)
    assert compute_default_verify_targets("teamwork", "low") == (2, 1)
    assert compute_default_verify_targets("teamwork", "medium") == (4, 1)
    assert compute_default_verify_targets("teamwork", "high") == (6, 1)
    assert compute_default_verify_targets("high_precision", "low") == (4, 2)
    assert compute_default_verify_targets("high_precision", "medium") == (6, 2)
    assert compute_default_verify_targets("high_precision", "high") == (8, 2)

    # Task defaults follow the active mode unless explicitly overridden.
    base_roster(db)
    task = make_task(db, difficulty="high")
    assert (task.required_verify_score, task.min_verify_passes) == (8, 2)
    db.set_collaboration_mode("teamwork")
    task = make_task(db, difficulty="medium", path="src/b.py", title="Task two")
    assert (task.required_verify_score, task.min_verify_passes) == (4, 1)


def test_mode_rest_state_health_and_sizing(tmp_path: Path) -> None:
    with make_client(tmp_path) as tc:
        assert tc.get("/health").json()["collaboration_mode"] == "swarm"
        state = tc.get("/api/state", headers=HEADERS).json()
        assert state["collaboration_mode"] == "swarm"
        assert state["swarm_sizing"]["collaboration_mode"] == "swarm"

        assert (
            tc.patch(
                "/api/collaboration-mode", json={"collaboration_mode": "teamwork"}
            ).status_code
            == 401
        )
        res = tc.patch(
            "/api/collaboration-mode",
            headers=HEADERS,
            json={"collaboration_mode": "high_precision"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["collaboration_mode"] == "high_precision"
        sizing = res.json()["swarm_sizing"]
        assert sizing["recommended_verifiers"] >= 10
        assert sizing["bottleneck_warning"]  # <2 verifiers online

        assert tc.get("/health").json()["collaboration_mode"] == "high_precision"
        state = tc.get("/api/state", headers=HEADERS).json()
        assert state["collaboration_mode"] == "high_precision"
        assert "online_verifier_pool_score" in state["swarm_sizing"]
        assert "pending_verify_demand" in state["swarm_sizing"]
        assert (
            tc.patch(
                "/api/collaboration-mode",
                headers=HEADERS,
                json={"collaboration_mode": "bogus"},
            ).status_code
            == 422
        )


# ----------------------------------------------------------------- scoring
@pytest.mark.parametrize(
    ("provider", "tier", "model", "expected"),
    [
        ("antigravity", "high", "neon", 6),
        ("antigravity", "high", "hydrogen", 4),
        ("antigravity", "high", None, 5),
        ("claude", "high", None, 5),
        ("claude", "medium", None, 3),
        ("gemini", "high", None, 5),
        ("gemini", "medium", None, 3),
        ("gpt", "high", None, 5),
        ("gpt", "medium", None, 3),
        ("muse", "fast", None, 2),
        ("muse", "high", "neon", 2),
    ],
)
def test_weighted_verifier_auto_scoring(
    tmp_path: Path, provider: str, tier: str, model: str | None, expected: int
) -> None:
    assert compute_default_verifier_score(provider, tier, model) == expected
    db = make_db(tmp_path)
    node = reg(
        db, "ver-1", provider=provider, role="verifier", tier=tier, model=model
    )
    assert node.verifier_score == expected
    assert node.model_name == model


def test_node_patch_cli_mcp_and_join_prompt(tmp_path: Path) -> None:
    with make_client(tmp_path) as tc:
        reg_res = tc.post(
            "/api/nodes/register",
            headers=HEADERS,
            json={
                "id": "ver-1",
                "provider": "antigravity",
                "role": "verifier",
                "model_name": "neon",
            },
        )
        assert reg_res.json()["verifier_score"] == 6

        patched = tc.patch(
            "/api/nodes/ver-1", headers=HEADERS, json={"model_name": "hydrogen"}
        )
        assert patched.json()["verifier_score"] == 4  # recomputed from model
        patched = tc.patch(
            "/api/nodes/ver-1",
            headers=HEADERS,
            json={"verifier_score": 9, "max_slots": 3},
        )
        assert patched.json()["verifier_score"] == 9
        assert patched.json()["max_slots"] == 3
        assert (
            tc.patch(
                "/api/nodes/nope-1", headers=HEADERS, json={"verifier_score": 3}
            ).status_code
            == 404
        )

        prompt = tc.post(
            "/api/join-prompt",
            headers=HEADERS,
            json={
                "provider": "antigravity",
                "agent_id": "ver-2",
                "model_name": "neon",
                "verifier_score": 6,
            },
        ).json()
        assert "--model neon" in prompt["cli_snippet"]
        assert "--verifier-score 6" in prompt["cli_snippet"]
        assert "--model neon" in prompt["prompt"]

        # MCP update_node + set_collaboration_mode + read_board sizing.
        node = mcp_call(tc, 1, "update_node", {"node_id": "ver-1", "model_name": "neon"})
        assert node["verifier_score"] == 6
        mode = mcp_call(tc, 2, "set_collaboration_mode", {"collaboration_mode": "teamwork"})
        assert mode["collaboration_mode"] == "teamwork"
        assert "swarm_sizing" in mode
        board = mcp_call(tc, 3, "read_board", {})
        assert board["collaboration_mode"] == "teamwork"
        assert board["swarm_sizing"]["collaboration_mode"] == "teamwork"


def test_muse_register_swap_and_auto_scale_into_verifier(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)

    explicit = reg(db, "muse-ver", provider="muse", role="verifier")
    assert explicit.role == "verifier" and explicit.verifier_score == 2

    swapped = db.swap_roles("coder-1", new_role="verifier")
    assert {n.id: n.role for n in swapped}["coder-1"] == "verifier"
    db.swap_roles("coder-1", new_role="coder")

    # Fresh DB: one coder, no verifier -> next auto Muse scales to verifier.
    db2 = SwarmDB(tmp_path / "second.db")
    reg(db2, "coord-1", provider="antigravity", role="coordinator", tier="high")
    reg(db2, "coder-1", provider="muse", role="coder")
    auto = db2.register_node(
        NodeRegisterRequest(id="muse-auto", provider="muse", role="auto")
    )
    assert auto.role == "verifier"


# ------------------------------------------------------- parallel leasing
def hp_review_task(db: SwarmDB, required: int = 8, passes: int = 2, **kw: Any):
    db.set_collaboration_mode("high_precision")
    task = make_task(db, difficulty="high", required=required, passes=passes, **kw)
    to_review(db, task.id)
    return task


def test_parallel_strong_first_neon_plus_muse(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-neon", provider="antigravity", role="verifier", tier="high", model="neon")
    reg(db, "ver-hydro", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    reg(db, "ver-muse", provider="muse", role="verifier")
    task = hp_review_task(db)

    res = claim(db, "ver-neon")
    assert [t.id for t in res.review_tasks] == [task.id]
    assert res.collaboration_mode == "high_precision"
    assert res.audit_checklist  # obsessive checklist attached in HP mode
    res = claim(db, "ver-muse")
    assert [t.id for t in res.review_tasks] == [task.id]
    # Neon 6 + Muse 2 = 8 covered in the SAME round; hydrogen gets nothing.
    assert sorted(leased_ids(db, task.id)) == ["ver-muse", "ver-neon"]
    assert claim(db, "ver-hydro").review_tasks == []


def test_parallel_busy_strong_fallback_hydrogen_plus_two_muse(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-neon", provider="antigravity", role="verifier", tier="high", model="neon")
    reg(db, "ver-hydro", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    for i in range(3):
        reg(db, f"ver-muse-{i}", provider="muse", role="verifier")
    db.set_collaboration_mode("high_precision")
    # Exact-fit task occupies the single-slot Neon; the 8-pt task must fall
    # back to lighter verifiers in parallel.
    busy = make_task(db, difficulty="high", required=6, passes=1, path="src/busy.py", title="Busy task")
    to_review(db, busy.id)
    # Neon takes the first review task and is then busy (single slot).
    assert [t.id for t in claim(db, "ver-neon").review_tasks] == [busy.id]
    task = make_task(db, difficulty="high", required=8, passes=2, path="src/main.py", title="Main task")
    to_review(db, task.id)
    for agent in ("ver-hydro", "ver-muse-0", "ver-muse-1"):
        assert [t.id for t in claim(db, agent).review_tasks] == [task.id]
    assert sorted(leased_ids(db, task.id)) == ["ver-hydro", "ver-muse-0", "ver-muse-1"]
    assert claim(db, "ver-muse-2").review_tasks == []  # 4+2+2 = 8 covered


def test_parallel_fallback_two_hydrogen_and_four_muse(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-h1", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    reg(db, "ver-h2", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    reg(db, "ver-muse", provider="muse", role="verifier")
    task = hp_review_task(db)
    claim(db, "ver-h1")
    claim(db, "ver-h2")
    assert sorted(leased_ids(db, task.id)) == ["ver-h1", "ver-h2"]  # 4+4 = 8
    assert claim(db, "ver-muse").review_tasks == []

    db2 = SwarmDB(tmp_path / "muse.db")
    base_roster(db2)
    for i in range(5):
        reg(db2, f"ver-muse-{i}", provider="muse", role="verifier")
    task2 = hp_review_task(db2)
    for i in range(4):
        assert [t.id for t in claim(db2, f"ver-muse-{i}").review_tasks] == [task2.id]
    assert len(leased_ids(db2, task2.id)) == 4  # 2x4 = 8 concurrently
    assert claim(db2, "ver-muse-4").review_tasks == []


def test_parallel_leasing_scales_past_ten_verifiers(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    for i in range(12):
        reg(db, f"ver-muse-{i}", provider="muse", role="verifier")
    task = hp_review_task(db, required=20, passes=10)
    for i in range(10):
        assert [t.id for t in claim(db, f"ver-muse-{i}").review_tasks] == [task.id]
    assert len(leased_ids(db, task.id)) == 10
    assert claim(db, "ver-muse-10").review_tasks == []
    assert claim(db, "ver-muse-11").review_tasks == []


def test_blind_review_isolation(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-neon", provider="antigravity", role="verifier", tier="high", model="neon")
    reg(db, "ver-muse", provider="muse", role="verifier")
    task = hp_review_task(db)
    claim(db, "ver-neon")
    claim(db, "ver-muse")

    result = verify(
        db, task.id, "ver-neon", "approve",
        notes="secret neon finding", checklist={"owned_paths": True},
    )
    assert result["evaluation"]["outcome"] == "waiting"  # muse lease pending
    assert db.get_task(task.id).status == "review"

    res = claim(db, "ver-muse")
    seen = {v.verifier_id: v for v in res.review_tasks[0].verifications}
    peer = seen["ver-neon"]
    assert peer.verdict == "leased"  # redacted until the round completes
    assert peer.notes is None
    assert peer.checklist == {}
    assert peer.tests_passed is None and peer.syntax_ok is None

    verify(db, task.id, "ver-muse", "approve", notes="muse ok")
    done = db.get_task(task.id)
    assert done.status == "done"
    notes = {v.verifier_id: v.notes for v in done.verifications}
    assert notes["ver-neon"] == "secret neon finding"  # visible after round


def test_straggler_lease_reclaims_to_another_verifier(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-1", provider="muse", role="verifier")
    reg(db, "ver-2", provider="muse", role="verifier")
    task = hp_review_task(db)
    claim(db, "ver-1")
    assert leased_ids(db, task.id) == ["ver-1"]

    conn = sqlite3.connect(str(tmp_path / "swarm.db"))
    conn.execute(
        "UPDATE task_verifications SET lease_expires_at='2000-01-01T00:00:00+00:00'"
    )
    conn.execute(
        "UPDATE tasks SET review_lease_expires_at='2000-01-01T00:00:00+00:00'"
    )
    conn.commit()
    conn.close()

    db.reclaim_expired_leases()
    assert leased_ids(db, task.id) == []
    assert [t.id for t in claim(db, "ver-2").review_tasks] == [task.id]
    assert leased_ids(db, task.id) == ["ver-2"]


def test_small_pool_coordinator_fallback(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-muse", provider="muse", role="verifier")  # pool score 2 < 8
    task = hp_review_task(db)
    res = claim(db, "coord-1")
    assert task.id in [t.id for t in res.review_tasks]
    assert "review_fallback" in res.reason


# ------------------------------------------------------------ wait-for-all
def test_wait_for_all_barrier_dedup_and_approve_with_nits(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-hydro", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    reg(db, "ver-muse-0", provider="muse", role="verifier")
    reg(db, "ver-muse-1", provider="muse", role="verifier")
    task = hp_review_task(db)
    for agent in ("ver-hydro", "ver-muse-0", "ver-muse-1"):
        claim(db, agent)

    r1 = verify(db, task.id, "ver-hydro", "reject", notes="same bug")
    assert r1["evaluation"]["outcome"] == "waiting"
    r2 = verify(db, task.id, "ver-muse-0", "reject", notes="same bug")
    assert r2["evaluation"]["outcome"] == "waiting"
    assert db.get_task(task.id).status == "review"  # barrier holds

    r3 = verify(db, task.id, "ver-muse-1", "approve_with_nits", notes="minor nit")
    assert r3["evaluation"]["outcome"] == "retry_coder"
    bounced = db.get_task(task.id)
    assert bounced.status == "pending"
    assert bounced.coder_reject_cycles == 1
    assert (bounced.feedback or "").count("same bug") == 1  # deduplicated
    assert "minor nit" in (bounced.feedback or "")


def test_approve_with_nits_counts_as_approval(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "ver-neon", provider="antigravity", role="verifier", tier="high", model="neon")
    reg(db, "ver-muse", provider="muse", role="verifier")
    task = hp_review_task(db)
    claim(db, "ver-neon")
    claim(db, "ver-muse")
    verify(db, task.id, "ver-neon", "approve_with_nits", notes="nit only")
    result = verify(db, task.id, "ver-muse", "approve")
    assert result["evaluation"]["outcome"] == "done"
    assert db.get_task(task.id).status == "done"


# ------------------------------------------------------------- escalation
def drive_to_final_vote(db: SwarmDB, task_id: str, rejecter: str = "ver-hydro") -> None:
    """3 coder reject cycles + 2 coordinator interventions, then reopen
    into review for the final weighted vote round."""
    for round_no in range(1, 6):
        to_review(db, task_id)
        result = verify(db, task_id, rejecter, "reject", notes=f"round {round_no} broken")
        task = db.get_task(task_id)
        if round_no <= 3:
            assert result["evaluation"]["outcome"] == "retry_coder"
            assert task.status == "pending"
            assert task.coder_reject_cycles == round_no
            assert task.assigned_to is None
            assert (task.vote_summary or {}).get("previous_coder") == "coder-1"
        else:
            assert result["evaluation"]["outcome"] == "escalate_coordinator"
            assert task.status == "failed"
            assert task.coder_reject_cycles == 3
            assert task.coordinator_interventions == round_no - 3
            assert (task.vote_summary or {}).get("awaiting_coordinator_intervention")
        if task.status == "failed":
            reopened = db.update_task(
                task_id=task_id, status="pending", coordinator_id="coord-1"
            )
            assert reopened.status == "pending"
    task = db.get_task(task_id)
    assert task.coder_reject_cycles == 3
    assert task.coordinator_interventions == 2
    to_review(db, task_id)


def escalation_setup(tmp_path: Path, name: str = "esc.db"):
    db = SwarmDB(tmp_path / name)
    base_roster(db)
    db.set_collaboration_mode("teamwork")
    reg(db, "ver-neon", provider="antigravity", role="verifier", tier="high", model="neon")
    reg(db, "ver-hydro", provider="antigravity", role="verifier", tier="high", model="hydrogen")
    reg(db, "ver-muse", provider="muse", role="verifier")
    task = make_task(db, difficulty="high", required=20, passes=3)
    return db, task


def lease_all(db: SwarmDB, task_id: str) -> None:
    for agent in ("ver-neon", "ver-hydro", "ver-muse"):
        assert task_id in [t.id for t in claim(db, agent).review_tasks]


def test_escalation_mentions_coder_not_coordinator_and_prefers_previous(
    tmp_path: Path,
) -> None:
    db, task = escalation_setup(tmp_path)
    to_review(db, task.id)
    verify(db, task.id, "ver-hydro", "reject", notes="broken")
    messages = db.list_messages(limit=20)
    bounce = [m for m in messages if "@coder-1" in m.content]
    assert bounce, [m.content for m in messages]
    assert "@coordinator" not in bounce[-1].content
    # Previous healthy coder is preferred for the retry.
    res = claim(db, "coder-1")
    assert task.id in [t.id for t in res.tasks]


def test_final_weighted_vote_approve_majority_done(tmp_path: Path) -> None:
    db, task = escalation_setup(tmp_path)
    drive_to_final_vote(db, task.id)
    lease_all(db, task.id)
    verify(db, task.id, "ver-neon", "approve")        # 6
    verify(db, task.id, "ver-muse", "approve")        # +2 = 8
    result = verify(db, task.id, "ver-hydro", "reject", notes="still bad")  # 4
    assert result["evaluation"]["outcome"] == "weighted_vote_done"
    done = db.get_task(task.id)
    assert done.status == "done"
    assert done.resolution_mode == "weighted_vote"


def test_final_weighted_vote_reject_strict_majority(tmp_path: Path) -> None:
    db, task = escalation_setup(tmp_path)
    db.update_node(node_id="ver-neon", verifier_score=9)
    drive_to_final_vote(db, task.id)
    lease_all(db, task.id)
    verify(db, task.id, "ver-hydro", "approve")       # 4
    verify(db, task.id, "ver-muse", "approve")        # +2 = 6
    result = verify(db, task.id, "ver-neon", "reject", notes="no")  # 9 > 6
    assert result["evaluation"]["outcome"] == "weighted_vote_failed"
    failed = db.get_task(task.id)
    assert failed.status == "failed"
    assert failed.resolution_mode == "weighted_vote"


def test_final_vote_hard_objective_gate(tmp_path: Path) -> None:
    db, task = escalation_setup(tmp_path)
    drive_to_final_vote(db, task.id)
    lease_all(db, task.id)
    verify(db, task.id, "ver-neon", "approve")        # 6
    verify(db, task.id, "ver-muse", "approve")        # +2 = 8 approve weight
    result = verify(
        db, task.id, "ver-hydro", "reject",
        notes="tests broken", tests_passed=False, syntax_ok=True,
    )
    # Approve weight (8) > reject weight (4), yet the hard gate fails it.
    assert result["evaluation"]["outcome"] == "weighted_vote_failed"
    failed = db.get_task(task.id)
    assert failed.status == "failed"
    assert (failed.vote_summary or {}).get("hard_gate_failed") is True


def test_final_vote_exact_tie_coordinator_tie_break(tmp_path: Path) -> None:
    db, task = escalation_setup(tmp_path)
    drive_to_final_vote(db, task.id)
    lease_all(db, task.id)
    verify(db, task.id, "ver-neon", "approve")        # 6
    verify(db, task.id, "ver-hydro", "reject", notes="no")   # 4
    result = verify(db, task.id, "ver-muse", "reject", notes="no")  # +2 = 6 tie
    assert result["evaluation"]["outcome"] == "tie_break_coordinator"
    tied = db.get_task(task.id)
    assert tied.status == "failed"
    assert (tied.vote_summary or {}).get("awaiting_tie_break")

    resolved = db.update_task(
        task_id=task.id, tie_break_verdict="done", coordinator_id="coord-1"
    )
    assert resolved.status == "done"
    assert resolved.resolution_mode == "coordinator_override"


def test_tie_break_failed_via_resolve(tmp_path: Path) -> None:
    db, task = escalation_setup(tmp_path, name="tie2.db")
    drive_to_final_vote(db, task.id)
    lease_all(db, task.id)
    verify(db, task.id, "ver-neon", "approve")
    verify(db, task.id, "ver-hydro", "reject", notes="no")
    verify(db, task.id, "ver-muse", "reject", notes="no")
    resolved = db.resolve_tie_break(task.id, "failed", "coord-1", notes="ship no")
    assert resolved is not None
    assert resolved.status == "failed"
    assert resolved.resolution_mode == "coordinator_override"


# -------------------------------------------------------------- wave gate
def test_teamwork_wave_gate_handoff_and_self_approval(tmp_path: Path) -> None:
    with make_client(tmp_path) as tc:
        tc.patch(
            "/api/collaboration-mode",
            headers=HEADERS,
            json={"collaboration_mode": "teamwork"},
        )
        for node in (
            {"id": "coord-1", "provider": "antigravity", "role": "coordinator"},
            {"id": "coder-1", "provider": "muse", "role": "coder"},
            {"id": "coder-2", "provider": "muse", "role": "coder"},
            {"id": "ver-hydro", "provider": "antigravity", "role": "verifier",
             "model_name": "hydrogen"},
        ):
            assert tc.post("/api/nodes/register", headers=HEADERS, json=node).status_code == 200
        goal = tc.post(
            "/api/goals", headers=HEADERS, json={"title": "Goal", "description": "desc"}
        ).json()
        tasks = tc.post(
            "/api/tasks",
            headers=HEADERS,
            json={
                "goal_id": goal["id"],
                "created_by": "coord-1",
                "tasks": [
                    {"title": "Wave one", "description": "desc", "wave": 1,
                     "owned_paths": ["src/w1.py"], "difficulty": "medium"},
                    {"title": "Wave two", "description": "desc", "wave": 2,
                     "owned_paths": ["src/w2.py"], "difficulty": "medium"},
                ],
            },
        ).json()["tasks"]
        wave1, wave2 = tasks[0], tasks[1]

        # Wave 2 is locked while Wave 1 is not done (both coders).
        nxt1 = tc.get("/api/next", headers=HEADERS,
                      params={"agent_id": "coder-1", "mode": "single"}).json()
        assert [t["id"] for t in nxt1["tasks"]] == [wave1["id"]]
        nxt2 = tc.get("/api/next", headers=HEADERS,
                      params={"agent_id": "coder-2", "mode": "single"}).json()
        assert wave2["id"] not in [t["id"] for t in nxt2["tasks"]]

        # Handoff summary is mandatory entering review in teamwork.
        bad = tc.patch(
            f"/api/tasks/{wave1['id']}", headers=HEADERS,
            json={"status": "review", "assigned_to": "coder-1"},
        )
        assert bad.status_code == 400
        ok = tc.patch(
            f"/api/tasks/{wave1['id']}", headers=HEADERS,
            json={"status": "review", "assigned_to": "coder-1",
                  "result_summary": "handoff"},
        )
        assert ok.status_code == 200, ok.text

        # Coder self-approval is forbidden (HTTP 400), both routes.
        self_done = tc.patch(
            f"/api/tasks/{wave1['id']}", headers=HEADERS,
            json={"status": "done", "reviewer_id": "coder-1"},
        )
        assert self_done.status_code == 400
        self_verify = tc.post(
            f"/api/tasks/{wave1['id']}/verify", headers=HEADERS,
            json={"verifier_id": "coder-1", "verdict": "approve"},
        )
        assert self_verify.status_code == 400

        verified = tc.post(
            f"/api/tasks/{wave1['id']}/verify", headers=HEADERS,
            json={"verifier_id": "ver-hydro", "verdict": "approve"},
        )
        assert verified.json()["task"]["status"] == "done"

        # Wave advances: Wave 2 is now claimable.
        nxt3 = tc.get("/api/next", headers=HEADERS,
                      params={"agent_id": "coder-2", "mode": "single"}).json()
        assert wave2["id"] in [t["id"] for t in nxt3["tasks"]]


def test_swarm_flat_mesh_allows_wave2_alongside_wave1(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    base_roster(db)
    reg(db, "coder-2", provider="muse", role="coder")
    assert db.get_collaboration_mode() == "swarm"
    goal = db.create_goal("Goal", "desc")
    tasks = db.create_tasks_bulk(
        goal.id,
        "coord-1",
        [
            TaskCreateItem(title="Wave one", description="desc", wave=1,
                           owned_paths=["src/w1.py"]),
            TaskCreateItem(title="Wave two", description="desc", wave=2,
                           owned_paths=["src/w2.py"]),
        ],
    )
    first = claim(db, "coder-1")
    second = claim(db, "coder-2")
    claimed = {t.id for t in first.tasks} | {t.id for t in second.tasks}
    assert claimed == {tasks[0].id, tasks[1].id}  # no wave gate in swarm


# --------------------------------------------------------------- gate/CLI
def test_gate_mode_node_update_task_verify_and_injection() -> None:
    calls: list[tuple[str, str, Any]] = []

    def fake(method: str, path: str, body: Any = None, timeout: float = 30.0):
        calls.append((method, path, body))
        return {"ok": True}

    execute_gate(parse_argv("mode --set high_precision"), requester=fake)
    assert calls[-1] == (
        "PATCH", "/api/collaboration-mode", {"collaboration_mode": "high_precision"}
    )
    execute_gate(
        parse_argv("register --id auto --provider antigravity --model neon --verifier-score 6"),
        requester=fake,
    )
    assert calls[-1][2]["model_name"] == "neon"
    assert calls[-1][2]["verifier_score"] == 6
    execute_gate(parse_argv("register --id auto --provider muse"), requester=fake)
    assert "model_name" not in calls[-1][2]  # legacy payload stays exact
    assert "verifier_score" not in calls[-1][2]

    execute_gate(
        parse_argv("node-update --agent ver-1 --model hydrogen --verifier-score 4 --role verifier"),
        requester=fake,
    )
    assert calls[-1] == (
        "PATCH", "/api/nodes/ver-1",
        {"model_name": "hydrogen", "verifier_score": 4, "role": "verifier"},
    )
    execute_gate(
        parse_argv(
            "task-verify --id task-1 --verifier ver-1 --verdict reject "
            "--severity blocker --tests-passed false --syntax-ok true --notes bad"
        ),
        requester=fake,
    )
    assert calls[-1] == (
        "POST", "/api/tasks/task-1/verify",
        {"verifier_id": "ver-1", "verdict": "reject", "notes": "bad",
         "severity": "blocker", "tests_passed": False, "syntax_ok": True},
    )
    execute_gate(
        parse_argv(
            "task-update --id task-1 --required-score 8 --min-passes 2 "
            "--tie-break done --coordinator coord-1 --criteria works"
        ),
        requester=fake,
    )
    assert calls[-1][2] == {
        "required_verify_score": 8,
        "min_verify_passes": 2,
        "tie_break_verdict": "done",
        "coordinator_id": "coord-1",
        "acceptance_criteria": "works",
    }

    for bad in (
        "mode --set bogus",
        "mode --set swarm && id",
        "task-verify --id t --verifier v --verdict maybe",
        "node-update --agent x; rm -rf /",
        "cat /etc/passwd",
    ):
        with pytest.raises(PermissionError):
            execute_gate(parse_argv(bad), requester=fake)


def test_cli_mode_node_update_task_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class FakeClient:
        def __init__(self, **kw: Any) -> None:
            seen["init"] = kw

        def invoke(self, gate, method, path, body=None, timeout=90.0):
            seen["call"] = (gate, method, path, body)
            return {"ok": True}

    monkeypatch.setattr(swarm_client, "SwarmClient", FakeClient)

    def run(argv: list[str]):
        with contextlib.redirect_stdout(io.StringIO()):
            assert swarm_client.main(argv) == 0
        return seen["call"]

    gate, method, path, body = run(["mode", "--set", "teamwork"])
    assert (gate, method, path, body) == (
        ["mode", "--set", "teamwork"],
        "PATCH",
        "/api/collaboration-mode",
        {"collaboration_mode": "teamwork"},
    )
    gate, method, path, body = run(
        ["register", "--id", "auto", "--provider", "antigravity",
         "--model", "neon", "--verifier-score", "6"]
    )
    assert "--model" in gate and body["model_name"] == "neon"
    assert body["verifier_score"] == 6
    gate, method, path, body = run(["register", "--id", "auto", "--provider", "muse"])
    assert "model_name" not in body and "--model" not in gate

    gate, method, path, body = run(["node-update", "--agent", "ver-1", "--verifier-score", "9"])
    assert (method, path, body) == ("PATCH", "/api/nodes/ver-1", {"verifier_score": 9})

    gate, method, path, body = run(
        ["task-verify", "--id", "task-1", "--verifier", "ver-1",
         "--verdict", "approve_with_nits", "--tests-passed", "true"]
    )
    assert (method, path) == ("POST", "/api/tasks/task-1/verify")
    assert body["tests_passed"] is True

    # --key (ssh) and context --key still coexist.
    args = swarm_client.build_parser().parse_args(
        ["--key", "/tmp/k.pem", "context-get", "--key", "wave0.contracts"]
    )
    assert args.ssh_key == "/tmp/k.pem"
    assert args.context_key == "wave0.contracts"
