"""Comprehensive test suite for Cinema Studio v3 (Swarm-Cinema-Architecture-v3-FA.pdf).

Covers all 6 mandatory Acceptance Tests from PDF v3 Page 9 plus deep unit/integration tests:
1. Standard tier (Muse authors+renders, self-approval blocked, 1 failed fix -> 2nd fix hits needs_review).
2. Pro tier without Muse (Gemini authors; waits in waiting_for_renderer even with AG cloud online; Muse returns & runs exact bundle).
3. Ultra tier with 2 cloud envs (multi-concept -> cloud render, local env blocked -> independent Gemini review -> 6th fix blocked -> needs_review).
4. Both render envs offline (zero VPS rendering/ffmpeg calls; code queue keeps running freely).
5. Disconnect & resume mid-MP4 transfer (resumes from exact byte offset, SHA-256 verified, zero duplicate generative takes).
6. Version lock, idempotency, scoped MCP & cross-owner isolation (stale version rejected, idempotent key single ID, client B blocked from client A).
Plus: 5-axis rubric N/A math & hard-rejects, non-destructive 0-indexed frame edit & subtitle-only 0-gen,
per-account video_slots=1 & isolated video_cooldown, upload_ticket & SSRF/redirect blocking,
SSH gate allowlist, and muse_media.py secret-scrubbed render bundle execution.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import socket
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hub.cinema import CinemaService
from hub.config import HubConfig
from hub.gate import execute_gate
from hub.main import create_app
from hub.media_store import MediaStore
from hub.models import (
    CinemaImportRequest,
    compute_edit_frame_window,
    select_cinema_engine,
)
from hub.quorum import evaluate_cinema_rubric

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills" / "swarm-teamwork" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import muse_media  # noqa: E402

ADMIN_TOKEN = "test-admin-token"
ADMIN_HEADERS = {"X-Swarm-Token": ADMIN_TOKEN}

# Valid minimal MP4 header (ftyp box) + deterministic binary body
FAKE_MP4_BYTES = (
    b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    + b"\x00\x00\x00\x08free"
    + (b"CINEMA-V3-FRAME-PAYLOAD-" * 400)
)
FAKE_ZIP_BYTES = b"PK\x03\x04" + b"\x00" * 32 + b"render.py"
FAKE_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


def _make_client(tmp_path: Path, **cfg_overrides: Any) -> TestClient:
    cfg = HubConfig(
        api_token=ADMIN_TOKEN,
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
        media_dir=tmp_path / "media",
        **cfg_overrides,
    )
    app = create_app(cfg)
    return TestClient(app)


def _upload_complete_asset(
    client: TestClient,
    project_id: str,
    filename: str = "clip.mp4",
    kind: str = "video",
    raw: bytes = FAKE_MP4_BYTES,
    headers: dict[str, str] = ADMIN_HEADERS,
    take_attempt_id: str | None = None,
    shot_id: str | None = None,
) -> dict[str, Any]:
    sha = hashlib.sha256(raw).hexdigest()
    init = client.post(
        "/api/cinema/media/push/init",
        headers=headers,
        json={
            "project_id": project_id,
            "filename": filename,
            "kind": kind,
            "expected_size_bytes": len(raw),
            "expected_sha256": sha,
            "take_attempt_id": take_attempt_id,
            "shot_id": shot_id,
        },
    )
    assert init.status_code == 200, init.text
    asset_id = init.json()["asset"]["id"]
    ch = client.post(
        "/api/cinema/media/push/chunk",
        headers=headers,
        json={
            "asset_id": asset_id,
            "offset": 0,
            "data_b64": base64.b64encode(raw).decode("ascii"),
        },
    )
    assert ch.status_code == 200, ch.text
    comp = client.post(
        "/api/cinema/media/push/complete",
        headers=headers,
        json={"asset_id": asset_id, "expected_sha256": sha},
    )
    assert comp.status_code == 200, comp.text
    return comp.json()


def _register_node(client: TestClient, **kwargs: Any) -> dict[str, Any]:
    body = {
        "id": kwargs.pop("id", "auto"),
        "provider": kwargs.pop("provider", "antigravity"),
        "tier": kwargs.pop("tier", "high"),
        "role": kwargs.pop("role", "coder"),
        "execution_env": kwargs.pop("execution_env", "cloud"),
        **kwargs,
    }
    resp = client.post("/api/nodes/register", headers=ADMIN_HEADERS, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _mcp(client: TestClient, token: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = client.post(
        "/mcp",
        headers={"X-Swarm-Token": token},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# =====================================================================
# ACCEPTANCE TEST 1: Standard Tier
# =====================================================================
def test_acceptance_1_standard_tier(tmp_path: Path) -> None:
    """Standard: Muse authors+renders, self-approval blocked, 1 failed fix -> 2nd fix hits needs_review."""
    client = _make_client(tmp_path)

    # Register two independent cloud Muse nodes (one author/renderer, one independent reviewer)
    muse1 = _register_node(
        client,
        id="muse-1",
        provider="muse",
        role="coder",
        tier="fast",
        execution_env="cloud",
        render_slots=1,
        capabilities=["ffmpeg_code", "render", "video_review"],
    )
    muse2 = _register_node(
        client,
        id="muse-2",
        provider="muse",
        role="verifier",
        tier="fast",
        execution_env="cloud",
        capabilities=["video_review"],
    )
    assert muse1["id"] == "muse-1" and muse2["id"] == "muse-2"

    # Create Standard Cinema project + plan 1 motion_code shot
    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Typography logo bumper", "duration_sec": 6, "quality_tier": "standard"},
    ).json()
    pid = proj["id"]

    planned = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Logo Intro",
                    "prompt": "Crisp animated brand intro",
                    "start_sec": 0,
                    "end_sec": 6,
                    "engine": "motion_code",
                    "quality_tier": "standard",
                }
            ],
        },
    ).json()
    shot = planned["shots"][0]
    shot_id = shot["id"]
    task_id = shot["task_id"]

    # Muse-1 claims authoring task
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-1"}).json()
    assert nxt["actionable"] is True
    assert nxt["tasks"][0]["id"] == task_id

    # Muse-1 submits code bundle -> claims render -> delivers v1
    bundle_asset = _upload_complete_asset(client, pid, "bundle_v1.zip", "render_bundle", FAKE_ZIP_BYTES)
    r_sub = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-1", "action": "submit_code_bundle", "render_bundle_asset_id": bundle_asset["id"]},
    )
    assert r_sub.status_code == 200, r_sub.text

    nxt_ren = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-1"}).json()
    assert nxt_ren["actionable"] is True and nxt_ren["tasks"][0]["kind"] == "video_render"

    mp4_v1 = _upload_complete_asset(client, pid, "shot_v1.mp4", "video", FAKE_MP4_BYTES)
    r_del1 = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-1", "action": "deliver_asset", "asset_id": mp4_v1["id"]},
    )
    assert r_del1.status_code == 200, r_del1.text
    assert r_del1.json()["shot"]["asset_version"] == 1

    # Self-approval by creator/renderer muse-1 MUST be blocked!
    self_v = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "muse-1",
            "verdict": "approve",
            "asset_version": 1,
            "rubric_scores": {"story": 19, "continuity": 19, "text_ui": 19},
            "technical_ok": True,
        },
    )
    assert self_v.status_code == 400
    assert "self-review" in self_v.text.lower() or "forbids" in self_v.text.lower()

    # Direct PATCH done by muse-1 also blocked!
    direct_done = client.patch(
        f"/api/tasks/{task_id}",
        headers=ADMIN_HEADERS,
        json={"status": "done", "reviewer_id": "muse-1"},
    )
    assert direct_done.status_code == 400

    # Independent muse-2 reviews & rejects v1 -> fix #1 (1/1)
    rej1 = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "muse-2",
            "verdict": "reject",
            "asset_version": 1,
            "rubric_scores": {"story": 14, "continuity": 14, "text_ui": 11},
            "technical_ok": True,
            "fix_recipe": {"repair_tier": "code_fix", "instructions": "Sharpen title font"},
            "notes": "Title kerning tight",
        },
    )
    assert rej1.status_code == 200, rej1.text
    assert rej1.json()["evaluation"]["outcome"] == "retry_code_fix"
    assert rej1.json()["evaluation"]["code_fix_count"] == 1
    assert rej1.json()["task"]["status"] == "pending"

    # Muse-1 performs allowed fix #1, submits bundle v2, renders & delivers v2
    nxt2 = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-1"}).json()
    assert nxt2["actionable"] is True
    client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-1", "action": "submit_code_bundle", "render_bundle_asset_id": bundle_asset["id"]},
    )
    nxt2_ren = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-1"}).json()
    assert nxt2_ren["actionable"] is True
    mp4_v2 = _upload_complete_asset(client, pid, "shot_v2.mp4", "video", FAKE_MP4_BYTES + b"v2")
    client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-1", "action": "deliver_asset", "asset_id": mp4_v2["id"]},
    )

    # Independent muse-2 rejects v2 -> 2nd fix blocked, stops deterministically at needs_review!
    rej2 = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "muse-2",
            "verdict": "reject",
            "asset_version": 2,
            "rubric_scores": {"story": 14, "continuity": 14, "text_ui": 12},
            "technical_ok": True,
            "fix_recipe": {"repair_tier": "code_fix"},
            "notes": "Still clipped",
        },
    )
    assert rej2.status_code == 200, rej2.text
    assert rej2.json()["evaluation"]["outcome"] == "needs_review"

    st = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    assert st["project"]["status"] == "needs_review"
    assert st["project"]["quality_tier"] == "standard"  # NEVER auto-upgraded!
    assert len(st["project"]["shots"][0]["rejected_history"]) == 2


# =====================================================================
# ACCEPTANCE TEST 2: Pro Tier Without Muse
# =====================================================================
def test_acceptance_2_pro_without_muse(tmp_path: Path) -> None:
    """Pro: Gemini authors code; even with AG cloud online, waits in waiting_for_renderer until Muse returns & runs exact bundle."""
    client = _make_client(tmp_path)
    # Even under all_hands policy, Pro MUST NOT allow AG to render!
    client.patch("/api/policy", headers=ADMIN_HEADERS, json={"routing_policy": "all_hands"})

    _register_node(
        client,
        id="ag-cloud-1",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="cloud",
        render_slots=2,
        capabilities=["ffmpeg_code", "render", "video_review"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Pro Persian motion infographic", "duration_sec": 10, "quality_tier": "pro"},
    ).json()
    pid = proj["id"]
    planned = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "ag-cloud-1",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Chart Sequence",
                    "prompt": "Animated revenue chart with Persian title",
                    "start_sec": 0,
                    "end_sec": 10,
                    "engine": "motion_code",
                    "quality_tier": "pro",
                }
            ],
        },
    ).json()
    shot = planned["shots"][0]
    shot_id = shot["id"]
    task_id = shot["task_id"]

    # Gemini/Antigravity claims authoring and submits exact code bundle
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "ag-cloud-1"}).json()
    assert nxt["actionable"] is True and nxt["tasks"][0]["id"] == task_id

    exact_bundle = _upload_complete_asset(client, pid, "pro_chart_bundle.zip", "render_bundle", FAKE_ZIP_BYTES)
    r_sub = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "ag-cloud-1",
            "action": "submit_code_bundle",
            "render_bundle_asset_id": exact_bundle["id"],
            "code_summary": "Chart v1 bundle",
        },
    )
    assert r_sub.status_code == 200, r_sub.text
    assert r_sub.json()["shot"]["phase"] == "waiting_for_renderer"

    # AG cloud is online and has ffmpeg_code + render_slots=2, yet Pro forbids AG from rendering!
    ag_try_render = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "ag-cloud-1"}).json()
    assert ag_try_render["actionable"] is False

    # AG also cannot force-deliver a Pro render
    fake_mp4 = _upload_complete_asset(client, pid, "illegal_ag.mp4", "video", FAKE_MP4_BYTES)
    illegal = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "ag-cloud-1", "action": "deliver_asset", "asset_id": fake_mp4["id"]},
    )
    assert illegal.status_code == 400

    # Now Muse comes back online -> Muse claims that EXACT bundle and renders it!
    _register_node(
        client,
        id="muse-cloud-1",
        provider="muse",
        role="coder",
        tier="fast",
        execution_env="cloud",
        render_slots=1,
        capabilities=["ffmpeg_code", "render"],
    )
    muse_claim = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-cloud-1"}).json()
    assert muse_claim["actionable"] is True
    claimed_task = muse_claim["tasks"][0]
    assert claimed_task["id"] == task_id
    assert claimed_task["cinema_meta"]["render_bundle_asset_id"] == exact_bundle["id"]

    rendered_mp4 = _upload_complete_asset(client, pid, "pro_rendered.mp4", "video", FAKE_MP4_BYTES)
    r_del = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-cloud-1", "action": "deliver_asset", "asset_id": rendered_mp4["id"]},
    )
    assert r_del.status_code == 200, r_del.text

    # In Pro tier, Gemini reviews & approves (independent session not required in Pro)
    ver = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-cloud-1",
            "verdict": "approve",
            "asset_version": 1,
            "rubric_scores": {"story": 18, "continuity": 17, "text_ui": 19, "audio": None, "physics": None},
            "technical_ok": True,
        },
    )
    assert ver.status_code == 200, ver.text
    assert ver.json()["task"]["status"] == "done"
    assert ver.json()["evaluation"]["cinema_rubric"]["quality_score"] == 90.0


# =====================================================================
# ACCEPTANCE TEST 3: Ultra Tier (Multi-Concept, Cloud-Only, Indep Gemini, 6th Fix Blocked)
# =====================================================================
def test_acceptance_3_ultra_multi_concept_and_budget(tmp_path: Path) -> None:
    """Ultra: multi-concept required, local env forbidden, cloud AG renders, independent Gemini reviews, 6th fix blocked -> needs_review."""
    client = _make_client(tmp_path)

    _register_node(
        client,
        id="ag-author",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="cloud",
        render_slots=0,  # author only
        capabilities=["video_review"],
    )
    _register_node(
        client,
        id="ag-local-laptop",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="local",  # PERSONAL COMPUTER — FORBIDDEN!
        render_slots=4,
        capabilities=["ffmpeg_code", "render"],
    )
    _register_node(
        client,
        id="ag-cloud-renderer",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="cloud",
        render_slots=1,
        capabilities=["ffmpeg_code", "render"],
    )
    _register_node(
        client,
        id="ag-reviewer-indep",
        provider="gemini",
        role="verifier",
        tier="high",
        execution_env="cloud",
        capabilities=["video_review"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Ultra brand launch title sequence", "duration_sec": 8, "quality_tier": "ultra"},
    ).json()
    pid = proj["id"]
    planned = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "ag-author",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Hero Motion",
                    "prompt": "Ultra geometric kinetic typography",
                    "start_sec": 0,
                    "end_sec": 8,
                    "engine": "motion_code",
                    "quality_tier": "ultra",
                }
            ],
        },
    ).json()
    shot = planned["shots"][0]
    shot_id = shot["id"]
    task_id = shot["task_id"]
    assert shot["phase"] == "concept_select"

    bundle = _upload_complete_asset(client, pid, "ultra_bundle.zip", "render_bundle", FAKE_ZIP_BYTES)
    # Submitting code bundle BEFORE selecting concept fails!
    pre_sel = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "ag-author", "action": "submit_code_bundle", "render_bundle_asset_id": bundle["id"]},
    )
    assert pre_sel.status_code == 400

    # Register >=2 concepts then select one
    r_c = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "ag-author",
            "action": "submit_concepts",
            "concept_options": [
                {"id": "c1", "title": "Minimal Swiss Grid"},
                {"id": "c2", "title": "Kinetic Neon Glass"},
            ],
        },
    )
    assert r_c.status_code == 200, r_c.text
    r_s = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "ag-author", "action": "select_concept", "selected_concept_id": "c2"},
    )
    assert r_s.status_code == 200, r_s.text

    # Run initial version + 5 failed code fixes; 6th rejection MUST stop at needs_review!
    for version in range(1, 7):
        r_b = client.post(
            f"/api/cinema/shots/{shot_id}/action",
            headers=ADMIN_HEADERS,
            json={"agent_id": "ag-author", "action": "submit_code_bundle", "render_bundle_asset_id": bundle["id"]},
        )
        assert r_b.status_code == 200, r_b.text

        # Local laptop NEVER gets render work!
        local_try = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "ag-local-laptop"}).json()
        assert local_try["tasks"] == []

        # Cloud AG Remote Agent claims & renders
        cloud_claim = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "ag-cloud-renderer"}).json()
        assert cloud_claim["actionable"] is True
        assert cloud_claim["tasks"][0]["id"] == task_id

        mp4 = _upload_complete_asset(client, pid, f"ultra_v{version}.mp4", "video", FAKE_MP4_BYTES + bytes([version]))
        # Local node cannot deliver either
        if version == 1:
            local_del = client.post(
                f"/api/cinema/shots/{shot_id}/action",
                headers=ADMIN_HEADERS,
                json={"agent_id": "ag-local-laptop", "action": "deliver_asset", "asset_id": mp4["id"]},
            )
            assert local_del.status_code == 400

        del_res = client.post(
            f"/api/cinema/shots/{shot_id}/action",
            headers=ADMIN_HEADERS,
            json={"agent_id": "ag-cloud-renderer", "action": "deliver_asset", "asset_id": mp4["id"]},
        )
        assert del_res.status_code == 200, del_res.text

        # Author self-approval forbidden in Ultra!
        if version == 1:
            self_v = client.post(
                f"/api/tasks/{task_id}/verify",
                headers=ADMIN_HEADERS,
                json={
                    "verifier_id": "ag-author",
                    "verdict": "approve",
                    "asset_version": version,
                    "rubric_scores": {"story": 20, "text_ui": 20},
                },
            )
            assert self_v.status_code == 400

        # Independent Gemini rejects
        rej = client.post(
            f"/api/tasks/{task_id}/verify",
            headers=ADMIN_HEADERS,
            json={
                "verifier_id": "ag-reviewer-indep",
                "verdict": "reject",
                "asset_version": version,
                "rubric_scores": {"story": 15, "continuity": 15, "text_ui": 12},
                "fix_recipe": {"repair_tier": "code_fix", "instructions": f"Fix pass {version}"},
                "notes": f"Defect in v{version}",
            },
        )
        assert rej.status_code == 200, rej.text
        if version < 6:
            assert rej.json()["evaluation"]["outcome"] == "retry_code_fix"
            assert rej.json()["evaluation"]["code_fix_count"] == version
        else:
            # 6th code fix blocked -> needs_review!
            assert rej.json()["evaluation"]["outcome"] == "needs_review"
            assert rej.json()["evaluation"]["code_fix_count"] == 5

    status = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    assert status["project"]["status"] == "needs_review"
    assert len(status["project"]["shots"][0]["rejected_history"]) == 6


# =====================================================================
# ACCEPTANCE TEST 4: Both Render Envs Offline -> Zero VPS Rendering & Code Queue Free
# =====================================================================
def test_acceptance_4_both_envs_offline_and_code_queue_free(tmp_path: Path) -> None:
    """Zero ffmpeg/ffprobe execution in hub/ (VPS) and code queue continues running while cinema waits."""
    # Static check: hub/ (VPS code) NEVER executes ffmpeg or ffprobe
    for py_file in (ROOT / "hub").glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert not re.search(r"subprocess\.(run|Popen|check_output|call)\s*\([^\)]*ff(mpeg|probe)", src), py_file.name
        assert not re.search(r"shutil\.which\s*\(\s*['\"]ff(mpeg|probe)['\"]\s*\)", src), py_file.name

    client = _make_client(tmp_path)

    # Register a coding-only node (NO render capabilities, both cloud render envs offline)
    _register_node(
        client,
        id="coder-only-1",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="cloud",
        render_slots=0,
        capabilities=["python"],
    )

    # Create a Cinema project with a render shot waiting for renderer
    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Cinema waiting for renderer", "duration_sec": 8, "quality_tier": "pro"},
    ).json()
    client.post(
        f"/api/cinema/projects/{proj['id']}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Render Wait",
                    "prompt": "Needs cloud ffmpeg renderer",
                    "start_sec": 0,
                    "end_sec": 8,
                    "engine": "ffmpeg_master",
                    "quality_tier": "pro",
                }
            ],
        },
    )

    # Concurrently create a regular software-engineering goal + coding task
    code_goal = client.post(
        "/api/goals",
        headers=ADMIN_HEADERS,
        json={"title": "Auth API", "description": "Build login endpoint", "domain": "code"},
    ).json()
    created = client.post(
        "/api/tasks",
        headers=ADMIN_HEADERS,
        json={
            "goal_id": code_goal["id"],
            "created_by": "coordinator",
            "tasks": [
                {
                    "title": "Implement JWT login",
                    "description": "Add /login route",
                    "owned_paths": ["src/auth.py"],
                    "kind": "feature",
                    "wave": 1,
                }
            ],
        },
    ).json()
    code_task_id = created["tasks"][0]["id"]

    # Coding node claims the code task freely while cinema shot stays in waiting_for_renderer!
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "coder-only-1"}).json()
    assert nxt["actionable"] is True
    assert nxt["tasks"][0]["id"] == code_task_id

    cin_status = client.get(f"/api/cinema/projects/{proj['id']}", headers=ADMIN_HEADERS).json()
    assert cin_status["project"]["shots"][0]["phase"] == "waiting_for_renderer"


# =====================================================================
# ACCEPTANCE TEST 5: Disconnect & Resume Mid-MP4 Transfer + Zero Duplicate Takes
# =====================================================================
def test_acceptance_5_disconnect_resume_and_no_duplicate_take(tmp_path: Path) -> None:
    """Mid-MP4 disconnect resumes from exact byte offset, SHA-256 matches, zero duplicate generative takes."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-vid-1",
        provider="muse",
        role="coder",
        tier="fast",
        execution_env="cloud",
        account_tag="acct-alpha",
        video_slots=1,
        capabilities=["video_gen"],
    )
    _register_node(
        client,
        id="muse-vid-2",
        provider="muse",
        role="coder",
        tier="fast",
        execution_env="cloud",
        account_tag="acct-beta",
        video_slots=1,
        capabilities=["video_gen"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Cinematic espresso slow-motion pour", "duration_sec": 5, "quality_tier": "pro"},
    ).json()
    pid = proj["id"]
    planned = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Espresso Pour",
                    "prompt": "Slow motion golden crema",
                    "start_sec": 0,
                    "end_sec": 5,
                    "engine": "muse_cinema",
                }
            ],
        },
    ).json()
    shot_id = planned["shots"][0]["id"]

    # Muse-1 claims generative shot and registers take_attempt_id BEFORE generation
    claim = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-vid-1"}).json()
    assert claim["actionable"] is True
    reg = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-vid-1", "action": "register_take_attempt", "take_attempt_id": "take-espresso-1"},
    )
    assert reg.status_code == 200
    assert reg.json()["shot"]["gen_take_count"] == 1

    # Start chunked MP4 upload: send ONLY first half, then disconnect!
    expected_sha = hashlib.sha256(FAKE_MP4_BYTES).hexdigest()
    split_at = len(FAKE_MP4_BYTES) // 2
    part1 = FAKE_MP4_BYTES[:split_at]
    part2 = FAKE_MP4_BYTES[split_at:]

    init1 = client.post(
        "/api/cinema/media/push/init",
        headers=ADMIN_HEADERS,
        json={
            "project_id": pid,
            "shot_id": shot_id,
            "take_attempt_id": "take-espresso-1",
            "filename": "espresso.mp4",
            "kind": "video",
            "expected_size_bytes": len(FAKE_MP4_BYTES),
            "expected_sha256": expected_sha,
            "agent_id": "muse-vid-1",
        },
    ).json()
    asset_id = init1["asset"]["id"]
    c1 = client.post(
        "/api/cinema/media/push/chunk",
        headers=ADMIN_HEADERS,
        json={"asset_id": asset_id, "offset": 0, "data_b64": base64.b64encode(part1).decode("ascii")},
    )
    assert c1.status_code == 200
    assert c1.json()["received_bytes"] == split_at

    # Simulate disconnect (node goes offline via quota/disconnect lease release)
    client.app.state.db.set_node_status("muse-vid-1", "offline", last_error="network_drop")

    # CRITICAL: Another Muse tab MUST NOT auto-dispatch a duplicate generative take while status is uncertain!
    dup_try = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-vid-2"}).json()
    assert dup_try["tasks"] == []

    # Muse-1 reconnects and calls init with same take_attempt_id -> resumes from exact split_at offset!
    client.post("/api/nodes/muse-vid-1/heartbeat", headers=ADMIN_HEADERS, json={"status": "working"})
    init_resume = client.post(
        "/api/cinema/media/push/init",
        headers=ADMIN_HEADERS,
        json={
            "project_id": pid,
            "shot_id": shot_id,
            "take_attempt_id": "take-espresso-1",
            "filename": "espresso.mp4",
            "kind": "video",
            "expected_size_bytes": len(FAKE_MP4_BYTES),
            "expected_sha256": expected_sha,
        },
    ).json()
    assert init_resume["resumed"] is True
    assert init_resume["asset"]["id"] == asset_id
    assert init_resume["asset"]["received_bytes"] == split_at

    # Idempotent re-register of same attempt NEVER increments gen_take_count
    reg_again = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-vid-1", "action": "register_take_attempt", "take_attempt_id": "take-espresso-1"},
    )
    assert reg_again.status_code == 200
    assert reg_again.json()["shot"]["gen_take_count"] == 1

    # Upload remaining bytes from exact offset and finalize with SHA-256 check
    c2 = client.post(
        "/api/cinema/media/push/chunk",
        headers=ADMIN_HEADERS,
        json={"asset_id": asset_id, "offset": split_at, "data_b64": base64.b64encode(part2).decode("ascii")},
    )
    assert c2.status_code == 200 and c2.json()["received_bytes"] == len(FAKE_MP4_BYTES)

    comp = client.post(
        "/api/cinema/media/push/complete",
        headers=ADMIN_HEADERS,
        json={"asset_id": asset_id, "expected_sha256": expected_sha},
    )
    assert comp.status_code == 200, comp.text
    assert comp.json()["status"] == "complete"
    assert comp.json()["sha256"] == expected_sha
    assert comp.json()["size_bytes"] == len(FAKE_MP4_BYTES)


