"""Comprehensive Acceptance Test Suite for Swarm Cinema Architecture v5 (Swarm-Cinema-Architecture-v5-FA.pdf).

Verifies all mandatory acceptance tests on PDF Page 15 (with simulated/mocked generator — zero real API calls):
1. One file, three segments (یک فایل، سه بخش): 3 timeline cuts from 1 18s raw take in Economy -> 1 reservation only;
   quality rejection in Economy does NOT issue a 2nd permit; budget stays consumed; 4 independent metering numbers.
2. Chat without receipt (چت بدون رسید): strict mode blocks chat_only dispatch & delivers manual prompt;
   owner-approved chat sends 1 message, keeps total_actual_attempts strictly None (Unknown != 0), triggers
   uncertain_halt across project+account until reconciled; zero budget blocks even owner-approved chat.
3. Concurrent projects on 1 account rolling-window cap (1/24h): atomic transaction grants ONLY 1 one-time permit;
   permit replay blocked; release_unsent_reservation works ONLY pre-consumption with proof_not_sent=True;
   cancel keeps consumed attempts counted.
4. Zero budget even with Ultra: 0 generative reservations/dispatches (waiting_for_budget:zero), code shots run.
5. Balanced budget (3 attempts / 90s / 1 regen) + owner regen approval: 3 dispatches incl. 1 regen succeed, 4th blocked;
   video_edit and tier upgrade to Ultra do NOT reset project counters, keeping previous approved final_asset_id usable.
6. Price/text edit (ادیت قیمت): edit_layer="price_text" + editable_layer_key updates layer with 0 generator calls.
7. Preview -> Final same code_version lock + independent reviewer enforced even in swarm collaboration mode.
8. Strict project asset isolation (even same owner), scoped MCP token blocked from elevating budget or enabling
   regen/uncontrolled chat, owner-only policy endpoints, and zero ticket/permit/path leaks in /api/state.
9. Node disconnect marks in-flight attempt uncertain (preserving reservation), usage observations keep attributed_delta=None
   when concurrent or stale, SSH gate v5 allowlist commands, and muse_media.py v5 probe fields.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.gate import execute_gate
from hub.main import create_app

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills" / "swarm-teamwork" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import muse_media  # noqa: E402

ADMIN_TOKEN = "test-v5-admin-token"
ADMIN_HEADERS = {"X-Swarm-Token": ADMIN_TOKEN}

FAKE_MP4_BYTES = (
    b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    + b"\x00\x00\x00\x08free"
    + (b"CINEMA-V5-FRAME-PAYLOAD-" * 300)
)
FAKE_ZIP_BYTES = b"PK\x03\x04" + b"\x00" * 32 + b"render.py"


def _make_client(tmp_path: Path, **cfg_overrides: Any) -> TestClient:
    cfg = HubConfig(
        api_token=ADMIN_TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "swarm_v5.db",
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
    return TestClient(create_app(cfg))


def _register_node(client: TestClient, **kwargs: Any) -> dict[str, Any]:
    body = {
        "id": kwargs.pop("id", "auto"),
        "provider": kwargs.pop("provider", "muse"),
        "tier": kwargs.pop("tier", "fast"),
        "role": kwargs.pop("role", "coder"),
        "execution_env": kwargs.pop("execution_env", "cloud"),
        **kwargs,
    }
    resp = client.post("/api/nodes/register", headers=ADMIN_HEADERS, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _upload_complete_asset(
    client: TestClient,
    project_id: str,
    filename: str = "take.mp4",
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


def _mcp(client: TestClient, token: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = client.post(
        "/mcp",
        headers={"X-Swarm-Token": token},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# =====================================================================
# TEST 1: One file, three segments (یک فایل، سه بخش) + Economy no-regen
# =====================================================================
def test_v5_one_file_three_segments_economy_no_regen(tmp_path: Path) -> None:
    """Page 3, 12, 15: 3 timeline cuts map to ONE 18s raw take in Economy; rejection does NOT issue a 2nd permit."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-ctrl",
        provider="muse",
        role="coder",
        execution_env="cloud",
        video_control_mode="controlled",
        video_slots=1,
        render_slots=1,
        capabilities=["video_gen", "ffmpeg_code", "render"],
    )
    _register_node(
        client,
        id="ag-rev",
        provider="antigravity",
        role="verifier",
        tier="high",
        execution_env="cloud",
        capabilities=["video_review"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "30s Persian perfume commercial with 3 product cuts + info + price card",
            "duration_sec": 30,
            "aspect_ratio": "9:16",
            "quality": "pro",
            "generation_budget": "economy",
            "account_tag": "acct-eco",
        },
    ).json()
    pid = proj["id"]
    assert proj["generation_budget"] == "economy"
    assert proj["quality_tier"] == "pro"

    planned = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "key": "take_main",
                    "seq_index": 1,
                    "title": "Master 18s Product Take",
                    "prompt": "Slow macro orbit around glass perfume bottle on dark marble",
                    "start_sec": 0,
                    "end_sec": 18,
                    "engine": "muse_cinema",
                    "quality_tier": "pro",
                    "requested_seconds": 18.0,
                },
                {
                    "key": "info_card",
                    "seq_index": 2,
                    "title": "Info Card 18-24s",
                    "prompt": "Persian typography feature highlights",
                    "start_sec": 18,
                    "end_sec": 24,
                    "engine": "motion_code",
                    "quality_tier": "pro",
                    "requested_seconds": 0.0,
                },
                {
                    "key": "price_endcard",
                    "seq_index": 3,
                    "title": "Price & Logo Endcard 24-30s",
                    "prompt": "Editable Persian price card and brand logo",
                    "start_sec": 24,
                    "end_sec": 30,
                    "engine": "motion_code",
                    "quality_tier": "pro",
                    "requested_seconds": 0.0,
                },
            ],
            "timeline_segments": [
                {
                    "seq_index": 1,
                    "title": "Cut 1 Establishing",
                    "segment_type": "generative_cut",
                    "timeline_start_sec": 0,
                    "timeline_end_sec": 6,
                    "source_shot_key": "take_main",
                    "source_in_sec": 0,
                    "source_out_sec": 6,
                },
                {
                    "seq_index": 2,
                    "title": "Cut 2 Cropped Detail",
                    "segment_type": "generative_cut",
                    "timeline_start_sec": 6,
                    "timeline_end_sec": 12,
                    "source_shot_key": "take_main",
                    "source_in_sec": 6,
                    "source_out_sec": 12,
                    "crop_transform": {"scale": 1.35, "x": 120, "y": 80},
                },
                {
                    "seq_index": 3,
                    "title": "Cut 3 Hero Reveal",
                    "segment_type": "generative_cut",
                    "timeline_start_sec": 12,
                    "timeline_end_sec": 18,
                    "source_shot_key": "take_main",
                    "source_in_sec": 12,
                    "source_out_sec": 18,
                },
                {
                    "seq_index": 4,
                    "title": "Info Graphics",
                    "segment_type": "code_layer",
                    "timeline_start_sec": 18,
                    "timeline_end_sec": 24,
                    "source_shot_key": "info_card",
                    "source_in_sec": 0,
                    "source_out_sec": 6,
                },
                {
                    "seq_index": 5,
                    "title": "Price & Logo",
                    "segment_type": "overlay",
                    "timeline_start_sec": 24,
                    "timeline_end_sec": 30,
                    "source_shot_key": "price_endcard",
                    "source_in_sec": 0,
                    "source_out_sec": 6,
                    "editable_layer_key": "price_card",
                },
            ],
            "editable_layers": [
                {
                    "layer_key": "price_card",
                    "layer_type": "price",
                    "content": {"price": "490,000 تومان", "cta": "سفارش آنلاین"},
                }
            ],
        },
    )
    assert planned.status_code == 200, planned.text
    plan_data = planned.json()
    assert len(plan_data["timeline_segments"]) == 5
    assert len(plan_data["editable_layers"]) == 1
    assert plan_data["plan_summary"]["planned_attempts"] == 1
    assert plan_data["plan_summary"]["planned_fresh_seconds"] == 18.0
    assert plan_data["plan_summary"]["generative_cut_segments"] == 3
    assert plan_data["plan_summary"]["calls_saved_by_one_take"] == 2

    gen_shot = plan_data["shots"][0]
    shot_id = gen_shot["id"]
    task_id = gen_shot["task_id"]

    # Claim generative task on controlled Muse node
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-ctrl"}).json()
    assert nxt["actionable"] is True
    assert nxt["tasks"][0]["id"] == task_id

    # Reserve ONE take attempt -> receives one-time permit_token
    res1 = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-ctrl",
            "action": "reserve_take_attempt",
            "requested_seconds": 18.0,
        },
    )
    assert res1.status_code == 200, res1.text
    r1_body = res1.json()
    att_id = r1_body["take_attempt_id"]
    permit = r1_body["permit_token"]
    assert permit and permit.startswith("prm_")

    # Consume one-time permit (simulating controlled dispatch)
    c1 = client.post(
        f"/api/cinema/attempts/{att_id}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-ctrl", "permit_token": permit, "provider_job_id": "job-eco-1"},
    )
    assert c1.status_code == 200, c1.text
    assert c1.json()["consumed"] is True

    # Replay of same one-time permit MUST fail!
    c1_replay = client.post(
        f"/api/cinema/attempts/{att_id}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-ctrl", "permit_token": permit, "provider_job_id": "job-eco-dup"},
    )
    assert c1_replay.status_code in (400, 403), c1_replay.text

    # Releasing reservation AFTER permit consumption MUST fail!
    rel_fail = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-ctrl",
            "action": "release_unsent_reservation",
            "take_attempt_id": att_id,
            "proof_not_sent": True,
        },
    )
    assert rel_fail.status_code == 400, rel_fail.text

    # Upload 1 single 18s MP4 and deliver it -> ALL 3 generative_cut segments must point to this exact asset_id!
    raw_mp4 = _upload_complete_asset(
        client, pid, "master_18s.mp4", "video", FAKE_MP4_BYTES, take_attempt_id=att_id, shot_id=shot_id
    )
    deliv = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-ctrl",
            "action": "deliver_asset",
            "asset_id": raw_mp4["id"],
            "delivered_seconds": 18.0,
        },
    )
    assert deliv.status_code == 200, deliv.text

    status_mid = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    video_cuts = [s for s in status_mid["project"]["timeline_segments"] if s["segment_type"] == "generative_cut"]
    assert len(video_cuts) == 3
    assert all(seg["source_asset_id"] == raw_mp4["id"] for seg in video_cuts)
    assert status_mid["actual_attempts"]["total_actual_attempts"] == 1
    assert status_mid["actual_attempts"]["controlled_dispatches"] == 1
    assert status_mid["actual_attempts"]["receipted_jobs"] == 1
    assert status_mid["video_seconds"]["requested_output_seconds"] == 18.0
    assert status_mid["video_seconds"]["delivered_output_seconds"] == 18.0
    assert status_mid["video_seconds"]["edited_timeline_seconds"] == 30.0
    assert status_mid["remaining_budget"]["effective_remaining_attempts"] == 0

    # Independent reviewer rejects take -> in Economy tier, regeneration MUST be forbidden and NO 2nd permit issued!
    rej = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-rev",
            "verdict": "reject",
            "asset_version": 1,
            "take_attempt_id": att_id,
            "rubric_scores": {"story": 12, "continuity": 13, "physics": 12},
            "technical_ok": True,
            "notes": "Lighting slightly flat",
        },
    )
    assert rej.status_code == 200, rej.text

    status_after = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    shot_after = status_after["project"]["shots"][0]
    assert shot_after["phase"] == "needs_review"
    assert shot_after["waiting_reason"] == "regeneration_forbidden_in_budget:economy"
    # Attempt remains consumed (still 1, remaining 0)
    assert status_after["actual_attempts"]["total_actual_attempts"] == 1
    assert status_after["remaining_budget"]["effective_remaining_attempts"] == 0
    assert status_after["project"]["take_attempts"][0]["status"] == "rejected_consumed"

    # Trying to reserve a 2nd take MUST fail
    res2 = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-ctrl",
            "action": "reserve_take_attempt",
            "operation_type": "regenerate",
            "requested_seconds": 12.0,
        },
    )
    assert res2.status_code in (400, 403), res2.text


