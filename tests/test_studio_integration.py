"""Wave 4 end-to-end integration tests for Gemini Studio dashboard, stealth mode, and live fallback."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from hub.config import HubConfig
from hub.main import create_app

TOKEN = "studio-e2e-token"
HEADERS = {"X-Swarm-Token": TOKEN}


def _make_client(tmp_path: Path, dashboard_path: str = "") -> TestClient:
    cfg = HubConfig(
        api_token=TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "studio.db",
        routing_policy="save_ag",
        lease_seconds=1200,
        repo_dir=None,
        worktree_dir=tmp_path / "wt",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
        dashboard_path=dashboard_path,
    )
    return TestClient(create_app(cfg))


def test_dashboard_serves_all_modular_scripts_in_default_and_stealth_modes(tmp_path: Path) -> None:
    # Default mode
    client = _make_client(tmp_path)
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    for asset in ("/static/styles.css", "/static/sse_fallback.js", "/static/gemini_studio.js", "/static/pipeline_studio.js", "/static/app.js"):
        assert asset in html
        r = client.get(asset)
        assert r.status_code == 200 and len(r.text) > 100

    # Stealth mode rewrites every /static/ link cleanly
    stealth = _make_client(tmp_path / "stealth", dashboard_path="secret-studio-xyz")
    sres = stealth.get("/secret-studio-xyz")
    assert sres.status_code == 200
    shtml = sres.text
    for asset in ("styles.css", "sse_fallback.js", "gemini_studio.js", "pipeline_studio.js", "app.js"):
        assert f"/secret-studio-xyz/static/{asset}" in shtml
        assert f'"/static/{asset}"' not in shtml
        r = stealth.get(f"/secret-studio-xyz/static/{asset}")
        assert r.status_code == 200


def test_dashboard_contains_gemini_composer_kanban_palette_and_drawer(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    html = client.get("/").text
    for elem_id in (
        "gemini-composer-bar",
        "studio-composer-form",
        "studio-composer-input",
        "composer-autocomplete",
        "swarm-studio-root",
        "kanban-container",
        "mode-waves",
        "mode-kanban",
        "new-task-modal",
        "new-task-form",
        "task-drawer-backdrop",
        "task-drawer-body",
        "palette-modal",
        "palette-input",
        "palette-results",
        "btn-theme",
        "btn-palette",
        "quick-mentions-bar",
        "msg-filters",
        "toast-stack",
        "mode-engine-banner",
        "teamwork-pipeline-root",
        "high-precision-panel",
        "high-precision-root",
        "aa-model",
        "aa-score",
    ):
        assert f'id="{elem_id}"' in html, f"missing #{elem_id}"


def test_sse_and_delta_state_integration_cycle(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 1. Initial state includes version
    st0 = client.get("/api/state", headers=HEADERS).json()
    assert isinstance(st0.get("version"), int)
    ver0 = st0["version"]

    # 2. Delta check with current version returns unchanged
    st_same = client.get(f"/api/state?since_version={ver0}", headers=HEADERS).json()
    assert st_same["unchanged"] is True
    assert st_same["version"] == ver0

    # 3. Mutation bumps version and returns full state
    client.post(
        "/api/nodes/register",
        headers=HEADERS,
        json={"id": "ag-1", "provider": "antigravity", "tier": "high", "role": "coordinator"},
    )
    st1 = client.get(f"/api/state?since_version={ver0}", headers=HEADERS).json()
    assert "unchanged" not in st1
    assert st1["version"] > ver0
    assert len(st1["nodes"]) == 1

    # 4. SSE fallback returns valid event: snapshot with latest state
    sse_res = client.get(f"/api/events?token={TOKEN}&once=1")
    assert sse_res.status_code == 200
    assert "text/event-stream" in sse_res.headers["content-type"]
    lines = [line for line in sse_res.text.splitlines() if line.startswith("data: ")]
    assert len(lines) == 1
    payload = json.loads(lines[0][6:])
    assert payload["type"] == "snapshot"
    assert payload["version"] == st1["version"]
    assert payload["state"]["nodes"][0]["id"] == "ag-1"


def test_gzip_compresses_dashboard_and_bypasses_sse(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    asset = client.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert asset.status_code == 200
    assert asset.headers.get("content-encoding") == "gzip"

    sse = client.get(
        f"/api/events?token={TOKEN}&once=1",
        headers={"Accept-Encoding": "gzip"},
    )
    assert sse.status_code == 200
    assert sse.headers.get("content-encoding") is None
    assert "text/event-stream" in sse.headers["content-type"]


def test_collaboration_mode_patch_updates_state_and_sse(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    html = client.get("/").text
    for elem_id in (
        "mode-engine-banner",
        "teamwork-pipeline-root",
        "high-precision-panel",
        "high-precision-root",
    ):
        assert f'id="{elem_id}"' in html, f"missing #{elem_id}"
    assert 'data-view-target="high_precision"' in html

    res = client.patch(
        "/api/collaboration-mode",
        headers=HEADERS,
        json={"collaboration_mode": "high_precision"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["collaboration_mode"] == "high_precision"
    assert "swarm_sizing" in res.json()

    state = client.get("/api/state", headers=HEADERS).json()
    assert state["collaboration_mode"] == "high_precision"
    assert state["swarm_sizing"]["collaboration_mode"] == "high_precision"
    assert client.get("/health").json()["collaboration_mode"] == "high_precision"

    sse_res = client.get(f"/api/events?token={TOKEN}&once=1")
    assert sse_res.status_code == 200
    lines = [line for line in sse_res.text.splitlines() if line.startswith("data: ")]
    assert len(lines) == 1
    payload = json.loads(lines[0][6:])
    assert payload["state"]["collaboration_mode"] == "high_precision"
    assert "swarm_sizing" in payload["state"]