# =====================================================================
# ACCEPTANCE TEST 6: Version Lock, Idempotency & Access Isolation
# =====================================================================
def test_acceptance_6_version_lock_idempotency_and_isolation(tmp_path: Path) -> None:
    """Stale asset_version rejected, idempotent key returns single ID, Client B blocked from Client A everywhere."""
    client = _make_client(tmp_path)

    # Create scoped MCP/REST tokens for Client A and Client B
    tok_a = client.post(
        "/api/cinema/tokens", headers=ADMIN_HEADERS, json={"owner_id": "client-a", "label": "Client A"}
    ).json()["token"]
    tok_b = client.post(
        "/api/cinema/tokens", headers=ADMIN_HEADERS, json={"owner_id": "client-b", "label": "Client B"}
    ).json()["token"]
    hdr_a = {"X-Swarm-Token": tok_a}
    hdr_b = {"X-Swarm-Token": tok_b}

    # 1. Scoped MCP tools/list exposes ONLY the 6 video_* tools; non-video calls return -32003
    listed = _mcp(client, tok_a, "tools/list")
    tool_names = {t["name"] for t in listed["result"]["tools"]}
    assert tool_names == {
        "video_generate", "video_import", "video_edit",
        "video_status", "video_result", "video_cancel",
    }
    blocked_call = _mcp(client, tok_a, "tools/call", {"name": "read_board", "arguments": {}})
    assert blocked_call["error"]["code"] == -32003

    # 2. Idempotency via MCP + REST returns single project ID; conflicting payload rejected
    m1 = _mcp(
        client,
        tok_a,
        "tools/call",
        {
            "name": "video_generate",
            "arguments": {"prompt": "Client A coffee commercial", "duration_sec": 12, "idempotency_key": "idem-a-1"},
        },
    )
    proj_a_id = m1["result"]["structuredContent"]["id"]
    m2 = _mcp(
        client,
        tok_a,
        "tools/call",
        {
            "name": "video_generate",
            "arguments": {"prompt": "Client A coffee commercial", "duration_sec": 12, "idempotency_key": "idem-a-1"},
        },
    )
    assert m2["result"]["structuredContent"]["id"] == proj_a_id

    conflict = client.post(
        "/api/cinema/generate",
        headers=hdr_a,
        json={"prompt": "DIFFERENT PROMPT", "duration_sec": 12, "idempotency_key": "idem-a-1"},
    )
    assert conflict.status_code == 400

    # 3. Version Lock on Cinema verification + finalize Project A
    _register_node(client, id="muse-c1", provider="muse", role="coder", execution_env="cloud", render_slots=1, capabilities=["ffmpeg_code", "render"])
    _register_node(client, id="ag-ver1", provider="antigravity", role="verifier", execution_env="cloud", capabilities=["video_review"])

    planned = client.post(
        f"/api/cinema/projects/{proj_a_id}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [{"seq_index": 1, "title": "Final Cut", "prompt": "Cut", "start_sec": 0, "end_sec": 12, "engine": "ffmpeg_master"}],
        },
    ).json()
    shot_id = planned["shots"][0]["id"]
    task_id = planned["shots"][0]["task_id"]

    # Deliver v1, reject v1, deliver v2
    a1 = _upload_complete_asset(client, proj_a_id, "v1.mp4", "video", FAKE_MP4_BYTES)
    client.post(f"/api/cinema/shots/{shot_id}/action", headers=ADMIN_HEADERS, json={"agent_id": "muse-c1", "action": "submit_assembly", "asset_id": a1["id"]})
    client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={"verifier_id": "ag-ver1", "verdict": "reject", "asset_version": 1, "rubric_scores": {"story": 12, "continuity": 12}},
    )
    a2 = _upload_complete_asset(client, proj_a_id, "v2.mp4", "video", FAKE_MP4_BYTES + b"FINAL")
    client.post(f"/api/cinema/shots/{shot_id}/action", headers=ADMIN_HEADERS, json={"agent_id": "muse-c1", "action": "submit_assembly", "asset_id": a2["id"]})

    # Stale verdict targeting asset_version=1 MUST be rejected!
    stale = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={"verifier_id": "ag-ver1", "verdict": "approve", "asset_version": 1, "rubric_scores": {"story": 19, "continuity": 19}},
    )
    assert stale.status_code == 400
    assert "stale" in stale.text.lower()

    # Valid verdict targeting asset_version=2 approves & finalizes Project A
    ok_v = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={"verifier_id": "ag-ver1", "verdict": "approve", "asset_version": 2, "rubric_scores": {"story": 19, "continuity": 18, "text_ui": 18}},
    )
    assert ok_v.status_code == 200, ok_v.text

    # Client A fetches result & download ticket successfully
    res_a = client.get(f"/api/cinema/projects/{proj_a_id}/result", headers=hdr_a).json()
    assert res_a["ready"] is True
    dl_url = res_a["download_url"]
    dl_ok = client.get(dl_url, headers=hdr_a)
    assert dl_ok.status_code == 200 and dl_ok.content == FAKE_MP4_BYTES + b"FINAL"

    # 4. Client B is strictly BLOCKED from Project A status, result, media info/stream, download link, and MCP!
    assert client.get(f"/api/cinema/projects/{proj_a_id}", headers=hdr_b).status_code == 403
    assert client.get(f"/api/cinema/projects/{proj_a_id}/result", headers=hdr_b).status_code == 403
    assert client.post(f"/api/cinema/projects/{proj_a_id}/cancel", headers=hdr_b).status_code == 403
    assert client.get(f"/api/cinema/media/{a2['id']}/info", headers=hdr_b).status_code == 403
    assert client.get(f"/api/cinema/media/{a2['id']}/stream", headers=hdr_b).status_code == 403
    assert client.get(dl_url, headers=hdr_b).status_code == 403

    mcp_b_status = _mcp(client, tok_b, "tools/call", {"name": "video_status", "arguments": {"project_id": proj_a_id}})
    assert mcp_b_status["error"]["code"] == -32003
    mcp_b_result = _mcp(client, tok_b, "tools/call", {"name": "video_result", "arguments": {"project_id": proj_a_id}})
    assert mcp_b_result["error"]["code"] == -32003

    # Broadcast state snapshot NEVER leaks download_ticket or raw bytes
    state_json = json.dumps(client.get("/api/state", headers=ADMIN_HEADERS).json())
    assert res_a["download_ticket"] not in state_json
    assert "CINEMA-V3-FRAME-PAYLOAD" not in state_json


