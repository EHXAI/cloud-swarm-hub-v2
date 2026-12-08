"""Wave 1A: dashboard WebSocket reconnect resilience (dashboard/app.js).

Static/behavioural assertions on the client source: the dashboard is a
vanilla browser script with no JS test harness, so these tests pin the
reconnect invariants the fix must keep:

- exactly one live socket and one reconnect timer, stale events ignored
- fast first retry, capped jittered exponential backoff, reset on success
- ping heartbeat + dead-connection watchdog
- online / visibilitychange fast recovery
- 4401 auth close stops retrying; transient errors do not flap status
"""

import re
import shutil
import subprocess
from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "dashboard" / "app.js"
SRC = APP_JS.read_text(encoding="utf-8")


def _const_ms(name):
    m = re.search(rf"const {name} = (\d+);", SRC)
    assert m, f"{name} constant missing"
    return int(m.group(1))


def _block(start_marker, end_marker=None):
    start = SRC.index(start_marker)
    end = SRC.index(end_marker, start) if end_marker else len(SRC)
    return SRC[start:end]


def test_node_syntax_check():
    node = shutil.which("node")
    if not node:
        return  # node --check is also run by the task test command
    proc = subprocess.run(
        [node, "--check", str(APP_JS)], capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr


def test_old_fixed_3s_retry_is_gone():
    assert "setTimeout(connectWebSocket, 3000)" not in SRC


def test_generation_and_identity_guard_ignores_stale_sockets():
    assert "let wsGeneration = 0;" in SRC
    assert "const generation = ++wsGeneration;" in SRC
    assert "generation === wsGeneration && ws === socket" in SRC
    # Every socket handler must consult the guard before acting.
    for handler in ("socket.onopen = () =>", "socket.onmessage = (evt) =>",
                    "socket.onclose = (evt) =>", "socket.onerror = () =>"):
        block = _block(handler, "};")
        assert "isCurrent()" in block, f"{handler} lacks stale-event guard"


def test_intentional_close_detaches_handlers_before_closing():
    block = _block("function discardSocket", "\n  }")
    for handler in ("onopen", "onmessage", "onclose", "onerror"):
        assert f"socket.{handler} = null;" in block
    assert block.index("socket.onclose = null;") < block.index("socket.close()")
    # connectWebSocket discards the previous socket instead of raw-closing it,
    # so the old socket's onclose can never schedule a duplicate reconnect.
    connect = _block("function connectWebSocket", "function reconnectNowIfNeeded")
    assert "discardSocket(ws);" in connect
    assert "ws.close()" not in connect


def test_single_reconnect_timer_invariant():
    schedule = _block("function scheduleReconnect", "\n  }")
    assert "if (wsAuthFailed || reconnectTimer) return;" in schedule
    assert "reconnectTimer = null;" in schedule  # cleared before retry fires


def test_fast_first_retry_then_capped_jittered_backoff():
    first = _const_ms("WS_FIRST_RETRY_MS")
    cap = _const_ms("WS_MAX_RETRY_MS")
    assert 400 <= first <= 600, "first retry must be fast (~400-600ms)"
    assert cap <= 15000, "backoff must be capped at <=15s"
    schedule = _block("function scheduleReconnect", "\n  }")
    assert "WS_FIRST_RETRY_MS * Math.pow(2, reconnectAttempt)" in schedule
    assert "Math.random()" in schedule, "backoff needs jitter"
    assert "Math.min(WS_MAX_RETRY_MS" in schedule, "backoff must be capped"
    assert "reconnectAttempt += 1;" in schedule


def test_backoff_resets_after_successful_open_and_message():
    onopen = _block("socket.onopen = () =>", "};")
    onmessage = _block("socket.onmessage = (evt) =>", "};")
    assert "reconnectAttempt = 0;" in onopen
    assert "reconnectAttempt = 0;" in onmessage


def test_ping_heartbeat_while_open():
    heartbeat = _const_ms("WS_HEARTBEAT_MS")
    assert 10000 <= heartbeat <= 25000
    assert 'socket.send("ping")' in SRC
    assert "setInterval(" in SRC and "WS_HEARTBEAT_MS" in SRC
    # Heartbeat only sends on an open, current socket.
    interval = _block("heartbeatTimer = setInterval", "WS_HEARTBEAT_MS);")
    assert "socket.readyState !== WebSocket.OPEN" in interval
    assert "isCurrent()" in interval


def test_watchdog_forces_reconnect_on_dead_connection():
    watchdog = _const_ms("WS_WATCHDOG_MS")
    # Bounded, and longer than the heartbeat so a pong can arrive in time.
    assert _const_ms("WS_HEARTBEAT_MS") < watchdog <= 60000
    arm = _block("const armWatchdog", "};")
    assert "WS_WATCHDOG_MS" in arm
    assert "discardSocket(socket);" in arm
    assert "scheduleReconnect();" in arm
    # Re-armed by inbound traffic (open + every message incl. pong).
    assert "armWatchdog();" in _block("socket.onopen = () =>", "};")
    assert "armWatchdog();" in _block("socket.onmessage = (evt) =>", "};")
    # Pong frames are consumed, server pings answered.
    onmessage = _block("socket.onmessage = (evt) =>", "};")
    assert 'msg.type === "pong"' in onmessage
    assert 'socket.send("pong")' in onmessage


def test_connecting_socket_cannot_hang_forever():
    timeout = _const_ms("WS_CONNECT_TIMEOUT_MS")
    assert 3000 <= timeout <= 15000
    block = _block("connectTimer = setTimeout", "WS_CONNECT_TIMEOUT_MS);")
    assert "socket.readyState === WebSocket.OPEN" in block
    assert "scheduleReconnect();" in block


def test_online_and_visibility_trigger_immediate_reconnect():
    assert 'window.addEventListener("online", reconnectNowIfNeeded);' in SRC
    assert 'document.addEventListener("visibilitychange"' in SRC
    assert 'document.visibilityState === "visible"' in SRC
    fn = _block("function reconnectNowIfNeeded", "\n  }")
    assert "ws.readyState === WebSocket.OPEN" in fn  # no churn when live
    assert "reconnectAttempt = 0;" in fn  # skip the backoff wait
    assert "connectWebSocket(true);" in fn


def test_4401_auth_close_stops_retrying():
    onclose = _block("socket.onclose = (evt) =>", "};")
    auth = onclose[onclose.index("evt.code === 4401"):]
    assert "wsAuthFailed = true;" in auth
    assert 'setWsStatus(false, "wsInvalid");' in auth
    assert "showAuthModal" in auth
    assert "scheduleReconnect" not in auth.split("return;")[0]
    # Fast-recovery paths must not resurrect an auth-failed connection.
    assert "if (wsAuthFailed || !token) return;" in _block(
        "function reconnectNowIfNeeded", "\n  }"
    )


def test_transient_error_does_not_flap_status_offline():
    onerror = _block("socket.onerror = () =>", "};")
    assert "setWsStatus" not in onerror
    assert "wsOffline" not in onerror
    # Status transitions to reconnecting happen on close, exactly once.
    onclose = _block("socket.onclose = (evt) =>", "};")
    assert 'setWsStatus(false, "wsReconnecting");' in onclose
