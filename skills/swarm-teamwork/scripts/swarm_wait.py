#!/usr/bin/env python3
"""Zero-token reactive wakeup listener for Antigravity Web (/goal) & Gemini sessions.

Supports Locked SSH-RPC via Password (SWARM_SSH_PASSWORD, zero key attachment needed!),
SSH key (SWARM_SSH_KEY), or HTTP (SWARM_HUB_URL).

Key anti-token-burn guarantee:
- Stays completely silent while waiting (LLM remains asleep = 0 tokens consumed).
- Silently absorbs transient SSH drops (rc=255), NAT timeouts, and brief HTTP hiccups
  with exponential backoff so the agent is NEVER woken up by network blips.
- Exits 0 and prints a clean JSON payload ONLY when actionable work, a @mention,
  a role swap, or quota exhaustion arrives.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from swarm_client import SwarmClient, _write_askpass, build_ssh_command_and_env  # noqa: E402


def _poll_once_ssh(
    agent_id: str,
    target: str,
    key: str | None,
    password: str | None,
    port: int,
    mode: str,
    include_workspace: bool,
    poll_timeout: int,
    window_seconds: int = 240,
) -> dict[str, Any]:
    gate_args = [
        "wait",
        "--agent",
        agent_id,
        "--mode",
        mode,
        "--poll-timeout",
        str(poll_timeout),
        "--max-seconds",
        str(window_seconds),
    ]
    if include_workspace:
        gate_args.append("--include-workspace")

    remote_cmd = " ".join(shlex.quote(a) for a in gate_args)
    with tempfile.TemporaryDirectory(prefix="swarm_wait_") as td:
        askpass = _write_askpass(Path(td)) if (password and not key) else None
        cmd, env = build_ssh_command_and_env(
            target=target,
            remote_cmd=remote_cmd,
            key=key,
            password=password,
            port=port,
            askpass_script=askpass,
        )
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=window_seconds + poll_timeout + 25,
            start_new_session=bool(password and not key),
        )
    if proc.returncode != 0:
        raise ConnectionError(f"ssh exit {proc.returncode}: {proc.stderr.strip()}")
    raw = proc.stdout.strip()
    if not raw:
        return {"actionable": False, "reason": "empty"}
    return json.loads(raw)


def _poll_once_http(
    agent_id: str,
    hub_url: str,
    token: str,
    mode: str,
    include_workspace: bool,
    poll_timeout: int,
) -> dict[str, Any]:
    qs = urllib.parse.urlencode(
        {
            "timeout": poll_timeout,
            "mode": mode,
            "include_workspace": "true" if include_workspace else "false",
        }
    )
    url = f"{hub_url.rstrip('/')}/api/wait/{urllib.parse.quote(agent_id)}?{qs}"
    req = urllib.request.Request(
        url,
        headers={"X-Swarm-Token": token, "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=poll_timeout + 15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _send_ack(agent_id, delivery_id, ssh_target=None, ssh_key=None, ssh_password=None,
              ssh_port=22, hub_url=None, token=None) -> None:
    """Best-effort two-phase delivery ack (never blocks the wakeup)."""
    try:
        client = SwarmClient(
            ssh_target=ssh_target, ssh_key=ssh_key, ssh_password=ssh_password,
            ssh_port=ssh_port, hub_url=hub_url, token=token,
        )
        client.invoke(
            ["ack", "--agent", agent_id, "--delivery", delivery_id],
            "POST", "/api/deliveries/ack",
            {"agent_id": agent_id, "delivery_id": delivery_id},
            timeout=30.0,
        )
    except Exception:
        pass  # v1 hubs without ack support: delivery simply expires/redelivers


def wait_until_actionable(
    agent_id: str,
    ssh_target: str | None = None,
    ssh_key: str | None = None,
    ssh_password: str | None = None,
    ssh_port: int = 22,
    hub_url: str | None = None,
    token: str = "dev-swarm-token",
    mode: str = "auto",
    include_workspace: bool = False,
    poll_timeout: int = 25,
    max_retries_after_error: int = 0,
    sleep_fn=time.sleep,
    poll_fn=None,
    window_seconds: int = 240,
    max_wait: float = 0,
    jitter: bool = False,
    auto_ack: bool = False,
    ack_fn=None,
    clock_fn=time.monotonic,
) -> dict[str, Any]:
    """Loop silently until the Hub returns actionable work or quota_exhausted.

    ``window_seconds`` is the persistent SSH long-poll window passed to the
    remote ``wait`` gate as ``--max-seconds`` (default 240, so 50+ agents do
    ~10x fewer SSH handshakes than 25s reconnects). ``max_wait`` > 0 bounds
    the total wait and returns ``max_wait_reached``. ``jitter`` defaults to
    False so deterministic backoff tests stay exact; ``main()`` enables it.
    """
    backoff = 2.0
    consecutive_errors = 0
    started = clock_fn()

    def _max_wait_reached() -> bool:
        return max_wait > 0 and (clock_fn() - started) >= max_wait

    while True:
        if _max_wait_reached():
            return {"actionable": False, "reason": "max_wait_reached"}
        try:
            if poll_fn is not None:
                payload = poll_fn()
            elif ssh_target:
                payload = _poll_once_ssh(
                    agent_id=agent_id,
                    target=ssh_target,
                    key=ssh_key,
                    password=ssh_password,
                    port=ssh_port,
                    mode=mode,
                    include_workspace=include_workspace,
                    poll_timeout=poll_timeout,
                )
            elif hub_url:
                payload = _poll_once_http(
                    agent_id=agent_id,
                    hub_url=hub_url,
                    token=token,
                    mode=mode,
                    include_workspace=include_workspace,
                    poll_timeout=poll_timeout,
                )
            else:
                raise ValueError("Set SWARM_SSH_TARGET (--ssh) or SWARM_HUB_URL (--hub-url).")

            consecutive_errors = 0
            backoff = 2.0

            if payload.get("actionable") or payload.get("reason") == "quota_exhausted":
                if auto_ack and payload.get("delivery_id"):
                    if ack_fn is not None:
                        ack_fn(payload)
                    else:
                        _send_ack(
                            agent_id, payload["delivery_id"],
                            ssh_target=ssh_target, ssh_key=ssh_key,
                            ssh_password=ssh_password, ssh_port=ssh_port,
                            hub_url=hub_url, token=token,
                        )
                return payload
            if _max_wait_reached():
                return {"actionable": False, "reason": "max_wait_reached"}
        except (ConnectionError, TimeoutError, urllib.error.URLError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            consecutive_errors += 1
            if max_retries_after_error > 0 and consecutive_errors >= max_retries_after_error:
                raise
            if _max_wait_reached():
                return {"actionable": False, "reason": "max_wait_reached"}
            sleep_fn(backoff * random.uniform(0.8, 1.2) if jitter else backoff)
            backoff = min(backoff * 2.0, 30.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-token reactive wakeup listener for Swarm agents.")
    parser.add_argument("--agent", default=os.environ.get("SWARM_AGENT_ID", ""), required=False)
    parser.add_argument("--ssh", default=os.environ.get("SWARM_SSH_TARGET", ""))
    parser.add_argument("--password", default=os.environ.get("SWARM_SSH_PASSWORD", ""))
    parser.add_argument("--key", default=os.environ.get("SWARM_SSH_KEY", ""))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SWARM_SSH_PORT", "22")))
    parser.add_argument("--hub-url", default=os.environ.get("SWARM_HUB_URL", ""))
    parser.add_argument("--token", default=os.environ.get("SWARM_API_TOKEN", "dev-swarm-token"))
    parser.add_argument("--mode", default="auto", choices=["auto", "single", "batch"])
    parser.add_argument("--include-workspace", action="store_true")
    parser.add_argument("--poll-timeout", type=int, default=25)
    parser.add_argument("--window-seconds", type=int, default=240,
                        help="Persistent SSH long-poll window passed as --max-seconds to the wait gate")
    parser.add_argument("--max-wait", type=float, default=0,
                        help="0 = wait forever; otherwise exit 2 with max_wait_reached JSON")
    parser.add_argument("--jitter", action=argparse.BooleanOptionalAction, default=True,
                        help="Jittered exponential backoff on reconnect (default on)")
    parser.add_argument("--auto-ack", action="store_true",
                        help="Ack delivery_id automatically before printing the payload")
    args = parser.parse_args(argv)

    if not args.agent:
        parser.error("Provide --agent or set SWARM_AGENT_ID.")

    payload = wait_until_actionable(
        agent_id=args.agent,
        ssh_target=args.ssh or None,
        ssh_key=args.key or None,
        ssh_password=args.password or None,
        ssh_port=args.port,
        hub_url=args.hub_url or None,
        token=args.token,
        mode=args.mode,
        include_workspace=args.include_workspace,
        poll_timeout=args.poll_timeout,
        window_seconds=args.window_seconds,
        max_wait=args.max_wait,
        jitter=args.jitter,
        auto_ack=args.auto_ack,
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 2 if payload.get("reason") == "max_wait_reached" else 0


if __name__ == "__main__":
    raise SystemExit(main())