# =====================================================================
# EXTRA v3 INVARIANTS: Rubric, Non-Destructive Edit, Video Slots/Cooldown, SSRF, Gate, Secret Scrub
# =====================================================================
def test_rubric_math_and_engine_selection() -> None:
    assert select_cinema_engine(needs_realism=True, needs_exact_text_or_ui=False) == "muse_cinema"
    assert select_cinema_engine(needs_realism=False, needs_exact_text_or_ui=True) == "motion_code"
    assert select_cinema_engine(needs_realism=True, needs_exact_text_or_ui=True) == "hybrid"
    assert select_cinema_engine(needs_realism=False, needs_exact_text_or_ui=False, existing_clip_only=True) == "ffmpeg_master"

    # N/A axes dropped from denominator
    r1 = evaluate_cinema_rubric(
        {"story": 18, "continuity": 17, "text_ui": 18, "audio": None, "physics": None},
        technical_ok=True,
        critical_defect=False,
        verdict="approve",
    )
    assert r1["approved"] is True
    assert r1["quality_score"] == round(5.0 * (53 / 3.0), 2)

    # Single axis < 10 -> hard reject even with high average
    r2 = evaluate_cinema_rubric(
        {"story": 20, "continuity": 20, "physics": 20, "text_ui": 9, "audio": 20},
        technical_ok=True,
        critical_defect=False,
        verdict="approve",
    )
    assert r2["approved"] is False
    assert r2["hard_reject"] is True
    assert any("axis_below_10:text_ui=9" in x for x in r2["reasons"])

    # Critical defect -> hard reject
    r3 = evaluate_cinema_rubric(
        {"story": 19, "continuity": 19},
        technical_ok=True,
        critical_defect=True,
        verdict="approve",
    )
    assert r3["approved"] is False