# =====================================================================
# TEST 2: Chat without receipt (چت بدون رسید) — strict vs owner-approved halt
# =====================================================================
def test_v5_chat_without_receipt_strict_and_owner_approved_halt(tmp_path: Path) -> None:
    """Page 5, 6, 15: chat_only blocked by default (strict); owner-approved logs unknown count (None != 0) & halts."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-chat",
        provider="muse",
        role="coder",
        execution_env="cloud",
        account_tag="acct-chat",
        video_control_mode="chat_only",
        chat_policy="strict",
        video_slots=1,
        render_slots=1,
        capabilities=["video_gen", "ffmpeg_code", "render"],
    )

    # Create project 1 (economy) on acct-chat
    p1 = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Ocean waves cinematic clip",
            "duration_sec": 10,
            "quality": "pro",
            "generation_budget": "economy",
            "account_tag": "acct-chat",
        },
    ).json()
    pid1 = p1["id"]
    plan1 = client.post(
        f"/api/cinema/projects/{pid1}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Waves",
                    "prompt": "Golden hour ocean waves",
                    "start_sec": 0,
                    "end_sec": 10,
                    "engine": "muse_cinema",
                    "quality_tier": "pro",
                    "requested_seconds": 10.0,
                }
            ],
        },
    ).json()
    shot1_id = plan1["shots"][0]["id"]

    # Strict default: scheduler MUST NOT assign video_gen to chat_only node!
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-chat"}).json()
    assert nxt["tasks"] == []

    # Direct record_chat_dispatch MUST also be rejected in strict mode (403)
    blocked_chat = client.post(
        f"/api/cinema/shots/{shot1_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-chat", "action": "record_chat_dispatch", "requested_seconds": 10.0},
    )
    assert blocked_chat.status_code == 403, blocked_chat.text
    assert "strict" in blocked_chat.text.lower()

    # Zero-budget project CANNOT enable allow_uncontrolled_chat even by owner!
    p_zero = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Zero budget test",
            "duration_sec": 8,
            "quality": "ultra",
            "generation_budget": "zero",
            "account_tag": "acct-chat",
        },
    ).json()
    pol_zero = client.patch(
        f"/api/cinema/projects/{p_zero['id']}/policy",
        headers=ADMIN_HEADERS,
        json={"allow_uncontrolled_chat": True},
    ).json()
    assert pol_zero["allow_uncontrolled_chat"] is False

    # Owner explicitly approves optional chat dispatch on p1 and updates node chat_policy
    upd_node = client.patch(
        "/api/nodes/muse-chat",
        headers=ADMIN_HEADERS,
        json={"chat_policy": "owner_approved_chat"},
    )
    assert upd_node.status_code == 200, upd_node.text
    pol_ok = client.patch(
        f"/api/cinema/projects/{pid1}/policy",
        headers=ADMIN_HEADERS,
        json={"allow_uncontrolled_chat": True},
    )
    assert pol_ok.status_code == 200, pol_ok.text
    assert pol_ok.json()["allow_uncontrolled_chat"] is True

    # Now 1 chat message dispatch is allowed -> logs sent_messages=1, internal_execution_count=None, uncertain_halt=True!
    chat_ok = client.post(
        f"/api/cinema/shots/{shot1_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-chat", "action": "record_chat_dispatch", "requested_seconds": 10.0},
    )
    assert chat_ok.status_code == 200, chat_ok.text
    chat_body = chat_ok.json()
    assert chat_body["uncertain_halt"] is True
    att_id = chat_body["attempt"]["id"]
    assert chat_body["attempt"]["internal_execution_count"] is None
    assert chat_body["attempt"]["status"] == "uncertain"

    # Verify 4 independent metering numbers: Unknown MUST be None, NEVER 0 and NEVER 1!
    st1 = client.get(f"/api/cinema/projects/{pid1}", headers=ADMIN_HEADERS).json()
    assert st1["control_path"] == "chat_only"
    assert st1["sent_messages"]["count"] == 1
    assert st1["actual_attempts"]["unknown_count_items"] == 1
    assert st1["actual_attempts"]["total_actual_attempts"] is None
    assert st1["video_seconds"]["delivered_output_seconds"] is None
    assert st1["remaining_budget"]["uncertain_halt"] is True
    assert st1["remaining_budget"]["effective_remaining_attempts"] == 0

    # A 2nd project on the SAME account_tag MUST be halted until reconciled!
    p2 = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Second project same account",
            "duration_sec": 10,
            "quality": "pro",
            "generation_budget": "balanced",
            "account_tag": "acct-chat",
        },
    ).json()
    plan2 = client.post(
        f"/api/cinema/projects/{p2['id']}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Blocked Shot",
                    "prompt": "Should halt on uncertain account",
                    "start_sec": 0,
                    "end_sec": 10,
                    "engine": "muse_cinema",
                    "quality_tier": "pro",
                    "requested_seconds": 10.0,
                }
            ],
        },
    ).json()
    _register_node(
        client,
        id="muse-ctrl-same-acct",
        provider="muse",
        role="coder",
        execution_env="cloud",
        account_tag="acct-chat",
        video_control_mode="controlled",
        video_slots=1,
        capabilities=["video_gen"],
    )
    res_halted = client.post(
        f"/api/cinema/shots/{plan2['shots'][0]['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-ctrl-same-acct", "action": "reserve_take_attempt", "requested_seconds": 10.0},
    )
    assert res_halted.status_code == 400, res_halted.text
    assert "uncertain" in res_halted.text.lower() or "reconcil" in res_halted.text.lower()

    # Owner reconciles uncertain attempt -> halt clears!
    rec = client.post(
        f"/api/cinema/attempts/{att_id}/reconcile",
        headers=ADMIN_HEADERS,
        json={
            "status": "failed_after_dispatch",
            "reconciled_by": "owner",
            "notes": "Confirmed provider ran 1 failed take",
        },
    )
    assert rec.status_code == 200, rec.text
    st1_after = client.get(f"/api/cinema/projects/{pid1}", headers=ADMIN_HEADERS).json()
    assert st1_after["remaining_budget"]["uncertain_halt"] is False

    # Now project 2 on same account can reserve!
    res_unblocked = client.post(
        f"/api/cinema/shots/{plan2['shots'][0]['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-ctrl-same-acct", "action": "reserve_take_attempt", "requested_seconds": 10.0},
    )
    assert res_unblocked.status_code == 200, res_unblocked.text


# =====================================================================
# TEST 3: Concurrent projects on 1 account cap (1/24h) + atomic reservation
# =====================================================================
def test_v5_concurrent_projects_single_account_cap_atomic(tmp_path: Path) -> None:
    """Page 4, 6, 15: Two concurrent projects on 1 account (cap 1/24h) -> ONLY ONE receives a one-time permit."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-shared",
        provider="muse",
        role="coder",
        execution_env="cloud",
        account_tag="shared-acct",
        video_control_mode="controlled",
        video_slots=2,
        capabilities=["video_gen"],
    )

    # Set account rolling-window budget: 1 attempt per 24h
    ab = client.put(
        "/api/cinema/accounts/shared-acct/budget",
        headers=ADMIN_HEADERS,
        json={"max_attempts": 1, "window_seconds": 86400, "chat_policy": "strict", "updated_by": "owner"},
    )
    assert ab.status_code == 200, ab.text
    assert ab.json()["remaining_attempts"] == 1

    def _create_gen_shot(title: str) -> tuple[str, str]:
        pr = client.post(
            "/api/cinema/generate",
            headers=ADMIN_HEADERS,
            json={
                "prompt": title,
                "duration_sec": 12,
                "quality": "pro",
                "generation_budget": "economy",
                "account_tag": "shared-acct",
            },
        ).json()
        pl = client.post(
            f"/api/cinema/projects/{pr['id']}/plan",
            headers=ADMIN_HEADERS,
            json={
                "created_by": "coordinator",
                "include_assembly": False,
                "shots": [
                    {
                        "seq_index": 1,
                        "title": title,
                        "prompt": title,
                        "start_sec": 0,
                        "end_sec": 12,
                        "engine": "muse_cinema",
                        "quality_tier": "pro",
                        "requested_seconds": 12.0,
                    }
                ],
            },
        ).json()
        return pr["id"], pl["shots"][0]["id"]

    pid_a, shot_a = _create_gen_shot("Concurrent Project A")
    pid_b, shot_b = _create_gen_shot("Concurrent Project B")

    def _try_reserve(shot_id: str) -> tuple[int, dict[str, Any]]:
        r = client.post(
            f"/api/cinema/shots/{shot_id}/action",
            headers=ADMIN_HEADERS,
            json={"agent_id": "muse-shared", "action": "reserve_take_attempt", "requested_seconds": 12.0},
        )
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_try_reserve, shot_a)
        f_b = pool.submit(_try_reserve, shot_b)
        res_a = f_a.result()
        res_b = f_b.result()

    statuses = sorted([res_a[0], res_b[0]])
    assert statuses == [200, 400], f"Expected exactly 1 success and 1 budget rejection, got {res_a}, {res_b}"

    winner_shot, winner_body = (shot_a, res_a[1]) if res_a[0] == 200 else (shot_b, res_b[1])
    loser_shot = shot_b if res_a[0] == 200 else shot_a
    winner_pid = pid_a if res_a[0] == 200 else pid_b

    # Pre-consumption release with proof_not_sent=True frees the reservation!
    rel_no_proof = client.post(
        f"/api/cinema/shots/{winner_shot}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-shared",
            "action": "release_unsent_reservation",
            "take_attempt_id": winner_body["take_attempt_id"],
            "proof_not_sent": False,
        },
    )
    assert rel_no_proof.status_code == 400

    rel_ok = client.post(
        f"/api/cinema/shots/{winner_shot}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "muse-shared",
            "action": "release_unsent_reservation",
            "take_attempt_id": winner_body["take_attempt_id"],
            "proof_not_sent": True,
        },
    )
    assert rel_ok.status_code == 200, rel_ok.text
    assert rel_ok.json()["released"] is True

    # Now the other project can reserve and consume the 1 account attempt!
    res_other = client.post(
        f"/api/cinema/shots/{loser_shot}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-shared", "action": "reserve_take_attempt", "requested_seconds": 12.0},
    )
    assert res_other.status_code == 200, res_other.text
    other_att = res_other.json()["take_attempt_id"]
    other_perm = res_other.json()["permit_token"]
    client.post(
        f"/api/cinema/attempts/{other_att}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-shared", "permit_token": other_perm, "provider_job_id": "job-b"},
    )
    loser_pid = pid_b if res_a[0] == 200 else pid_a
    # Cancelling loser project after dispatch keeps the account attempt CONSUMED!
    cancel_r = client.post(f"/api/cinema/projects/{loser_pid}/cancel", headers=ADMIN_HEADERS)
    assert cancel_r.status_code == 200
    acct_after = client.get("/api/cinema/accounts/shared-acct/budget", headers=ADMIN_HEADERS).json()
    assert acct_after["used_attempts_in_window"] == 1
    assert acct_after["remaining_attempts"] == 0
    # Winner project still cannot reserve because cancelled dispatched attempt stays consumed
    res_again = client.post(
        f"/api/cinema/shots/{winner_shot}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-shared", "action": "reserve_take_attempt", "requested_seconds": 12.0},
    )
    assert res_again.status_code == 400
    assert winner_pid


