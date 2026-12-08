"""Wave 1B: server WebSocket keepalive + broadcast send timeout (task-1c5f1c72)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import hub.main as main_module
from hub.config import HubConfig
from hub.main import LiveBroker, create_app

TOKEN = "test-token-keepalive"
HEADERS = {"X-Swarm-Token": TOKEN}


def make_client(tmp_path: Path) -> TestClient:
    cfg = HubConfig(
        api_token=TOKEN,
        host="127.0.0.1",
        port=8000,
        db_path=tmp_path / "swarm.db",
        routing_policy="save_ag",
        lease_seconds=1200,
        repo_dir=None,
        worktree_dir=tmp_path / "worktrees",
        base_branch="main",
        auto_push=False,
        git_ssh_command=None,
    )
    return TestClient(create_app(cfg))


def test_ws_rejects_bad_token_with_4401(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect("/ws?token=wrong"):
            pass
    assert excinfo.value.code == 4401


def test_ws_snapshot_ping_pong_and_sync(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    with client.websocket_connect(f"/ws?token={TOKEN}") as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot"
        assert isinstance(first["version"], int)
        assert first["state"]["version"] == first["version"]

        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "pong"
        assert pong["version"] == first["version"]

        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        ws.send_text("sync")
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert "state" in snap


def test_ws_server_ping_then_idle_close(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(main_module, "WS_PING_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(main_module, "WS_MAX_MISSED_PINGS", 2)
    client = make_client(tmp_path)
    with client.websocket_connect(f"/ws?token={TOKEN}") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        # Stay silent: server pings once, then closes the idle client.
        ping = ws.receive_json()
        assert ping["type"] == "ping"
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
        assert excinfo.value.code == 4408


class _HealthyWS:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def send_json(self, message: dict) -> None:
        self.messages.append(message)


class _DeadWS:
    async def send_json(self, message: dict) -> None:
        await asyncio.sleep(30)


class _BrokenWS:
    async def send_json(self, message: dict) -> None:
        raise RuntimeError("connection gone")


def test_broadcast_not_stalled_by_dead_client(monkeypatch) -> None:
    monkeypatch.setattr(main_module, "BROADCAST_SEND_TIMEOUT_SECONDS", 0.05)
    broker = LiveBroker()
    healthy, dead, broken = _HealthyWS(), _DeadWS(), _BrokenWS()
    broker._ws_clients.update({healthy, dead, broken})  # type: ignore[arg-type]

    start = time.monotonic()
    asyncio.run(broker.broadcast("state", {"x": 1}))
    elapsed = time.monotonic() - start

    assert elapsed < 2.0
    assert healthy.messages and healthy.messages[0]["type"] == "state"
    assert healthy in broker._ws_clients
    assert dead not in broker._ws_clients
    assert broken not in broker._ws_clients


def test_sse_events_once_and_auth(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert client.get("/api/events?once=true").status_code == 401
    resp = client.get(f"/api/events?once=true&token={TOKEN}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "event: snapshot" in resp.text
    assert '"type": "snapshot"' in resp.text


def test_state_since_version_unchanged(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    state = client.get("/api/state", headers=HEADERS).json()
    assert isinstance(state["version"], int)
    again = client.get(
        f"/api/state?since_version={state['version']}", headers=HEADERS
    ).json()
    assert again == {"unchanged": True, "version": state["version"]}