def test_non_destructive_frame_exact_edit_and_subtitle_only(tmp_path: Path) -> None:
    win = compute_edit_frame_window(8.0, 12.0, fps=24)
    assert win["start_frame"] == 192
    assert win["end_frame"] == 287
    assert win["pre_ref_frame"] == 191
    assert win["post_ref_frame"] == 288

    client = _make_client(tmp_path)
    base = _upload_complete_asset(client, "imports-admin", "orig.mp4", "video", FAKE_MP4_BYTES)

    edited = client.post(
        "/api/cinema/edit",
        headers=ADMIN_HEADERS,
        json={
            "base_asset_id": base["id"],
            "start_sec": 8.0,
            "end_sec": 12.0,
            "fps": 24,
            "instruction": "Add Persian subtitle at bottom",
            "keep_original_audio": True,
            "subtitle_only": True,
        },
    ).json()
    assert edited["base_asset_id"] == base["id"]
    shot = edited["shots"][0]
    assert shot["engine"] == "ffmpeg_master"
    assert shot["max_generative_takes"] == 0
    assert shot["edit_window"]["start_frame"] == 192
    assert shot["edit_window"]["end_frame"] == 287


def test_per_account_video_slots_and_isolated_video_cooldown(tmp_path: Path) -> None:
    """Two Muse tabs with same account_tag share video_slots=1; video_cooldown pauses ONLY video_gen."""
    client = _make_client(tmp_path)
    _register_node(client, id="muse-t1", provider="muse", role="coder", execution_env="cloud", account_tag="shared-acct", video_slots=1, render_slots=1, capabilities=["video_gen", "ffmpeg_code"])
    _register_node(client, id="muse-t2", provider="muse", role="coder", execution_env="cloud", account_tag="shared-acct", video_slots=1, render_slots=1, capabilities=["video_gen", "ffmpeg_code"])

    proj = client.post("/api/cinema/generate", headers=ADMIN_HEADERS, json={"prompt": "Two shots", "duration_sec": 10}).json()
    client.post(
        f"/api/cinema/projects/{proj['id']}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {"seq_index": 1, "title": "S1", "prompt": "Shot 1", "start_sec": 0, "end_sec": 5, "engine": "muse_cinema", "wave": 1},
                {"seq_index": 2, "title": "S2", "prompt": "Shot 2", "start_sec": 5, "end_sec": 10, "engine": "muse_cinema", "wave": 1},
            ],
        },
    )

    # Tab 1 claims S1 -> active_video_slots for shared-acct is now 1/1 -> Tab 2 cannot claim S2!
    c1 = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-t1", "mode": "single"}).json()
    assert len(c1["tasks"]) == 1
    c2 = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-t2", "mode": "single"}).json()
    assert c2["tasks"] == []

    # Set video cooldown on muse-t1 -> releases S1 & blocks video_gen on shared-acct, while coding task STILL claims!
    cd = client.post("/api/nodes/muse-t1/video_cooldown", headers=ADMIN_HEADERS, json={"cooldown_seconds": 1800})
    assert cd.status_code == 200
    assert client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-t2"}).json()["tasks"] == []

    g_code = client.post("/api/goals", headers=ADMIN_HEADERS, json={"title": "Fix bug", "description": "Bug", "domain": "code"}).json()
    client.post("/api/tasks", headers=ADMIN_HEADERS, json={"goal_id": g_code["id"], "created_by": "coord", "tasks": [{"title": "Patch", "description": "Patch", "owned_paths": ["a.py"]}]})
    code_claim = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-t2"}).json()
    assert len(code_claim["tasks"]) == 1 and code_claim["tasks"][0]["kind"] == "feature"