# =====================================================================
# TEST 4: Zero budget even with Ultra (0 generative dispatches; code runs)
# =====================================================================
def test_v5_zero_budget_even_with_ultra(tmp_path: Path) -> None:
    """Page 4, 15: Zero budget even on Ultra -> 0 generative reservations/dispatches while code shots run."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-zero-test",
        provider="muse",
        role="coder",
        execution_env="cloud",
        video_control_mode="controlled",
        video_slots=1,
        render_slots=1,
        capabilities=["video_gen", "ffmpeg_code", "render"],
    )
    _register_node(
        client,
        id="ag-zero-coder",
        provider="antigravity",
        role="coder",
        tier="high",
        execution_env="cloud",
        capabilities=["ffmpeg_code"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Ultra quality zero-gen explainer",
            "duration_sec": 18,
            "quality": "ultra",
            "generation_budget": "zero",
        },
    ).json()
    pid = proj["id"]
    assert proj["quality_tier"] == "ultra"
    assert proj["generation_budget"] == "zero"

    plan = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Blocked Generative Shot",
                    "prompt": "Should never dispatch",
                    "start_sec": 0,
                    "end_sec": 12,
                    "engine": "muse_cinema",
                    "quality_tier": "ultra",
                    "requested_seconds": 12.0,
                },
                {
                    "seq_index": 2,
                    "title": "Code Motion Shot",
                    "prompt": "Manim animated chart",
                    "start_sec": 12,
                    "end_sec": 18,
                    "engine": "motion_code",
                    "quality_tier": "ultra",
                    "requested_seconds": 0.0,
                },
            ],
        },
    ).json()

    gen_shot = plan["shots"][0]
    code_shot = plan["shots"][1]
    assert gen_shot["phase"] == "waiting_for_budget"
    assert gen_shot["waiting_reason"] == "waiting_for_budget:zero"

    # Controlled Muse MUST NOT receive the generative shot!
    nxt_muse = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-zero-test"}).json()
    if nxt_muse["actionable"]:
        assert all(t["id"] != gen_shot["task_id"] for t in nxt_muse["tasks"])

    # Direct reservation on zero-budget shot MUST be rejected!
    res_zero = client.post(
        f"/api/cinema/shots/{gen_shot['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-zero-test", "action": "reserve_take_attempt", "requested_seconds": 12.0},
    )
    assert res_zero.status_code in (400, 403), res_zero.text

    # Meanwhile Gemini cloud node CAN claim the code-driven Ultra shot!
    nxt_ag = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "ag-zero-coder"}).json()
    assert nxt_ag["actionable"] is True
    assert nxt_ag["tasks"][0]["id"] == code_shot["task_id"]


# =====================================================================
# TEST 5: Balanced budget (3 attempts / 1 regen) & no reset on edit / upgrade
# =====================================================================
def test_v5_balanced_budget_regen_and_no_reset_on_edit_or_upgrade(tmp_path: Path) -> None:
    """Page 4, 13, 15: Balanced allows 3 attempts incl. 1 approved regen; 4th blocked; edit/upgrade never resets."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-bal",
        provider="muse",
        role="coder",
        execution_env="cloud",
        video_control_mode="controlled",
        video_slots=2,
        capabilities=["video_gen", "video_edit", "ffmpeg_code"],
    )
    _register_node(
        client,
        id="ag-bal-rev",
        provider="antigravity",
        role="verifier",
        tier="high",
        execution_env="cloud",
        capabilities=["video_review"],
    )

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Balanced budget 3-shot campaign",
            "duration_sec": 45,
            "quality": "pro",
            "generation_budget": "balanced",
            "allow_regeneration": True,
        },
    ).json()
    pid = proj["id"]
    assert proj["allow_regeneration"] is True

    plan = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {"seq_index": 1, "title": "Shot 1", "prompt": "S1", "start_sec": 0, "end_sec": 20, "engine": "muse_cinema", "requested_seconds": 20.0},
                {"seq_index": 2, "title": "Shot 2", "prompt": "S2", "start_sec": 20, "end_sec": 40, "engine": "muse_cinema", "requested_seconds": 20.0},
            ],
        },
    ).json()
    s1, s2 = plan["shots"][0], plan["shots"][1]

    # Attempt 1: Shot 1 generate (20s)
    r1 = client.post(
        f"/api/cinema/shots/{s1['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "reserve_take_attempt", "operation_type": "generate", "requested_seconds": 20.0},
    )
    assert r1.status_code == 200, r1.text
    client.post(
        f"/api/cinema/attempts/{r1.json()['take_attempt_id']}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "permit_token": r1.json()["permit_token"], "provider_job_id": "bal-1"},
    )
    a1 = _upload_complete_asset(client, pid, "s1_v1.mp4", "video", FAKE_MP4_BYTES, take_attempt_id=r1.json()["take_attempt_id"])
    client.post(
        f"/api/cinema/shots/{s1['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "deliver_asset", "asset_id": a1["id"], "delivered_seconds": 20.0},
    )
    # Reject Shot 1 -> since balanced + allow_regeneration=True, shot re-queues for 1 regeneration!
    rej1 = client.post(
        f"/api/tasks/{s1['task_id']}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-bal-rev",
            "verdict": "reject",
            "asset_version": 1,
            "take_attempt_id": r1.json()["take_attempt_id"],
            "rubric_scores": {"story": 12, "physics": 12},
            "technical_ok": True,
        },
    )
    assert rej1.status_code == 200, rej1.text

    # Attempt 2: Shot 1 regenerate (20s) -> succeeds (1st regen out of 1 allowed)!
    r2 = client.post(
        f"/api/cinema/shots/{s1['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "reserve_take_attempt", "operation_type": "regenerate", "requested_seconds": 20.0},
    )
    assert r2.status_code == 200, r2.text
    client.post(
        f"/api/cinema/attempts/{r2.json()['take_attempt_id']}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "permit_token": r2.json()["permit_token"], "provider_job_id": "bal-2"},
    )
    a1_v2 = _upload_complete_asset(client, pid, "s1_v2.mp4", "video", FAKE_MP4_BYTES, take_attempt_id=r2.json()["take_attempt_id"])
    client.post(
        f"/api/cinema/shots/{s1['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "deliver_asset", "asset_id": a1_v2["id"], "delivered_seconds": 20.0},
    )
    client.post(
        f"/api/tasks/{s1['task_id']}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-bal-rev",
            "verdict": "approve",
            "asset_version": 2,
            "take_attempt_id": r2.json()["take_attempt_id"],
            "rubric_scores": {"story": 18, "continuity": 18, "physics": 18},
            "technical_ok": True,
        },
    )

    # Attempt 3: Shot 2 generate (20s) -> succeeds (3rd and final balanced attempt)
    r3 = client.post(
        f"/api/cinema/shots/{s2['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "reserve_take_attempt", "operation_type": "generate", "requested_seconds": 20.0},
    )
    assert r3.status_code == 200, r3.text
    client.post(
        f"/api/cinema/attempts/{r3.json()['take_attempt_id']}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "permit_token": r3.json()["permit_token"], "provider_job_id": "bal-3"},
    )
    a2 = _upload_complete_asset(client, pid, "s2_v1.mp4", "video", FAKE_MP4_BYTES, take_attempt_id=r3.json()["take_attempt_id"])
    client.post(
        f"/api/cinema/shots/{s2['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "deliver_asset", "asset_id": a2["id"], "delivered_seconds": 20.0},
    )
    client.post(
        f"/api/tasks/{s2['task_id']}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-bal-rev",
            "verdict": "approve",
            "asset_version": 1,
            "take_attempt_id": r3.json()["take_attempt_id"],
            "rubric_scores": {"story": 18, "continuity": 18, "physics": 18},
            "technical_ok": True,
        },
    )

    # 4th dispatch MUST be rejected!
    r4 = client.post(
        f"/api/cinema/shots/{s2['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-bal", "action": "reserve_take_attempt", "operation_type": "generate", "requested_seconds": 10.0},
    )
    assert r4.status_code in (400, 403), r4.text

    # Calling video_edit AND upgrading quality to Ultra MUST NOT reset consumed attempts (still 3/3)!
    st_before_edit = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    prev_final = st_before_edit["project"]["final_asset_id"]
    assert prev_final == a2["id"]

    edit_res = client.post(
        "/api/cinema/edit",
        headers=ADMIN_HEADERS,
        json={
            "project_id": pid,
            "start_sec": 5.0,
            "end_sec": 12.0,
            "instruction": "Regenerate character pose in generative layer",
            "edit_layer": "generative",
            "quality": "ultra",
        },
    )
    assert edit_res.status_code == 200, edit_res.text
    edit_proj = edit_res.json()
    # Counters NOT reset -> enters waiting_for_budget while preserving previous approved final_asset_id!
    assert edit_proj["status"] == "waiting_for_budget"
    assert edit_proj["final_asset_id"] == prev_final
    assert edit_proj["budget_status"]["project_cap"]["used_attempts"] == 3
    assert edit_proj["budget_status"]["effective_remaining_attempts"] == 0


