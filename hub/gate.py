"""Locked SSH-RPC ForcedCommand gatekeeper (`swarm-gate`).

Installed in `~swarm/.ssh/authorized_keys` as:
    command="/opt/swarm/.venv/bin/python -m hub.gate",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding <pubkey>

Zero arbitrary shell execution: parses SSH_ORIGINAL_COMMAND strictly against an
allowlist of Swarm Hub RPC subcommands and forwards calls to 127.0.0.1.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ALLOWED_COMMANDS = frozenset(
    {
        "ping",
        "register",
        "heartbeat",
        "wait",
        "next",
        "state",
        "goal-create",
        "goal-update",
        "tasks-create",
        "task-update",
        "submit-bundle",
        "post",
        "board",
        "swap",
        "policy",
        "quota-exhausted",
        "workspace",
    }
)


def _load_env_file() -> None:
    candidates = [
        Path(os.environ.get("SWARM_ENV_FILE", "")) if os.environ.get("SWARM_ENV_FILE") else None,
        Path("/opt/swarm/.env"),
        Path(__file__).resolve().parent.parent / ".env",
    ]
    for path in candidates:
        if path and path.is_file():
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            break


def _hub_request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout: float = 40.0,
) -> dict[str, Any]:
    base_url = os.environ.get("SWARM_HUB_URL", "").strip()
    if not base_url:
        host = os.environ.get("SWARM_HOST", "127.0.0.1")
        if host == "0.0.0.0":
            host = "127.0.0.1"
        port = os.environ.get("SWARM_PORT", "8000")
        base_url = f"http://{host}:{port}"

    token = os.environ.get("SWARM_API_TOKEN", "dev-swarm-token")
    url = base_url.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "X-Swarm-Token": token,
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Hub HTTP {exc.code}: {err_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Hub connection error: {exc.reason}") from exc


def parse_argv(raw_command: str | None = None, cli_argv: list[str] | None = None) -> list[str]:
    if raw_command is not None:
        tokens = shlex.split(raw_command)
    elif cli_argv is not None:
        tokens = list(cli_argv)
    else:
        ssh_cmd = os.environ.get("SSH_ORIGINAL_COMMAND")
        if ssh_cmd is not None:
            tokens = shlex.split(ssh_cmd)
        else:
            tokens = sys.argv[1:]

    # Allow optional leading 'swarmctl' or 'swarm-gate' prefix for ergonomics
    if tokens and tokens[0] in {"swarmctl", "swarm-gate"}:
        tokens = tokens[1:]
    return tokens


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="swarm-gate", add_help=True)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping")
    sub.add_parser("state")
    sub.add_parser("workspace")

    p_reg = sub.add_parser("register")
    p_reg.add_argument("--id", required=True)
    p_reg.add_argument("--name", default=None)
    p_reg.add_argument("--provider", default="antigravity")
    p_reg.add_argument("--tier", default="high")
    p_reg.add_argument("--role", default="auto")
    p_reg.add_argument("--transport", default=None)
    p_reg.add_argument("--max-slots", type=int, default=1)

    p_hb = sub.add_parser("heartbeat")
    p_hb.add_argument("--agent", required=True)
    p_hb.add_argument("--status", default=None)

    p_wait = sub.add_parser("wait")
    p_wait.add_argument("--agent", required=True)
    p_wait.add_argument("--mode", default="auto")
    p_wait.add_argument("--include-workspace", action="store_true")
    p_wait.add_argument("--poll-timeout", type=int, default=25)
    p_wait.add_argument("--max-seconds", type=int, default=0, help="0 = wait indefinitely")

    p_next = sub.add_parser("next")
    p_next.add_argument("--agent", required=True)
    p_next.add_argument("--mode", default="auto")
    p_next.add_argument("--include-workspace", action="store_true")

    p_goal = sub.add_parser("goal-create")
    p_goal.add_argument("--title", required=True)
    p_goal.add_argument("--description", default=None)
    p_goal.add_argument("--repo-url", default=None)
    p_goal.add_argument("--stdin-json", action="store_true")

    p_gupd = sub.add_parser("goal-update")
    p_gupd.add_argument("--id", required=True)
    p_gupd.add_argument("--status", required=True, choices=["active", "completed", "paused"])

    sub.add_parser("tasks-create")  # Reads JSON payload from stdin

    p_tupd = sub.add_parser("task-update")
    p_tupd.add_argument("--id", required=True)
    p_tupd.add_argument("--status", default=None)
    p_tupd.add_argument("--branch", default=None)
    p_tupd.add_argument("--summary", default=None)
    p_tupd.add_argument("--feedback", default=None)

    sub.add_parser("submit-bundle")  # Reads BundleSubmissionRequest JSON from stdin

    p_post = sub.add_parser("post")
    p_post.add_argument("--sender", required=True)
    p_post.add_argument("--to", default=None)
    p_post.add_argument("--kind", default="chat")
    p_post.add_argument("--message", default=None)

    p_board = sub.add_parser("board")
    p_board.add_argument("--limit", type=int, default=50)

    p_swap = sub.add_parser("swap")
    p_swap.add_argument("--node-a", required=True)
    p_swap.add_argument("--node-b", default=None)
    p_swap.add_argument("--role", default=None)

    p_pol = sub.add_parser("policy")
    p_pol.add_argument("--set", required=True, choices=["save_ag", "balanced", "all_hands"])

    p_quota = sub.add_parser("quota-exhausted")
    p_quota.add_argument("--agent", required=True)
    p_quota.add_argument("--reason", default="quota_exhausted")

    return parser


def _read_stdin_json(stdin_text: str | None = None) -> dict[str, Any]:
    raw = stdin_text if stdin_text is not None else sys.stdin.read()
    if not raw.strip():
        raise ValueError("Expected JSON payload on stdin.")
    return json.loads(raw)


def execute_gate(
    tokens: list[str],
    stdin_text: str | None = None,
    requester=_hub_request,
) -> dict[str, Any]:
    if not tokens:
        raise PermissionError("Locked SSH-RPC gate: interactive shell is disabled. Pass an allowlisted command.")
    if tokens[0] not in ALLOWED_COMMANDS:
        raise PermissionError(
            f"Locked SSH-RPC gate: command '{tokens[0]}' is forbidden. "
            f"Allowed commands: {', '.join(sorted(ALLOWED_COMMANDS))}"
        )

    parser = build_parser()
    args = parser.parse_args(tokens)
    cmd = args.cmd

    if cmd == "ping":
        return requester("GET", "/health")

    if cmd == "state":
        return requester("GET", "/api/state")

    if cmd == "workspace":
        return requester("GET", "/api/workspace/snapshot")

    if cmd == "register":
        payload = {
            "id": args.id,
            "name": args.name,
            "provider": args.provider,
            "tier": args.tier,
            "role": args.role,
            "transport": args.transport,
            "max_slots": args.max_slots,
        }
        return requester("POST", "/api/nodes/register", payload)

    if cmd == "heartbeat":
        payload = {"status": args.status, "extend_lease": True}
        return requester("POST", f"/api/nodes/{urllib.parse.quote(args.agent)}/heartbeat", payload)

    if cmd == "next":
        qs = urllib.parse.urlencode(
            {
                "agent_id": args.agent,
                "mode": args.mode,
                "include_workspace": "true" if args.include_workspace else "false",
            }
        )
        return requester("GET", f"/api/next?{qs}")

    if cmd == "wait":
        start = time.monotonic()
        qs = urllib.parse.urlencode(
            {
                "timeout": args.poll_timeout,
                "mode": args.mode,
                "include_workspace": "true" if args.include_workspace else "false",
            }
        )
        while True:
            res = requester(
                "GET",
                f"/api/wait/{urllib.parse.quote(args.agent)}?{qs}",
                timeout=float(args.poll_timeout) + 15.0,
            )
            if res.get("actionable") or res.get("reason") == "quota_exhausted":
                return res
            if args.max_seconds > 0 and (time.monotonic() - start) >= args.max_seconds:
                return res

    if cmd == "goal-create":
        if args.stdin_json:
            payload = _read_stdin_json(stdin_text)
        else:
            desc = args.description
            if desc is None:
                desc = (stdin_text if stdin_text is not None else sys.stdin.read()).strip()
            payload = {"title": args.title, "description": desc or args.title, "repo_url": args.repo_url}
        return requester("POST", "/api/goals", payload)

    if cmd == "goal-update":
        qs = urllib.parse.urlencode({"status": args.status})
        return requester("PATCH", f"/api/goals/{urllib.parse.quote(args.id)}?{qs}")

    if cmd == "tasks-create":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", "/api/tasks", payload)

    if cmd == "task-update":
        payload: dict[str, Any] = {}
        if args.status is not None:
            payload["status"] = args.status
        if args.branch is not None:
            payload["branch_name"] = args.branch
        if args.summary is not None:
            payload["result_summary"] = args.summary
        if args.feedback is not None:
            payload["feedback"] = args.feedback
        return requester("PATCH", f"/api/tasks/{urllib.parse.quote(args.id)}", payload)

    if cmd == "submit-bundle":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", "/api/submit_bundle", payload, timeout=90.0)

    if cmd == "post":
        msg = args.message
        if msg is None:
            msg = (stdin_text if stdin_text is not None else sys.stdin.read()).strip()
        payload = {
            "sender_id": args.sender,
            "recipient_id": args.to,
            "kind": args.kind,
            "content": msg,
        }
        return requester("POST", "/api/messages", payload)

    if cmd == "board":
        return requester("GET", f"/api/messages?limit={args.limit}")

    if cmd == "swap":
        payload = {"node_a": args.node_a, "node_b": args.node_b, "new_role": args.role}
        return requester("POST", "/api/roles/swap", payload)

    if cmd == "policy":
        return requester("PATCH", "/api/policy", {"routing_policy": args.set})

    if cmd == "quota-exhausted":
        return requester(
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/quota_exhausted",
            {"reason": args.reason},
        )

    raise PermissionError(f"Unhandled command: {cmd}")


def main() -> int:
    _load_env_file()
    try:
        tokens = parse_argv()
        result = execute_gate(tokens)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except PermissionError as exc:
        print(json.dumps({"error": str(exc), "code": "forbidden"}, ensure_ascii=False), file=sys.stderr)
        return 126
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