def test_import_upload_ticket_and_ssrf_blocking(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Route 1: upload_ticket
    imp = client.post(
        "/api/cinema/import",
        headers=ADMIN_HEADERS,
        json={"mode": "upload_ticket", "filename": "ref.png", "kind": "image", "expected_size_bytes": len(FAKE_PNG_BYTES)},
    ).json()
    put1 = client.put(imp["upload_url"], content=FAKE_PNG_BYTES)
    assert put1.status_code == 200 and put1.json()["status"] == "complete"
    # Reuse of upload ticket rejected
    assert client.put(imp["upload_url"], content=FAKE_PNG_BYTES).status_code == 400

    # Route 2: anti-SSRF private IP & redirect blocking on MediaStore.fetch_from_public_url
    store = MediaStore(tmp_path / "ssrf_media")

    def _private_dns(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]

    with pytest.raises(ValueError, match="SSRF|private|loopback|reserved"):
        store.fetch_from_public_url(
            "https://metadata.example.com/clip.mp4",
            tmp_path / "ssrf_media" / "bad.mp4",
            kind="video",
            filename="clip.mp4",
            resolver=_private_dns,
        )

    class _RedirectOpener:
        def open(self, req: Any, timeout: float = 20.0) -> Any:
            raise urllib.error.HTTPError(req.full_url, 302, "Found", {}, io.BytesIO(b""))

    def _public_dns(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    with pytest.raises(ValueError, match="Redirect|302"):
        store.fetch_from_public_url(
            "https://example.com/clip.mp4",
            tmp_path / "ssrf_media" / "redir.mp4",
            kind="video",
            filename="clip.mp4",
            resolver=_public_dns,
            opener=_RedirectOpener(),
        )


def test_ssh_gate_cinema_allowlist_and_render_secret_scrubbing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, Any]] = []

    def _fake_req(method: str, path: str, body: Any = None, timeout: float = 40.0) -> dict[str, Any]:
        calls.append((method, path, body))
        return {"ok": True}

    execute_gate(["media-info", "--asset-id", "asset-123"], requester=_fake_req)
    assert calls[-1][0] == "GET" and "/api/cinema/media/asset-123/info" in calls[-1][1]

    execute_gate(["video-cooldown", "--agent", "muse-1", "--seconds", "900"], requester=_fake_req)
    assert calls[-1][2]["cooldown_seconds"] == 900

    # Arbitrary shell chaining still strictly forbidden
    with pytest.raises(PermissionError):
        execute_gate(["media-info", "--asset-id", "a", "&&", "id"], requester=_fake_req)

    # Verify muse_media.run_render_bundle scrubs Swarm/GitHub/API secrets from subprocess env!
    monkeypatch.setenv("SWARM_API_TOKEN", "super-secret-hub-token")
    monkeypatch.setenv("SWARM_SSH_PASSWORD", "super-secret-ssh-pass")
    monkeypatch.setenv("SWARM_CINEMA_TOKEN", "super-secret-cinema-tok")
    monkeypatch.setenv("GITHUB_TOKEN", "super-secret-gh")

    script = tmp_path / "render.py"
    script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "out = Path(sys.argv[sys.argv.index('--out-dir') + 1])\n"
        "(out / 'env_dump.json').write_text(json.dumps(dict(os.environ)))\n"
        "(out / 'out.mp4').write_bytes(b'\\x00\\x00\\x00\\x18ftypmp42\\x00\\x00\\x00\\x00mp42isom')\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "render_out"
    res = muse_media.run_render_bundle(script, out_dir)
    assert res["ok"] is True
    assert res["output_path"] and res["output_path"].endswith("out.mp4")

    leaked_env = json.loads((out_dir / "env_dump.json").read_text(encoding="utf-8"))
    for forbidden in ("SWARM_API_TOKEN", "SWARM_SSH_PASSWORD", "SWARM_CINEMA_TOKEN", "GITHUB_TOKEN"):
        assert forbidden not in leaked_env, f"{forbidden} leaked into render subprocess!"