# =====================================================================
# TEST 6: Price/text edit (ادیت قیمت) — 0 generator calls
# =====================================================================
def test_v5_price_text_edit_zero_generator_calls(tmp_path: Path) -> None:
    """Page 13, 15: Changing price/text on editable_layer_key executes with 0 generative calls even in Zero budget."""
    client = _make_client(tmp_path)
    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={
            "prompt": "Product reel with editable price tag",
            "duration_sec": 12,
            "quality": "pro",
            "generation_budget": "zero",
        },
    ).json()
    pid = proj["id"]

    client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {"seq_index": 1, "title": "Price Card", "prompt": "Price 250T", "start_sec": 0, "end_sec": 12, "engine": "motion_code"}
            ],
            "editable_layers": [
                {"layer_key": "price_card", "layer_type": "price", "content": {"price": "250,000 تومان"}}
            ],
        },
    )

    # Price edit on zero-budget project MUST succeed with 0 generative budget usage!
    edit_r = client.post(
        "/api/cinema/edit",
        headers=ADMIN_HEADERS,
        json={
            "project_id": pid,
            "start_sec": 8.0,
            "end_sec": 12.0,
            "instruction": "Change price to 190,000 تومان",
            "edit_layer": "price_text",
            "editable_layer_key": "price_card",
            "layer_patch": {"price": "190,000 تومان"},
        },
    )
    assert edit_r.status_code == 200, edit_r.text
    ep = edit_r.json()
    assert ep["status"] == "producing"
    assert ep["waiting_reason"] is None
    # New editable layer revision persisted
    price_layers = [ly for ly in ep["editable_layers"] if ly["layer_key"] == "price_card"]
    assert len(price_layers) == 2
    assert price_layers[-1]["content"]["price"] == "190,000 تومان"
    # New edit shot uses code engine (0 generative takes, 0 requested_seconds)
    latest_shot = ep["shots"][-1]
    assert latest_shot["engine"] == "motion_code"
    assert latest_shot["max_generative_takes"] == 0
    assert ep["metering"]["actual_attempts"]["total_actual_attempts"] == 0
    assert ep["metering"]["video_seconds"]["requested_output_seconds"] == 0.0


