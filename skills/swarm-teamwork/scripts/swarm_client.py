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
    p.add_argument("--key", dest="ssh_key", default=None, help="Optional path to SSH private key (or SWARM_SSH_KEY env)")
    p.add_argument("--port", type=int, default=None, help="SSH port (default 22)")
    p.add_argument("--hub-url", default=None, help="HTTP Hub URL (fallback if --ssh omitted)")
    p.add_argument("--token", default=None, help="SWARM_API_TOKEN for HTTP mode")

    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    sub.add_parser("state")
    sub.add_parser("workspace")

    r = sub.add_parser("register")
    r.add_argument("--id", default="auto", help="Agent ID, or auto (default) for unlimited zero-numbering scaling")
    r.add_argument("--name", default=None)
    r.add_argument("--provider", default="antigravity")
    r.add_argument("--tier", default="high")
    r.add_argument("--role", default="auto")
    r.add_argument("--transport", default=None)
    r.add_argument("--max-slots", type=int, default=1)
    r.add_argument("--capabilities", default=None, help="Comma-separated capability list")
    r.add_argument("--tags", default=None, help="Comma-separated tag list")
    r.add_argument("--model", default=None, help="Model name (e.g. neon, hydrogen, muse)")
    r.add_argument("--verifier-score", type=int, default=None, help="Weighted verifier score 1..20")
    r.add_argument("--account-tag", default=None, help="Shared account tag for video_slots & account budget")
    r.add_argument("--video-slots", type=int, default=None, help="Generative video slots (default 1)")
    r.add_argument("--render-slots", type=int, default=None, help="Cloud render slots (default 1)")
    r.add_argument("--execution-env", default=None, choices=["cloud", "local"])
    r.add_argument("--video-control-mode", default=None, choices=["controlled", "chat_only", "none"])
    r.add_argument("--chat-policy", default=None, choices=["strict", "owner_approved_chat"])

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
    gc.add_argument("--domain", default=None, choices=["code", "cinema"])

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
    tu.add_argument("--required-score", type=int, default=None)
    tu.add_argument("--min-passes", type=int, default=None)
    tu.add_argument("--tie-break", default=None, choices=["done", "failed"])
    tu.add_argument("--coordinator", default=None)
    tu.add_argument("--criteria", default=None)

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

    # --- v2 subcommands ---
    ack = sub.add_parser("ack")
    ack.add_argument("--agent", required=True)
    ack.add_argument("--delivery", "--delivery-id", dest="delivery", required=True)

    dereg = sub.add_parser("deregister")
    dereg.add_argument("--agent", required=True)

    drain = sub.add_parser("drain")
    drain.add_argument("--agent", required=True)

    bget = sub.add_parser("bundle-get")
    bget.add_argument("--id", required=True)

    bapply = sub.add_parser("bundle-apply")
    bapply.add_argument("--id", required=True)
    bapply.add_argument("--dir", default=".")

    ctx_set = sub.add_parser("context-set")
    ctx_set.add_argument("--key", dest="context_key", required=True)
    ctx_set.add_argument("--value", default=None, help="Omit to read the value from stdin")
    ctx_set.add_argument("--sender", default="coordinator")

    ctx_get = sub.add_parser("context-get")
    ctx_get.add_argument("--key", dest="context_key", required=True)

    sub.add_parser("context-list")

    ctx_del = sub.add_parser("context-delete")
    ctx_del.add_argument("--key", dest="context_key", required=True)

    cancel = sub.add_parser("task-cancel")
    cancel.add_argument("--id", required=True)

    sub.add_parser("metrics")

    mode_p = sub.add_parser("mode")
    mode_p.add_argument("--set", required=True, choices=["swarm", "teamwork", "high_precision"])

    nu = sub.add_parser("node-update")
    nu.add_argument("--agent", required=True)
    nu.add_argument("--model", default=None)
    nu.add_argument("--verifier-score", type=int, default=None)
    nu.add_argument("--role", default=None, choices=["coordinator", "coder", "verifier"])
    nu.add_argument("--tier", default=None, choices=["high", "medium", "fast"])
    nu.add_argument("--max-slots", type=int, default=None)
    nu.add_argument("--account-tag", default=None)
    nu.add_argument("--video-slots", type=int, default=None)
    nu.add_argument("--render-slots", type=int, default=None)
    nu.add_argument("--execution-env", default=None, choices=["cloud", "local"])
    nu.add_argument("--video-control-mode", default=None, choices=["controlled", "chat_only", "none"])
    nu.add_argument("--chat-policy", default=None, choices=["strict", "owner_approved_chat"])
    nu.add_argument("--capabilities", default=None)

    tv = sub.add_parser("task-verify")
    tv.add_argument("--id", required=True)
    tv.add_argument("--verifier", required=True)
    tv.add_argument("--verdict", required=True, choices=["approve", "approve_with_nits", "reject"])
    tv.add_argument("--notes", default=None)
    tv.add_argument("--severity", default=None, choices=["none", "nit", "blocker"])
    tv.add_argument("--tests-passed", default=None, choices=["true", "false"])
    tv.add_argument("--syntax-ok", default=None, choices=["true", "false"])
    tv.add_argument("--checklist-json", default=None)
    tv.add_argument("--asset-version", type=int, default=None)
    tv.add_argument("--take-attempt-id", default=None)
    tv.add_argument("--rubric-json", default=None)
    tv.add_argument("--technical-ok", default=None, choices=["true", "false"])
    tv.add_argument("--critical-defect", default=None, choices=["true", "false"])
    tv.add_argument("--fix-recipe-json", default=None)
    tv.add_argument("--replay-only", action="store_true")

    # --- Cinema Architecture v5 subcommands ---
    np = sub.add_parser("node-probe")
    np.add_argument("--agent", required=True)
    np.add_argument("--file", default=None, help="JSON probe report file (reads stdin if omitted)")

    vc = sub.add_parser("video-cooldown")
    vc.add_argument("--agent", required=True)
    vc.add_argument("--seconds", type=int, default=1800)
    vc.add_argument("--reason", default="video_quota_exhausted")

    cp = sub.add_parser("cinema-plan")
    cp.add_argument("--project", required=True)
    cp.add_argument("--file", default=None, help="Storyboard plan JSON file (reads stdin if omitted)")

    ca = sub.add_parser("cinema-shot-action")
    ca.add_argument("--shot", required=True)
    ca.add_argument("--file", default=None, help="Shot action JSON file (reads stdin if omitted)")

    cs = sub.add_parser("cinema-status")
    cs.add_argument("--project", default=None)

    cg = sub.add_parser("cinema-generate")
    cg.add_argument("--file", default=None)
    cg.add_argument("--prompt", default=None)
    cg.add_argument("--duration", type=float, default=15.0)
    cg.add_argument("--aspect-ratio", default="16:9")
    cg.add_argument("--tier", "--quality", dest="tier", default="pro", choices=["standard", "pro", "ultra"])
    cg.add_argument("--budget", default="economy", choices=["zero", "economy", "balanced", "cinematic"])
    cg.add_argument("--account-tag", default=None)

    ce = sub.add_parser("cinema-edit")
    ce.add_argument("--file", default=None, help="Edit request JSON file (reads stdin if omitted)")

    cc = sub.add_parser("cinema-cancel")
    cc.add_argument("--project", required=True)

    cperm = sub.add_parser("cinema-consume-permit")
    cperm.add_argument("--attempt", required=True)
    cperm.add_argument("--agent", required=True)
    cperm.add_argument("--permit", required=True)
    cperm.add_argument("--job-id", default=None)

    crec = sub.add_parser("cinema-reconcile")
    crec.add_argument("--attempt", required=True)
    crec.add_argument("--file", default=None)

    cul = sub.add_parser("cinema-usage-log")
    cul.add_argument("--file", default=None)

    cab = sub.add_parser("cinema-account-budget")
    cab.add_argument("--account", required=True)
    cab.add_argument("--file", default=None)
    cab.add_argument("--stdin-json", action="store_true")

    cpp = sub.add_parser("cinema-project-policy")
    cpp.add_argument("--project", required=True)
    cpp.add_argument("--file", default=None)

    carc = sub.add_parser("cinema-archive")
    carc.add_argument("--project", required=True)
    carc.add_argument("--kind", default=None)

    mi = sub.add_parser("media-info")
    mi.add_argument("--asset-id", required=True)

    return p


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _validate_bundle_rel_path(path: str) -> str:
    """Reject traversal / absolute / .git paths before any bundle file is written."""
    if "\x00" in path:
        raise ValueError(f"Invalid null byte in path: {path!r}")
    raw = path.strip().replace("\\", "/")
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError(f"Absolute paths are forbidden: {path!r}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError(f"Empty path is forbidden: {path!r}")
    if any(part == ".." for part in parts):
        raise ValueError(f"Path traversal ('..') is forbidden: {path!r}")
    if parts[0] == ".git":
        raise ValueError(f"Modifying '.git' is forbidden: {path!r}")
    return "/".join(parts)


def apply_bundle_files(bundle: dict[str, Any], target_dir: Path) -> dict[str, Any]:
    """Write/delete bundle files under target_dir, validating every path first."""
    files = bundle.get("files") or []
    validated = [(_validate_bundle_rel_path(str(f.get("path", ""))), f) for f in files]
    root = Path(target_dir)
    root.mkdir(parents=True, exist_ok=True)
    applied: list[str] = []
    for rel, item in validated:
        dest = root / rel
        if item.get("action") == "delete":
            if dest.exists():
                dest.unlink()
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(str(item.get("content", "")), encoding="utf-8")
        applied.append(rel)
    return {"applied": True, "bundle_id": bundle.get("id"), "dir": str(root), "files": applied}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    client = SwarmClient(
        ssh_target=args.ssh,
        ssh_key=args.ssh_key,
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
        if args.capabilities:
            gate.extend(["--capabilities", args.capabilities])
        if args.tags:
            gate.extend(["--tags", args.tags])
        if args.model is not None:
            gate.extend(["--model", args.model])
        if args.verifier_score is not None:
            gate.extend(["--verifier-score", str(args.verifier_score)])
        if args.account_tag is not None:
            gate.extend(["--account-tag", args.account_tag])
        if args.video_slots is not None:
            gate.extend(["--video-slots", str(args.video_slots)])
        if args.render_slots is not None:
            gate.extend(["--render-slots", str(args.render_slots)])
        if args.execution_env is not None:
            gate.extend(["--execution-env", args.execution_env])
        if args.video_control_mode is not None:
            gate.extend(["--video-control-mode", args.video_control_mode])
        if args.chat_policy is not None:
            gate.extend(["--chat-policy", args.chat_policy])
        body = {
            "id": args.id,
            "name": args.name,
            "provider": args.provider,
            "tier": args.tier,
            "role": args.role,
            "transport": args.transport,
            "max_slots": args.max_slots,
            "capabilities": _split_csv(args.capabilities),
            "tags": _split_csv(args.tags),
        }
        if args.model is not None:
            body["model_name"] = args.model
        if args.verifier_score is not None:
            body["verifier_score"] = args.verifier_score
        if args.account_tag is not None:
            body["account_tag"] = args.account_tag
        if args.video_slots is not None:
            body["video_slots"] = args.video_slots
        if args.render_slots is not None:
            body["render_slots"] = args.render_slots
        if args.execution_env is not None:
            body["execution_env"] = args.execution_env
        if args.video_control_mode is not None:
            body["video_control_mode"] = args.video_control_mode
        if args.chat_policy is not None:
            body["chat_policy"] = args.chat_policy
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
        body = {"title": args.title, "description": args.description, "repo_url": args.repo_url}
        if args.repo_url:
            gate.extend(["--repo-url", args.repo_url])
        if args.domain is not None:
            gate.extend(["--domain", args.domain])
            body["domain"] = args.domain
        res = client.invoke(gate, "POST", "/api/goals", body)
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
        if args.required_score is not None:
            gate.extend(["--required-score", str(args.required_score)])
            body["required_verify_score"] = args.required_score
        if args.min_passes is not None:
            gate.extend(["--min-passes", str(args.min_passes)])
            body["min_verify_passes"] = args.min_passes
        if args.tie_break is not None:
            gate.extend(["--tie-break", args.tie_break])
            body["tie_break_verdict"] = args.tie_break
        if args.coordinator is not None:
            gate.extend(["--coordinator", args.coordinator])
            body["coordinator_id"] = args.coordinator
        if args.criteria is not None:
            gate.extend(["--criteria", args.criteria])
            body["acceptance_criteria"] = args.criteria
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
    elif cmd == "ack":
        res = client.invoke(
            ["ack", "--agent", args.agent, "--delivery", args.delivery],
            "POST", "/api/deliveries/ack",
            {"agent_id": args.agent, "delivery_id": args.delivery},
        )
    elif cmd == "deregister":
        res = client.invoke(
            ["deregister", "--agent", args.agent],
            "DELETE", f"/api/nodes/{urllib.parse.quote(args.agent)}",
        )
    elif cmd == "drain":
        res = client.invoke(
            ["drain", "--agent", args.agent],
            "POST", f"/api/nodes/{urllib.parse.quote(args.agent)}/drain", {},
        )
    elif cmd == "bundle-get":
        res = client.invoke(
            ["bundle-get", "--id", args.id],
            "GET", f"/api/bundles/{urllib.parse.quote(args.id)}",
        )
    elif cmd == "bundle-apply":
        bundle = client.invoke(
            ["bundle-get", "--id", args.id],
            "GET", f"/api/bundles/{urllib.parse.quote(args.id)}",
        )
        res = apply_bundle_files(bundle, Path(args.dir))
    elif cmd == "context-set":
        value = args.value if args.value is not None else sys.stdin.read().strip()
        res = client.invoke(
            ["context-set", "--key", args.context_key, "--value", value, "--sender", args.sender],
            "PUT", f"/api/context/{urllib.parse.quote(args.context_key)}",
            {"value": value, "updated_by": args.sender},
        )
    elif cmd == "context-get":
        res = client.invoke(
            ["context-get", "--key", args.context_key],
            "GET", f"/api/context/{urllib.parse.quote(args.context_key)}",
        )
    elif cmd == "context-list":
        res = client.invoke(["context-list"], "GET", "/api/context")
    elif cmd == "context-delete":
        res = client.invoke(
            ["context-delete", "--key", args.context_key],
            "DELETE", f"/api/context/{urllib.parse.quote(args.context_key)}",
        )
    elif cmd == "task-cancel":
        res = client.invoke(
            ["task-cancel", "--id", args.id],
            "DELETE", f"/api/tasks/{urllib.parse.quote(args.id)}",
        )
    elif cmd == "metrics":
        res = client.invoke(["metrics"], "GET", "/api/metrics")
    elif cmd == "mode":
        res = client.invoke(
            ["mode", "--set", args.set],
            "PATCH", "/api/collaboration-mode",
            {"collaboration_mode": args.set},
        )
    elif cmd == "node-update":
        gate = ["node-update", "--agent", args.agent]
        body = {}
        if args.model is not None:
            gate.extend(["--model", args.model])
            body["model_name"] = args.model
        if args.verifier_score is not None:
            gate.extend(["--verifier-score", str(args.verifier_score)])
            body["verifier_score"] = args.verifier_score
        if args.role is not None:
            gate.extend(["--role", args.role])
            body["role"] = args.role
        if args.tier is not None:
            gate.extend(["--tier", args.tier])
            body["tier"] = args.tier
        if args.max_slots is not None:
            gate.extend(["--max-slots", str(args.max_slots)])
            body["max_slots"] = args.max_slots
        if args.account_tag is not None:
            gate.extend(["--account-tag", args.account_tag])
            body["account_tag"] = args.account_tag
        if args.video_slots is not None:
            gate.extend(["--video-slots", str(args.video_slots)])
            body["video_slots"] = args.video_slots
        if args.render_slots is not None:
            gate.extend(["--render-slots", str(args.render_slots)])
            body["render_slots"] = args.render_slots
        if args.execution_env is not None:
            gate.extend(["--execution-env", args.execution_env])
            body["execution_env"] = args.execution_env
        if args.video_control_mode is not None:
            gate.extend(["--video-control-mode", args.video_control_mode])
            body["video_control_mode"] = args.video_control_mode
        if args.chat_policy is not None:
            gate.extend(["--chat-policy", args.chat_policy])
            body["chat_policy"] = args.chat_policy
        if args.capabilities is not None:
            gate.extend(["--capabilities", args.capabilities])
            body["capabilities"] = _split_csv(args.capabilities)
        res = client.invoke(
            gate, "PATCH", f"/api/nodes/{urllib.parse.quote(args.agent)}", body
        )
    elif cmd == "task-verify":
        gate = ["task-verify", "--id", args.id, "--verifier", args.verifier,
                "--verdict", args.verdict]
        body = {"verifier_id": args.verifier, "verdict": args.verdict}
        if args.notes is not None:
            gate.extend(["--notes", args.notes])
            body["notes"] = args.notes
        if args.severity is not None:
            gate.extend(["--severity", args.severity])
            body["severity"] = args.severity
        if args.tests_passed is not None:
            gate.extend(["--tests-passed", args.tests_passed])
            body["tests_passed"] = args.tests_passed == "true"
        if args.syntax_ok is not None:
            gate.extend(["--syntax-ok", args.syntax_ok])
            body["syntax_ok"] = args.syntax_ok == "true"
        if args.checklist_json is not None:
            checklist = json.loads(args.checklist_json)
            if not isinstance(checklist, dict):
                raise ValueError("--checklist-json must be a JSON object.")
            gate.extend(["--checklist-json", args.checklist_json])
            body["checklist"] = checklist
        if args.asset_version is not None:
            gate.extend(["--asset-version", str(args.asset_version)])
            body["asset_version"] = args.asset_version
        if args.take_attempt_id is not None:
            gate.extend(["--take-attempt-id", args.take_attempt_id])
            body["take_attempt_id"] = args.take_attempt_id
        if args.rubric_json is not None:
            rubric = json.loads(args.rubric_json)
            if not isinstance(rubric, dict):
                raise ValueError("--rubric-json must be a JSON object.")
            gate.extend(["--rubric-json", args.rubric_json])
            body["rubric_scores"] = rubric
        if args.technical_ok is not None:
            gate.extend(["--technical-ok", args.technical_ok])
            body["technical_ok"] = args.technical_ok == "true"
        if args.critical_defect is not None:
            gate.extend(["--critical-defect", args.critical_defect])
            body["critical_defect"] = args.critical_defect == "true"
        if args.fix_recipe_json is not None:
            fix_recipe = json.loads(args.fix_recipe_json)
            if not isinstance(fix_recipe, dict):
                raise ValueError("--fix-recipe-json must be a JSON object.")
            gate.extend(["--fix-recipe-json", args.fix_recipe_json])
            body["fix_recipe"] = fix_recipe
        if args.replay_only:
            gate.append("--replay-only")
            body["replay_only"] = True
        res = client.invoke(
            gate, "POST", f"/api/tasks/{urllib.parse.quote(args.id)}/verify", body
        )
    elif cmd == "node-probe":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(
            ["node-probe", "--agent", args.agent, "--stdin-json"],
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/probe",
            payload,
        )
    elif cmd == "video-cooldown":
        res = client.invoke(
            ["video-cooldown", "--agent", args.agent, "--seconds", str(args.seconds), "--reason", args.reason],
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/video_cooldown",
            {"cooldown_seconds": args.seconds, "reason": args.reason},
        )
    elif cmd == "cinema-plan":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(
            ["cinema-plan", "--project", args.project],
            "POST",
            f"/api/cinema/projects/{urllib.parse.quote(args.project)}/plan",
            payload,
        )
    elif cmd == "cinema-shot-action":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(
            ["cinema-shot-action", "--shot", args.shot],
            "POST",
            f"/api/cinema/shots/{urllib.parse.quote(args.shot)}/action",
            payload,
        )
    elif cmd == "cinema-status":
        if args.project:
            res = client.invoke(
                ["cinema-status", "--project", args.project],
                "GET",
                f"/api/cinema/projects/{urllib.parse.quote(args.project)}",
            )
        else:
            res = client.invoke(["cinema-status"], "GET", "/api/cinema/projects")
    elif cmd == "cinema-generate":
        if args.file:
            payload = json.loads(open(args.file, encoding="utf-8").read())
            res = client.invoke(["cinema-generate", "--stdin-json"], "POST", "/api/cinema/generate", payload)
        else:
            prompt = args.prompt or sys.stdin.read().strip()
            payload = {
                "prompt": prompt,
                "duration_sec": args.duration,
                "aspect_ratio": args.aspect_ratio,
                "quality": args.tier,
                "quality_tier": args.tier,
                "generation_budget": args.budget,
            }
            gate = [
                "cinema-generate",
                "--prompt", prompt,
                "--duration", str(args.duration),
                "--aspect-ratio", args.aspect_ratio,
                "--tier", args.tier,
                "--budget", args.budget,
            ]
            if args.account_tag:
                payload["account_tag"] = args.account_tag
                gate.extend(["--account-tag", args.account_tag])
            res = client.invoke(gate, "POST", "/api/cinema/generate", payload)
    elif cmd == "cinema-edit":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(["cinema-edit"], "POST", "/api/cinema/edit", payload)
    elif cmd == "cinema-cancel":
        res = client.invoke(
            ["cinema-cancel", "--project", args.project],
            "POST",
            f"/api/cinema/projects/{urllib.parse.quote(args.project)}/cancel",
            {},
        )
    elif cmd == "cinema-consume-permit":
        gate = [
            "cinema-consume-permit",
            "--attempt", args.attempt,
            "--agent", args.agent,
            "--permit", args.permit,
        ]
        body = {
            "agent_id": args.agent,
            "permit_token": args.permit,
            "provider_job_id": args.job_id,
        }
        if args.job_id is not None:
            gate.extend(["--job-id", args.job_id])
        res = client.invoke(
            gate,
            "POST",
            f"/api/cinema/attempts/{urllib.parse.quote(args.attempt)}/consume-permit",
            body,
        )
    elif cmd == "cinema-reconcile":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(
            ["cinema-reconcile", "--attempt", args.attempt],
            "POST",
            f"/api/cinema/attempts/{urllib.parse.quote(args.attempt)}/reconcile",
            payload,
        )
    elif cmd == "cinema-usage-log":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(["cinema-usage-log"], "POST", "/api/cinema/usage-observations", payload)
    elif cmd == "cinema-account-budget":
        if args.file or getattr(args, "stdin_json", False):
            raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
            payload = json.loads(raw)
            res = client.invoke(
                ["cinema-account-budget", "--account", args.account, "--stdin-json"],
                "PUT",
                f"/api/cinema/accounts/{urllib.parse.quote(args.account)}/budget",
                payload,
            )
        else:
            res = client.invoke(
                ["cinema-account-budget", "--account", args.account],
                "GET",
                f"/api/cinema/accounts/{urllib.parse.quote(args.account)}/budget",
            )
    elif cmd == "cinema-project-policy":
        raw = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        payload = json.loads(raw)
        res = client.invoke(
            ["cinema-project-policy", "--project", args.project],
            "PATCH",
            f"/api/cinema/projects/{urllib.parse.quote(args.project)}/policy",
            payload,
        )
    elif cmd == "cinema-archive":
        gate = ["cinema-archive", "--project", args.project]
        qs = ""
        if args.kind:
            gate.extend(["--kind", args.kind])
            qs = f"?{urllib.parse.urlencode({'kind': args.kind})}"
        res = client.invoke(
            gate,
            "GET",
            f"/api/cinema/projects/{urllib.parse.quote(args.project)}/archive{qs}",
        )
    elif cmd == "media-info":
        res = client.invoke(
            ["media-info", "--asset-id", args.asset_id],
            "GET",
            f"/api/cinema/media/{urllib.parse.quote(args.asset_id)}/info",
        )
    else:
        raise ValueError(f"Unsupported command: {cmd}")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