def test_muse_media_cli_resumable_push_and_pull(tmp_path: Path) -> None:
    """muse_media.push_file_resumable recovers from a mid-transfer drop and pull_file_resumable verifies SHA-256."""
    client = _make_client(tmp_path)
    src_file = tmp_path / "source_clip.mp4"
    src_file.write_bytes(FAKE_MP4_BYTES)

    dropped_once = {"done": False}

    class _AdapterClient:
        def invoke(
            self,
            gate_args: list[str],
            http_method: str,
            http_path: str,
            body: dict[str, Any] | None = None,
            timeout: float = 90.0,
        ) -> dict[str, Any]:
            if http_path.endswith("/push/chunk") and body and body.get("offset", 0) > 0 and not dropped_once["done"]:
                dropped_once["done"] = True
                raise RuntimeError("Simulated SSH connection reset mid-MP4")
            if http_method == "POST":
                resp = client.post(http_path, headers=ADMIN_HEADERS, json=body)
            else:
                resp = client.get(http_path, headers=ADMIN_HEADERS)
            assert resp.status_code == 200, resp.text
            return resp.json()

    adapter = _AdapterClient()
    uploaded = muse_media.push_file_resumable(
        client=adapter,  # type: ignore[arg-type]
        project_id="proj-resumable",
        file_path=src_file,
        kind="video",
        take_attempt_id="take-cli-1",
        chunk_bytes=2048,
    )
    assert dropped_once["done"] is True
    assert uploaded["status"] == "complete"
    assert uploaded["sha256"] == hashlib.sha256(FAKE_MP4_BYTES).hexdigest()

    pulled_path = tmp_path / "pulled_clip.mp4"
    pulled = muse_media.pull_file_resumable(
        client=adapter,  # type: ignore[arg-type]
        asset_id=uploaded["id"],
        out_path=pulled_path,
        chunk_bytes=3000,
    )
    assert pulled["sha256"] == uploaded["sha256"]
    assert pulled_path.read_bytes() == FAKE_MP4_BYTES