# =====================================================================
# TEST 7: Preview -> Final same code_version + independent reviewer in swarm
# =====================================================================
def test_v5_preview_approval_queues_same_code_version_final_and_swarm_reviewer_independence(tmp_path: Path) -> None:
    """Page 7, 10, 11: Preview approval queues Final of exact same code_version; reviewer independent even in swarm."""
    client = _make_client(tmp_path)
    # Explicitly switch collaboration mode to SWARM
    m_resp = client.patch("/api/collaboration-mode", headers=ADMIN_HEADERS, json={"collaboration_mode": "swarm"})
    assert m_resp.status_code == 200

    _register_node(client, id="ag-author", provider="antigravity", role="coder", tier="high", execution_env="cloud", capabilities=["ffmpeg_code", "video_review"])
    _register_node(client, id="ag-reviewer", provider="antigravity", role="verifier", tier="high", execution_env="cloud", capabilities=["video_review"])
    _register_node(client, id="muse-renderer", provider="muse", role="coder", tier="fast", execution_env="cloud", render_slots=1, capabilities=["ffmpeg_code", "render", "video_review"])

    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Animated data visualization", "duration_sec": 10, "quality": "ultra", "generation_budget": "zero"},
    ).json()
    pid = proj["id"]
    plan = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [
                {
                    "seq_index": 1,
                    "title": "Animated Chart",
                    "prompt": "Smooth animated bar chart",
                    "start_sec": 0,
                    "end_sec": 10,
                    "engine": "motion_code",
                    "quality_tier": "ultra",
                    "render_stage": "preview",
                }
            ],
        },
    ).json()
    shot_id = plan["shots"][0]["id"]
    task_id = plan["shots"][0]["task_id"]

    # Ultra tier requires multi-concept submission + selection before code authoring
    c_sub = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "ag-author",
            "action": "submit_concepts",
            "concept_options": [
                {"id": "concept-a", "title": "Minimal Dark Chart"},
                {"id": "concept-b", "title": "Editorial Light Chart"},
            ],
        },
    )
    assert c_sub.status_code == 200, c_sub.text
    c_sel = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "ag-author", "action": "select_concept", "selected_concept_id": "concept-a"},
    )
    assert c_sel.status_code == 200, c_sel.text

    # ag-author submits preview code bundle v1
    bundle = _upload_complete_asset(client, pid, "chart_v1.zip", "render_bundle", FAKE_ZIP_BYTES)
    sub = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={
            "agent_id": "ag-author",
            "action": "submit_code_bundle",
            "render_bundle_asset_id": bundle["id"],
            "render_stage": "preview",
        },
    )
    assert sub.status_code == 200, sub.text
    assert sub.json()["shot"]["code_version"] == 1
    assert sub.json()["shot"]["render_stage"] == "preview"

    # muse-renderer claims render and delivers preview MP4 v1
    nxt = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-renderer"}).json()
    assert nxt["actionable"] is True and nxt["tasks"][0]["id"] == task_id

    prev_mp4 = _upload_complete_asset(client, pid, "chart_preview.mp4", "video", FAKE_MP4_BYTES)
    client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-renderer", "action": "deliver_asset", "asset_id": prev_mp4["id"], "render_stage": "preview"},
    )

    # Even in SWARM mode, author (ag-author) and renderer (muse-renderer) CANNOT review their own shot!
    for bad_rev in ("ag-author", "muse-renderer"):
        bad_v = client.post(
            f"/api/tasks/{task_id}/verify",
            headers=ADMIN_HEADERS,
            json={
                "verifier_id": bad_rev,
                "verdict": "approve",
                "asset_version": 1,
                "rubric_scores": {"story": 19, "continuity": 19, "physics": 19, "text_ui": 19, "audio": 19},
                "technical_ok": True,
            },
        )
        assert bad_v.status_code == 400, f"Expected self-review blocked for {bad_rev}: {bad_v.text}"

    # Independent Gemini reviewer (ag-reviewer) approves PREVIEW -> auto-queues FINAL of EXACT SAME code_version=1!
    ok_prev = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-reviewer",
            "verdict": "approve",
            "asset_version": 1,
            "rubric_scores": {"story": 18, "continuity": 18, "physics": 18, "text_ui": 19},
            "technical_ok": True,
        },
    )
    assert ok_prev.status_code == 200, ok_prev.text

    st_mid = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    shot_mid = st_mid["project"]["shots"][0]
    assert shot_mid["render_stage"] == "final"
    assert shot_mid["code_version"] == 1
    assert shot_mid["phase"] == "waiting_for_renderer"

    # muse-renderer claims FINAL render of code_version=1 and delivers final MP4 v2
    nxt_fin = client.get("/api/next", headers=ADMIN_HEADERS, params={"agent_id": "muse-renderer"}).json()
    assert nxt_fin["actionable"] is True and nxt_fin["tasks"][0]["kind"] == "video_render"
    assert nxt_fin["tasks"][0]["cinema_meta"]["render_stage"] == "final"
    assert nxt_fin["tasks"][0]["cinema_meta"]["code_version"] == 1

    fin_mp4 = _upload_complete_asset(client, pid, "chart_final.mp4", "video", FAKE_MP4_BYTES)
    client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-renderer", "action": "deliver_asset", "asset_id": fin_mp4["id"], "render_stage": "final"},
    )
    ok_fin = client.post(
        f"/api/tasks/{task_id}/verify",
        headers=ADMIN_HEADERS,
        json={
            "verifier_id": "ag-reviewer",
            "verdict": "approve",
            "asset_version": 2,
            "rubric_scores": {"story": 19, "continuity": 19, "physics": 19, "text_ui": 19},
            "technical_ok": True,
        },
    )
    assert ok_fin.status_code == 200, ok_fin.text
    st_done = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    assert st_done["project"]["status"] == "done"
    assert st_done["project"]["final_asset_id"] == fin_mp4["id"]


