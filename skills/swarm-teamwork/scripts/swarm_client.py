#!/usr/bin/env python3
"""Zero-dependency stdlib client for Cloud Swarm Hub over Locked SSH-RPC (Password or Key) or HTTP."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def build_ssh_command_and_env(
    target: str,
    remote_cmd: str,
    key: str | None = None,
    password: str | None = None,
    port: int = 22,
    askpass_script: Path | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Build OpenSSH argv + env supporting zero-dependency password auth via SSH_ASKPASS."""
    cmd = [
        "ssh",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=12",
        "-o",
        "ServerAliveInterval=20",
        "-o",
        "ServerAliveCountMax=3",
        "-p",
        str(port),
    ]
    env = os.environ.copy()

    if password and not key:
        cmd.extend(
            [
                "-o",
                "BatchMode=no",
                "-o",
                "PubkeyAuthentication=no",
                "-o",
                "PreferredAuthentications=password",
                "-o",
                "NumberOfPasswordPrompts=1",
            ]
        )
        if askpass_script is not None:
            env["SSH_ASKPASS"] = str(askpass_script)
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env.setdefault("DISPLAY", "none")
            env["_SWARM_ASKPASS_SECRET"] = password
    else:
        cmd.extend(["-o", "BatchMode=yes"])
        if key:
            cmd.extend(["-i", key])

    cmd.extend([target, remote_cmd])
    return cmd, env


def _write_askpass(tmp_dir: Path) -> Path:
    script = tmp_dir / "askpass.sh"
    script.write_text("#!/bin/sh\nprintf '%s\\n' \"$_SWARM_ASKPASS_SECRET\"\n", encoding="utf-8")
    script.chmod(0o700)
    return script


def call_ssh(
    gate_args: list[str],
    target: str,
    key: str | None = None,
    password: str | None = None,
    port: int = 22,
    stdin_payload: dict[str, Any] | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    remote_cmd = " ".join(shlex.quote(a) for a in gate_args)
    stdin_str = json.dumps(stdin_payload, ensure_ascii=False) if stdin_payload is not None else None

    with tempfile.TemporaryDirectory(prefix="swarm_ssh_") as td:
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
            input=stdin_str,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            start_new_session=bool(password and not key),
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"SSH-RPC failed (rc={proc.returncode}): {detail}")
    out = proc.stdout.strip()
    return json.loads(out) if out else {}


def call_http(
    method: str,
    path: str,
    hub_url: str,
    token: str,
    body: dict[str, Any] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    url = hub_url.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-Swarm-Token": token, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {err}") from exc