# =====================================================================
# TEST 8: Project isolation, owner-only elevation, MCP & snapshot hygiene
# =====================================================================
def test_v5_project_isolation_owner_elevation_mcp_and_snapshot_hygiene(tmp_path: Path) -> None:
    """Page 3, 8, 14, 15: Project isolation (even same owner), scoped MCP budget cap, zero leaks in /api/state."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-iso",
        provider="muse",
        role="coder",
        execution_env="cloud",
        video_control_mode="controlled",
        video_slots=1,
        capabilities=["video_gen"],
    )

    # Create scoped MCP token capped at economy
    tok_resp = client.post(
        "/api/cinema/tokens",
        headers=ADMIN_HEADERS,
        json={"owner_id": "client-alpha", "label": "Alpha Scoped", "max_generation_budget": "economy"},
    )
    assert tok_resp.status_code == 200, tok_resp.text
    scoped_token = tok_resp.json()["token"]
    scoped_headers = {"X-Swarm-Token": scoped_token}

    # Scoped token CANNOT elevate generation_budget above economy via MCP!
    mcp_elev = _mcp(
        client,
        scoped_token,
        "tools/call",
        {
            "name": "video_generate",
            "arguments": {
                "prompt": "Attempt unauthorized cinematic budget",
                "duration_sec": 15,
                "quality": "ultra",
                "generation_budget": "cinematic",
            },
        },
    )
    assert "error" in mcp_elev or mcp_elev.get("result", {}).get("isError") is True

    # Scoped token CANNOT call owner-only account budget endpoint!
    ab_denied = client.put(
        "/api/cinema/accounts/default/budget",
        headers=scoped_headers,
        json={"max_attempts": 100},
    )
    assert ab_denied.status_code in (401, 403)

    # Scoped token CAN create economy project via MCP
    mcp_ok = _mcp(
        client,
        scoped_token,
        "tools/call",
        {
            "name": "video_generate",
            "arguments": {
                "prompt": "Alpha Project One",
                "duration_sec": 10,
                "quality": "pro",
                "generation_budget": "economy",
                "idempotency_key": "alpha-idem-1",
            },
        },
    )
    assert "result" in mcp_ok and not mcp_ok["result"].get("isError"), mcp_ok
    p1_data = json.loads(mcp_ok["result"]["content"][0]["text"])
    p1_id = p1_data["id"]

    # Idempotency check: repeating same key returns same project ID
    mcp_dup = _mcp(
        client,
        scoped_token,
        "tools/call",
        {
            "name": "video_generate",
            "arguments": {
                "prompt": "Alpha Project One",
                "duration_sec": 10,
                "quality": "pro",
                "generation_budget": "economy",
                "idempotency_key": "alpha-idem-1",
            },
        },
    )
    p1_dup = json.loads(mcp_dup["result"]["content"][0]["text"])
    assert p1_dup["id"] == p1_id

    # Project Isolation (EVEN SAME OWNER!): upload asset into P1, try referencing it inside P2 -> BLOCKED!
    p1_asset = _upload_complete_asset(client, p1_id, "p1_secret.mp4", "video", FAKE_MP4_BYTES, headers=scoped_headers)
    p2_bad = client.post(
        "/api/cinema/generate",
        headers=scoped_headers,
        json={
            "prompt": "Alpha Project Two stealing P1 asset",
            "duration_sec": 10,
            "generation_budget": "economy",
            "reference_asset_ids": [p1_asset["id"]],
        },
    )
    assert p2_bad.status_code == 403, p2_bad.text
    assert "isolation" in p2_bad.text.lower()

    # Project archive search returns ONLY that project's assets
    arch = client.get(f"/api/cinema/projects/{p1_id}/archive", headers=scoped_headers)
    assert arch.status_code == 200, arch.text
    arch_items = arch.json()
    assert isinstance(arch_items, list) and any(a["id"] == p1_asset["id"] for a in arch_items)

    # Broadcast / /api/state hygiene: reserve take (minting permit_token), verify /api/state leaks ZERO secrets/paths
    plan1 = client.post(
        f"/api/cinema/projects/{p1_id}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [{"seq_index": 1, "title": "Take", "prompt": "Test", "start_sec": 0, "end_sec": 10, "engine": "muse_cinema"}],
        },
    ).json()
    res_p = client.post(
        f"/api/cinema/shots/{plan1['shots'][0]['id']}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-iso", "action": "reserve_take_attempt", "requested_seconds": 10.0},
    ).json()
    secret_permit = res_p["permit_token"]

    snap_text = json.dumps(client.get("/api/state", headers=ADMIN_HEADERS).json())
    assert secret_permit not in snap_text
    assert "permit_token" not in snap_text
    assert "download_ticket" not in snap_text
    assert "storage_path" not in snap_text


# =====================================================================
# TEST 9: Disconnect -> uncertain, Usage Observations, SSH Gate & Probe
# =====================================================================
def test_v5_disconnect_uncertain_usage_observations_gate_and_probe(tmp_path: Path) -> None:
    """Page 5, 6, 9, 15: Disconnect preserves reservation as uncertain; usage delta Unknown on concurrent/stale; gate & probe."""
    client = _make_client(tmp_path)
    _register_node(
        client,
        id="muse-drop",
        provider="muse",
        role="coder",
        execution_env="cloud",
        account_tag="acct-drop",
        video_control_mode="controlled",
        video_slots=1,
        capabilities=["video_gen"],
    )
    proj = client.post(
        "/api/cinema/generate",
        headers=ADMIN_HEADERS,
        json={"prompt": "Drop test", "duration_sec": 10, "generation_budget": "balanced", "account_tag": "acct-drop"},
    ).json()
    pid = proj["id"]
    plan = client.post(
        f"/api/cinema/projects/{pid}/plan",
        headers=ADMIN_HEADERS,
        json={
            "created_by": "coordinator",
            "include_assembly": False,
            "shots": [{"seq_index": 1, "title": "Drop Shot", "prompt": "Drop", "start_sec": 0, "end_sec": 10, "engine": "muse_cinema"}],
        },
    ).json()
    shot_id = plan["shots"][0]["id"]

    # Reserve + consume permit (in-flight dispatch)
    r_res = client.post(
        f"/api/cinema/shots/{shot_id}/action",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-drop", "action": "reserve_take_attempt", "requested_seconds": 10.0},
    ).json()
    att_id = r_res["take_attempt_id"]
    client.post(
        f"/api/cinema/attempts/{att_id}/consume-permit",
        headers=ADMIN_HEADERS,
        json={"agent_id": "muse-drop", "permit_token": r_res["permit_token"]},
    )

    # Node disconnects (deregister or quota_exhausted triggers _release_node_leases) -> attempt becomes 'uncertain' (NOT released!)
    client.post("/api/nodes/muse-drop/quota_exhausted", headers=ADMIN_HEADERS, json={"reason": "disconnect_sim"})
    st = client.get(f"/api/cinema/projects/{pid}", headers=ADMIN_HEADERS).json()
    assert st["project"]["take_attempts"][0]["status"] == "uncertain"
    assert st["remaining_budget"]["uncertain_halt"] is True
    assert st["remaining_budget"]["project_cap"]["used_attempts"] == 1

    # Usage observations (before -> after clean vs concurrent vs counter_updated=False)
    o_before = client.post(
        "/api/cinema/usage-observations",
        headers=ADMIN_HEADERS,
        json={"account_tag": "acct-drop", "project_id": pid, "phase": "before", "indicator_value": 10.0, "indicator_unit": "credits"},
    )
    assert o_before.status_code == 200, o_before.text
    o_after_clean = client.post(
        "/api/cinema/usage-observations",
        headers=ADMIN_HEADERS,
        json={
            "account_tag": "acct-drop",
            "project_id": pid,
            "phase": "after",
            "indicator_value": 12.0,
            "indicator_unit": "credits",
            "concurrent_usage_detected": False,
            "counter_updated": True,
        },
    )
    assert o_after_clean.status_code == 200
    assert o_after_clean.json()["attributed_delta"] == 2.0

    o_after_conc = client.post(
        "/api/cinema/usage-observations",
        headers=ADMIN_HEADERS,
        json={
            "account_tag": "acct-drop",
            "project_id": pid,
            "phase": "after",
            "indicator_value": 20.0,
            "indicator_unit": "credits",
            "concurrent_usage_detected": True,
            "counter_updated": True,
        },
    )
    assert o_after_conc.status_code == 200
    assert o_after_conc.json()["attributed_delta"] is None

    o_after_stale = client.post(
        "/api/cinema/usage-observations",
        headers=ADMIN_HEADERS,
        json={
            "account_tag": "acct-drop",
            "project_id": pid,
            "phase": "after",
            "indicator_value": 20.0,
            "indicator_unit": "credits",
            "concurrent_usage_detected": False,
            "counter_updated": False,
        },
    )
    assert o_after_stale.status_code == 200
    assert o_after_stale.json()["attributed_delta"] is None

    # SSH gate v5 allowlist routing checks (in-memory requester)
    calls: list[tuple[str, str, Any]] = []

    def _fake_req(method: str, path: str, payload: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        calls.append((method, path, payload))
        return {"ok": True}

    execute_gate(
        ["register", "--id", "muse-g", "--provider", "muse", "--video-control-mode", "chat_only", "--chat-policy", "strict"],
        requester=_fake_req,
    )
    assert calls[-1][2]["video_control_mode"] == "chat_only"
    assert calls[-1][2]["chat_policy"] == "strict"

    execute_gate(
        ["cinema-consume-permit", "--attempt", "take-1", "--agent", "muse-g", "--permit", "prm_abc", "--job-id", "j1"],
        requester=_fake_req,
    )
    assert calls[-1][0] == "POST" and "/api/cinema/attempts/take-1/consume-permit" in calls[-1][1]

    execute_gate(
        ["cinema-account-budget", "--account", "acct-1", "--stdin-json"],
        stdin_text=json.dumps({"max_attempts": 2, "window_seconds": 86400}),
        requester=_fake_req,
    )
    assert calls[-1][0] == "PUT" and "/api/cinema/accounts/acct-1/budget" in calls[-1][1]

    execute_gate(
        ["cinema-archive", "--project", pid, "--kind", "video"],
        requester=_fake_req,
    )
    assert calls[-1][0] == "GET" and f"/api/cinema/projects/{pid}/archive?kind=video" == calls[-1][1]

    # muse_media.py v5 probe runs without invoking any external video generator
    probe = muse_media.probe_local_capabilities()
    for key in ("ffmpeg_ok", "ffprobe_ok", "audio_sample_ok", "persian_font_ok", "browser_ok", "webgl_ok", "free_disk_mb", "animation_tools"):
        assert key in probe