class SwarmClient:
    """Unified client auto-selecting Locked SSH-RPC (password or key) or HTTP mode."""

    def __init__(
        self,
        ssh_target: str | None = None,
        ssh_key: str | None = None,
        ssh_password: str | None = None,
        ssh_port: int | None = None,
        hub_url: str | None = None,
        token: str | None = None,
    ) -> None:
        self.ssh_target = ssh_target or os.environ.get("SWARM_SSH_TARGET", "").strip() or None
        self.ssh_key = ssh_key or os.environ.get("SWARM_SSH_KEY", "").strip() or None
        self.ssh_password = ssh_password or os.environ.get("SWARM_SSH_PASSWORD", "").strip() or None
        self.ssh_port = int(ssh_port or os.environ.get("SWARM_SSH_PORT", "22"))
        self.hub_url = hub_url or os.environ.get("SWARM_HUB_URL", "").strip() or None
        self.token = token or os.environ.get("SWARM_API_TOKEN", "dev-swarm-token").strip()
        if not self.ssh_target and not self.hub_url:
            raise ValueError("Configure either SWARM_SSH_TARGET (--ssh) or SWARM_HUB_URL (--hub-url).")

    def invoke(
        self,
        gate_args: list[str],
        http_method: str,
        http_path: str,
        body: dict[str, Any] | None = None,
        timeout: float = 90.0,
    ) -> dict[str, Any]:
        if self.ssh_target:
            return call_ssh(
                gate_args=gate_args,
                target=self.ssh_target,
                key=self.ssh_key,
                password=self.ssh_password,
                port=self.ssh_port,
                stdin_payload=body,
                timeout=timeout,
            )
        assert self.hub_url is not None
        return call_http(
            method=http_method,
            path=http_path,
            hub_url=self.hub_url,
            token=self.token,
            body=body,
            timeout=timeout,
        )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Cloud Swarm Hub Agent Client (SSH-RPC Password/Key or HTTP)")
    p.add_argument("--ssh", default=None, help="SSH target, e.g. swarm@203.0.113.10")
    p.add_argument("--password", default=None, help="SSH password for locked swarm user (or SWARM_SSH_PASSWORD env)")
    p.add_argument("--key", default=None, help="Optional path to SSH private key (or SWARM_SSH_KEY env)")
    p.add_argument("--port", type=int, default=None, help="SSH port (default 22)")
    p.add_argument("--hub-url", default=None, help="HTTP Hub URL (fallback if --ssh omitted)")
    p.add_argument("--token", default=None, help="SWARM_API_TOKEN for HTTP mode")

    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    sub.add_parser("state")
    sub.add_parser("workspace")

    r = sub.add_parser("register")
    r.add_argument("--id", required=True)
    r.add_argument("--name", default=None)
    r.add_argument("--provider", default="antigravity")
    r.add_argument("--tier", default="high")
    r.add_argument("--role", default="auto")
    r.add_argument("--transport", default=None)
    r.add_argument("--max-slots", type=int, default=1)

    n = sub.add_parser("next")
    n.add_argument("--agent", required=True)
    n.add_argument("--mode", default="auto")
    n.add_argument("--include-workspace", action="store_true")

    hb = sub.add_parser("heartbeat")
    hb.add_argument("--agent", required=True)
    hb.add_argument("--status", default=None)

    gc = sub.add_parser("goal-create")
    gc.add_argument("--title", required=True)
    gc.add_argument("--description", required=True)
    gc.add_argument("--repo-url", default=None)

    gu = sub.add_parser("goal-update")
    gu.add_argument("--id", required=True)
    gu.add_argument("--status", required=True, choices=["active", "completed", "paused"])

    tc = sub.add_parser("tasks-create")
    tc.add_argument("--file", default=None, help="JSON file (reads stdin if omitted)")

    tu = sub.add_parser("task-update")
    tu.add_argument("--id", required=True)
    tu.add_argument("--status", default=None)
    tu.add_argument("--branch", default=None)
    tu.add_argument("--summary", default=None)
    tu.add_argument("--feedback", default=None)

    sb = sub.add_parser("submit-bundle")
    sb.add_argument("--file", default=None, help="JSON file (reads stdin if omitted)")

    pm = sub.add_parser("post")
    pm.add_argument("--sender", required=True)
    pm.add_argument("--to", default=None)
    pm.add_argument("--kind", default="chat")
    pm.add_argument("--message", required=True)

    bd = sub.add_parser("board")
    bd.add_argument("--limit", type=int, default=50)

    sw = sub.add_parser("swap")
    sw.add_argument("--node-a", required=True)
    sw.add_argument("--node-b", default=None)
    sw.add_argument("--role", default=None)

    pol = sub.add_parser("policy")
    pol.add_argument("--set", required=True, choices=["save_ag", "balanced", "all_hands"])

    qe = sub.add_parser("quota-exhausted")
    qe.add_argument("--agent", required=True)
    qe.add_argument("--reason", default="quota_exhausted")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    client = SwarmClient(
        ssh_target=args.ssh,
        ssh_key=args.key,
        ssh_password=args.password,
        ssh_port=args.port,
        hub_url=args.hub_url,
        token=args.token,
    )

    cmd = args.cmd
    if cmd == "ping":
        res = client.invoke(["ping"], "GET", "/health")
    elif cmd == "state":
        res = client.invoke(["state"], "GET", "/api/state")
    elif cmd == "workspace":
        res = client.invoke(["workspace"], "GET", "/api/workspace/snapshot")
    elif cmd == "register":
        gate = ["register", "--id", args.id, "--provider", args.provider, "--tier", args.tier, "--role", args.role, "--max-slots", str(args.max_slots)]
        if args.name:
            gate.extend(["--name", args.name])
        if args.transport:
            gate.extend(["--transport", args.transport])
        body = {
            "id": args.id,
            "name": args.name,
            "provider": args.provider,
            "tier": args.tier,
            "role": args.role,
            "transport": args.transport,
            "max_slots": args.max_slots,
        }
        res = client.invoke(gate, "POST", "/api/nodes/register", body)
    elif cmd == "next":
        gate = ["next", "--agent", args.agent, "--mode", args.mode]
        if args.include_workspace:
            gate.append("--include-workspace")
        qs = urllib.parse.urlencode(
            {"agent_id": args.agent, "mode": args.mode, "include_workspace": "true" if args.include_workspace else "false"}
        )
        res = client.invoke(gate, "GET", f"/api/next?{qs}")
    elif cmd == "heartbeat":
        gate = ["heartbeat", "--agent", args.agent]
        if args.status:
            gate.extend(["--status", args.status])
        res = client.invoke(
            gate,
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/heartbeat",
            {"status": args.status, "extend_lease": True},
        )
    elif cmd == "goal-create":
        gate = ["goal-create", "--title", args.title, "--description", args.description]
        if args.repo_url:
            gate.extend(["--repo-url", args.repo_url])
        res = client.invoke(
            gate,
            "POST",
            "/api/goals",
            {"title": args.title, "description": args.description, "repo_url": args.repo_url},
        )
    elif cmd == "goal-update":
        gate = ["goal-update", "--id", args.id, "--status", args.status]
        res = client.invoke(gate, "PATCH", f"/api/goals/{urllib.parse.quote(args.id)}?status={args.status}")
    elif cmd == "tasks-create":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(["tasks-create"], "POST", "/api/tasks", payload)
    elif cmd == "task-update":
        gate = ["task-update", "--id", args.id]
        body: dict[str, Any] = {}
        if args.status:
            gate.extend(["--status", args.status])
            body["status"] = args.status
        if args.branch:
            gate.extend(["--branch", args.branch])
            body["branch_name"] = args.branch
        if args.summary:
            gate.extend(["--summary", args.summary])
            body["result_summary"] = args.summary
        if args.feedback:
            gate.extend(["--feedback", args.feedback])
            body["feedback"] = args.feedback
        res = client.invoke(gate, "PATCH", f"/api/tasks/{urllib.parse.quote(args.id)}", body)
    elif cmd == "submit-bundle":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(["submit-bundle"], "POST", "/api/submit_bundle", payload, timeout=120.0)
    elif cmd == "post":
        gate = ["post", "--sender", args.sender, "--kind", args.kind, "--message", args.message]
        if args.to:
            gate.extend(["--to", args.to])
        body = {"sender_id": args.sender, "recipient_id": args.to, "kind": args.kind, "content": args.message}
        res = client.invoke(gate, "POST", "/api/messages", body)
    elif cmd == "board":
        res = client.invoke(["board", "--limit", str(args.limit)], "GET", f"/api/messages?limit={args.limit}")
    elif cmd == "swap":
        gate = ["swap", "--node-a", args.node_a]
        if args.node_b:
            gate.extend(["--node-b", args.node_b])
        if args.role:
            gate.extend(["--role", args.role])
        res = client.invoke(gate, "POST", "/api/roles/swap", {"node_a": args.node_a, "node_b": args.node_b, "new_role": args.role})
    elif cmd == "policy":
        res = client.invoke(["policy", "--set", args.set], "PATCH", "/api/policy", {"routing_policy": args.set})
    elif cmd == "quota-exhausted":
        gate = ["quota-exhausted", "--agent", args.agent, "--reason", args.reason]
        res = client.invoke(
            gate,
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/quota_exhausted",
            {"reason": args.reason},
        )
    else:
        raise ValueError(f"Unsupported command: {cmd}")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
