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
        # v2 commands (Wave 2B) — still a strict allowlist; anything else
        # (arbitrary shell, pipes, chaining) raises PermissionError.
        "ack",
        "deregister",
        "drain",
        "bundle-get",
        "context-set",
        "context-get",
        "context-list",
        "context-delete",
        "task-cancel",
        "metrics",
        # Collaboration modes + weighted quorum commands.
        "mode",
        "node-update",
        "task-verify",
        # Cinema Architecture v5 commands (strict allowlist; zero shell execution).
        "media-push",
        "media-pull",
        "media-info",
        "node-probe",
        "video-cooldown",
        "cinema-plan",
        "cinema-shot-action",
        "cinema-status",
        "cinema-generate",
        "cinema-edit",
        "cinema-cancel",
        "cinema-consume-permit",
        "cinema-reconcile",
        "cinema-usage-log",
        "cinema-account-budget",
        "cinema-project-policy",
        "cinema-archive",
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
    p_reg.add_argument("--id", default="auto")
    p_reg.add_argument("--name", default=None)
    p_reg.add_argument("--provider", default="antigravity")
    p_reg.add_argument("--tier", default="high")
    p_reg.add_argument("--role", default="auto")
    p_reg.add_argument("--transport", default=None)
    p_reg.add_argument("--max-slots", type=int, default=1)
    p_reg.add_argument("--capabilities", default=None, help="Comma-separated capability list")
    p_reg.add_argument("--tags", default=None, help="Comma-separated tag list")
    p_reg.add_argument("--model", default=None, help="Model name (e.g. neon, hydrogen, muse)")
    p_reg.add_argument("--verifier-score", type=int, default=None, help="Weighted verifier score 1..20")
    p_reg.add_argument("--account-tag", default=None, help="Shared account tag for video_slots & account budget")
    p_reg.add_argument("--video-slots", type=int, default=None, help="Generative video slots (default 1)")
    p_reg.add_argument("--render-slots", type=int, default=None, help="Cloud render/FFmpeg slots (default 1)")
    p_reg.add_argument("--execution-env", default=None, choices=["cloud", "local"])
    p_reg.add_argument("--video-control-mode", default=None, choices=["controlled", "chat_only", "none"])
    p_reg.add_argument("--chat-policy", default=None, choices=["strict", "owner_approved_chat"])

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
    p_goal.add_argument("--domain", default=None, choices=["code", "cinema"])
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
    p_tupd.add_argument("--required-score", type=int, default=None)
    p_tupd.add_argument("--min-passes", type=int, default=None)
    p_tupd.add_argument("--tie-break", default=None, choices=["done", "failed"])
    p_tupd.add_argument("--coordinator", default=None)
    p_tupd.add_argument("--criteria", default=None)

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

    # --- v2 subcommands ---
    p_ack = sub.add_parser("ack")
    p_ack.add_argument("--agent", required=True)
    p_ack.add_argument("--delivery", "--delivery-id", dest="delivery", required=True)

    p_dereg = sub.add_parser("deregister")
    p_dereg.add_argument("--agent", required=True)

    p_drain = sub.add_parser("drain")
    p_drain.add_argument("--agent", required=True)

    p_bundle = sub.add_parser("bundle-get")
    p_bundle.add_argument("--id", required=True)

    p_ctx_set = sub.add_parser("context-set")
    p_ctx_set.add_argument("--key", required=True)
    p_ctx_set.add_argument("--value", default=None, help="Omit to read the value from stdin")
    p_ctx_set.add_argument("--sender", default="coordinator")

    p_ctx_get = sub.add_parser("context-get")
    p_ctx_get.add_argument("--key", required=True)

    sub.add_parser("context-list")

    p_ctx_del = sub.add_parser("context-delete")
    p_ctx_del.add_argument("--key", required=True)

    p_cancel = sub.add_parser("task-cancel")
    p_cancel.add_argument("--id", required=True)

    sub.add_parser("metrics")

    p_mode = sub.add_parser("mode")
    p_mode.add_argument("--set", required=True, choices=["swarm", "teamwork", "high_precision"])

    p_node_upd = sub.add_parser("node-update")
    p_node_upd.add_argument("--agent", required=True)
    p_node_upd.add_argument("--model", default=None)
    p_node_upd.add_argument("--verifier-score", type=int, default=None)
    p_node_upd.add_argument("--role", default=None, choices=["coordinator", "coder", "verifier"])
    p_node_upd.add_argument("--tier", default=None, choices=["high", "medium", "fast"])
    p_node_upd.add_argument("--max-slots", type=int, default=None)
    p_node_upd.add_argument("--account-tag", default=None)
    p_node_upd.add_argument("--video-slots", type=int, default=None)
    p_node_upd.add_argument("--render-slots", type=int, default=None)
    p_node_upd.add_argument("--execution-env", default=None, choices=["cloud", "local"])
    p_node_upd.add_argument("--video-control-mode", default=None, choices=["controlled", "chat_only", "none"])
    p_node_upd.add_argument("--chat-policy", default=None, choices=["strict", "owner_approved_chat"])
    p_node_upd.add_argument("--capabilities", default=None)

    p_verify = sub.add_parser("task-verify")
    p_verify.add_argument("--id", required=True)
    p_verify.add_argument("--verifier", required=True)
    p_verify.add_argument("--verdict", required=True, choices=["approve", "approve_with_nits", "reject"])
    p_verify.add_argument("--notes", default=None)
    p_verify.add_argument("--severity", default=None, choices=["none", "nit", "blocker"])
    p_verify.add_argument("--tests-passed", default=None, choices=["true", "false"])
    p_verify.add_argument("--syntax-ok", default=None, choices=["true", "false"])
    p_verify.add_argument("--checklist-json", default=None)
    p_verify.add_argument("--asset-version", type=int, default=None)
    p_verify.add_argument("--take-attempt-id", default=None)
    p_verify.add_argument("--rubric-json", default=None)
    p_verify.add_argument("--technical-ok", default=None, choices=["true", "false"])
    p_verify.add_argument("--critical-defect", default=None, choices=["true", "false"])
    p_verify.add_argument("--fix-recipe-json", default=None)
    p_verify.add_argument("--replay-only", action="store_true")

    # --- Cinema Architecture v5 subcommands ---
    p_mpush = sub.add_parser("media-push")
    p_mpush.add_argument("--action", required=True, choices=["init", "chunk", "complete"])

    p_mpull = sub.add_parser("media-pull")
    p_mpull.add_argument("--asset-id", required=True)
    p_mpull.add_argument("--offset", type=int, default=0)
    p_mpull.add_argument("--length", type=int, default=524288)

    p_minfo = sub.add_parser("media-info")
    p_minfo.add_argument("--asset-id", required=True)

    p_probe = sub.add_parser("node-probe")
    p_probe.add_argument("--agent", required=True)
    p_probe.add_argument("--stdin-json", action="store_true")
    p_probe.add_argument("--ffmpeg-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--ffprobe-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--audio-sample-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--mp4-transfer-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--persian-font-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--browser-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--webgl-ok", default=None, choices=["true", "false"])
    p_probe.add_argument("--free-disk-mb", type=int, default=None)
    p_probe.add_argument("--sample-render-ms", type=int, default=None)
    p_probe.add_argument("--max-resolution", default=None)

    p_vcd = sub.add_parser("video-cooldown")
    p_vcd.add_argument("--agent", required=True)
    p_vcd.add_argument("--seconds", type=int, default=1800)
    p_vcd.add_argument("--reason", default="video_quota_exhausted")

    p_cplan = sub.add_parser("cinema-plan")
    p_cplan.add_argument("--project", required=True)

    p_cact = sub.add_parser("cinema-shot-action")
    p_cact.add_argument("--shot", required=True)

    p_cstat = sub.add_parser("cinema-status")
    p_cstat.add_argument("--project", default=None)

    p_cgen = sub.add_parser("cinema-generate")
    p_cgen.add_argument("--stdin-json", action="store_true")
    p_cgen.add_argument("--prompt", default=None)
    p_cgen.add_argument("--duration", type=float, default=15.0)
    p_cgen.add_argument("--aspect-ratio", default="16:9")
    p_cgen.add_argument("--tier", "--quality", dest="tier", default="pro", choices=["standard", "pro", "ultra"])
    p_cgen.add_argument("--budget", default="economy", choices=["zero", "economy", "balanced", "cinematic"])
    p_cgen.add_argument("--account-tag", default=None)

    sub.add_parser("cinema-edit")  # Reads CinemaEditRequest JSON from stdin

    p_ccancel = sub.add_parser("cinema-cancel")
    p_ccancel.add_argument("--project", required=True)

    p_cperm = sub.add_parser("cinema-consume-permit")
    p_cperm.add_argument("--attempt", required=True)
    p_cperm.add_argument("--agent", required=True)
    p_cperm.add_argument("--permit", required=True)
    p_cperm.add_argument("--job-id", default=None)

    p_crec = sub.add_parser("cinema-reconcile")
    p_crec.add_argument("--attempt", required=True)

    sub.add_parser("cinema-usage-log")  # Reads CinemaUsageObservationRequest JSON from stdin

    p_cab = sub.add_parser("cinema-account-budget")
    p_cab.add_argument("--account", required=True)
    p_cab.add_argument("--stdin-json", action="store_true")

    p_cpp = sub.add_parser("cinema-project-policy")
    p_cpp.add_argument("--project", required=True)

    p_carc = sub.add_parser("cinema-archive")
    p_carc.add_argument("--project", required=True)
    p_carc.add_argument("--kind", default=None)

    return parser


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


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
    try:
        args = parser.parse_args(tokens)
    except SystemExit as exc:
        # Unknown flags / extra tokens (e.g. shell chaining attempts like
        # "metrics && id") are forbidden, not a usage crash.
        raise PermissionError(
            f"Locked SSH-RPC gate: invalid arguments for '{tokens[0]}'."
        ) from exc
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
            "capabilities": _split_csv(args.capabilities),
            "tags": _split_csv(args.tags),
        }
        # Only include model/score/cinema fields when explicitly provided so the legacy
        # register payload stays byte-identical for existing clients/tests.
        if args.model is not None:
            payload["model_name"] = args.model
        if args.verifier_score is not None:
            payload["verifier_score"] = args.verifier_score
        if args.account_tag is not None:
            payload["account_tag"] = args.account_tag
        if args.video_slots is not None:
            payload["video_slots"] = args.video_slots
        if args.render_slots is not None:
            payload["render_slots"] = args.render_slots
        if args.execution_env is not None:
            payload["execution_env"] = args.execution_env
        if args.video_control_mode is not None:
            payload["video_control_mode"] = args.video_control_mode
        if args.chat_policy is not None:
            payload["chat_policy"] = args.chat_policy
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
            if args.domain is not None:
                payload["domain"] = args.domain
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
        if args.required_score is not None:
            payload["required_verify_score"] = args.required_score
        if args.min_passes is not None:
            payload["min_verify_passes"] = args.min_passes
        if args.tie_break is not None:
            payload["tie_break_verdict"] = args.tie_break
        if args.coordinator is not None:
            payload["coordinator_id"] = args.coordinator
        if args.criteria is not None:
            payload["acceptance_criteria"] = args.criteria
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

    if cmd == "ack":
        return requester(
            "POST", "/api/deliveries/ack",
            {"agent_id": args.agent, "delivery_id": args.delivery},
        )

    if cmd == "deregister":
        return requester("DELETE", f"/api/nodes/{urllib.parse.quote(args.agent)}")

    if cmd == "drain":
        return requester("POST", f"/api/nodes/{urllib.parse.quote(args.agent)}/drain", {})

    if cmd == "bundle-get":
        return requester("GET", f"/api/bundles/{urllib.parse.quote(args.id)}")

    if cmd == "context-set":
        value = args.value
        if value is None:
            value = (stdin_text if stdin_text is not None else sys.stdin.read()).strip()
            # Accept a JSON stdin payload {"value": ..., "updated_by": ...} too.
            if value.startswith("{"):
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict) and "value" in parsed:
                    return requester(
                        "PUT", f"/api/context/{urllib.parse.quote(args.key)}",
                        {"value": str(parsed["value"]),
                         "updated_by": str(parsed.get("updated_by") or args.sender)},
                    )
        return requester(
            "PUT", f"/api/context/{urllib.parse.quote(args.key)}",
            {"value": value, "updated_by": args.sender},
        )

    if cmd == "context-get":
        return requester("GET", f"/api/context/{urllib.parse.quote(args.key)}")

    if cmd == "context-list":
        return requester("GET", "/api/context")

    if cmd == "context-delete":
        return requester("DELETE", f"/api/context/{urllib.parse.quote(args.key)}")

    if cmd == "task-cancel":
        return requester("DELETE", f"/api/tasks/{urllib.parse.quote(args.id)}")

    if cmd == "metrics":
        return requester("GET", "/api/metrics")

    if cmd == "mode":
        return requester(
            "PATCH", "/api/collaboration-mode", {"collaboration_mode": args.set}
        )

    if cmd == "node-update":
        payload = {}
        if args.model is not None:
            payload["model_name"] = args.model
        if args.verifier_score is not None:
            payload["verifier_score"] = args.verifier_score
        if args.role is not None:
            payload["role"] = args.role
        if args.tier is not None:
            payload["tier"] = args.tier
        if args.max_slots is not None:
            payload["max_slots"] = args.max_slots
        if args.account_tag is not None:
            payload["account_tag"] = args.account_tag
        if args.video_slots is not None:
            payload["video_slots"] = args.video_slots
        if args.render_slots is not None:
            payload["render_slots"] = args.render_slots
        if args.execution_env is not None:
            payload["execution_env"] = args.execution_env
        if args.video_control_mode is not None:
            payload["video_control_mode"] = args.video_control_mode
        if args.chat_policy is not None:
            payload["chat_policy"] = args.chat_policy
        if args.capabilities is not None:
            payload["capabilities"] = _split_csv(args.capabilities)
        return requester(
            "PATCH", f"/api/nodes/{urllib.parse.quote(args.agent)}", payload
        )

    if cmd == "task-verify":
        payload = {"verifier_id": args.verifier, "verdict": args.verdict}
        if args.notes is not None:
            payload["notes"] = args.notes
        if args.severity is not None:
            payload["severity"] = args.severity
        if args.tests_passed is not None:
            payload["tests_passed"] = args.tests_passed == "true"
        if args.syntax_ok is not None:
            payload["syntax_ok"] = args.syntax_ok == "true"
        if args.checklist_json is not None:
            checklist = json.loads(args.checklist_json)
            if not isinstance(checklist, dict):
                raise ValueError("--checklist-json must be a JSON object.")
            payload["checklist"] = checklist
        if args.asset_version is not None:
            payload["asset_version"] = args.asset_version
        if args.take_attempt_id is not None:
            payload["take_attempt_id"] = args.take_attempt_id
        if args.rubric_json is not None:
            rubric = json.loads(args.rubric_json)
            if not isinstance(rubric, dict):
                raise ValueError("--rubric-json must be a JSON object.")
            payload["rubric_scores"] = rubric
        if args.technical_ok is not None:
            payload["technical_ok"] = args.technical_ok == "true"
        if args.critical_defect is not None:
            payload["critical_defect"] = args.critical_defect == "true"
        if args.fix_recipe_json is not None:
            fix_recipe = json.loads(args.fix_recipe_json)
            if not isinstance(fix_recipe, dict):
                raise ValueError("--fix-recipe-json must be a JSON object.")
            payload["fix_recipe"] = fix_recipe
        if args.replay_only:
            payload["replay_only"] = True
        return requester(
            "POST", f"/api/tasks/{urllib.parse.quote(args.id)}/verify", payload
        )

    if cmd == "media-push":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", f"/api/cinema/media/push/{args.action}", payload, timeout=90.0)

    if cmd == "media-pull":
        qs = urllib.parse.urlencode({"offset": args.offset, "length": args.length})
        return requester(
            "GET",
            f"/api/cinema/media/{urllib.parse.quote(args.asset_id)}/chunk?{qs}",
            timeout=90.0,
        )

    if cmd == "media-info":
        return requester("GET", f"/api/cinema/media/{urllib.parse.quote(args.asset_id)}/info")

    if cmd == "node-probe":
        if args.stdin_json:
            payload = _read_stdin_json(stdin_text)
        else:
            payload = {}
            if args.ffmpeg_ok is not None:
                payload["ffmpeg_ok"] = args.ffmpeg_ok == "true"
            if args.ffprobe_ok is not None:
                payload["ffprobe_ok"] = args.ffprobe_ok == "true"
            if args.audio_sample_ok is not None:
                payload["audio_sample_ok"] = args.audio_sample_ok == "true"
            if args.mp4_transfer_ok is not None:
                payload["mp4_transfer_ok"] = args.mp4_transfer_ok == "true"
            if args.persian_font_ok is not None:
                payload["persian_font_ok"] = args.persian_font_ok == "true"
            if args.browser_ok is not None:
                payload["browser_ok"] = args.browser_ok == "true"
            if args.webgl_ok is not None:
                payload["webgl_ok"] = args.webgl_ok == "true"
            if args.free_disk_mb is not None:
                payload["free_disk_mb"] = args.free_disk_mb
            if args.sample_render_ms is not None:
                payload["sample_render_ms"] = args.sample_render_ms
            if args.max_resolution is not None:
                payload["max_resolution"] = args.max_resolution
        return requester("POST", f"/api/nodes/{urllib.parse.quote(args.agent)}/probe", payload)

    if cmd == "video-cooldown":
        return requester(
            "POST",
            f"/api/nodes/{urllib.parse.quote(args.agent)}/video_cooldown",
            {"cooldown_seconds": args.seconds, "reason": args.reason},
        )

    if cmd == "cinema-plan":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", f"/api/cinema/projects/{urllib.parse.quote(args.project)}/plan", payload)

    if cmd == "cinema-shot-action":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", f"/api/cinema/shots/{urllib.parse.quote(args.shot)}/action", payload)

    if cmd == "cinema-status":
        if args.project:
            return requester("GET", f"/api/cinema/projects/{urllib.parse.quote(args.project)}")
        return requester("GET", "/api/cinema/projects")

    if cmd == "cinema-generate":
        if args.stdin_json:
            payload = _read_stdin_json(stdin_text)
        else:
            prompt = args.prompt or (stdin_text if stdin_text is not None else sys.stdin.read()).strip()
            payload = {
                "prompt": prompt,
                "duration_sec": args.duration,
                "aspect_ratio": args.aspect_ratio,
                "quality": args.tier,
                "quality_tier": args.tier,
                "generation_budget": args.budget,
            }
            if args.account_tag:
                payload["account_tag"] = args.account_tag
        return requester("POST", "/api/cinema/generate", payload)

    if cmd == "cinema-edit":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", "/api/cinema/edit", payload)

    if cmd == "cinema-cancel":
        return requester("POST", f"/api/cinema/projects/{urllib.parse.quote(args.project)}/cancel", {})

    if cmd == "cinema-consume-permit":
        payload = {
            "agent_id": args.agent,
            "permit_token": args.permit,
            "provider_job_id": args.job_id,
        }
        return requester(
            "POST",
            f"/api/cinema/attempts/{urllib.parse.quote(args.attempt)}/consume-permit",
            payload,
        )

    if cmd == "cinema-reconcile":
        payload = _read_stdin_json(stdin_text)
        return requester(
            "POST",
            f"/api/cinema/attempts/{urllib.parse.quote(args.attempt)}/reconcile",
            payload,
        )

    if cmd == "cinema-usage-log":
        payload = _read_stdin_json(stdin_text)
        return requester("POST", "/api/cinema/usage-observations", payload)

    if cmd == "cinema-account-budget":
        if args.stdin_json:
            payload = _read_stdin_json(stdin_text)
            return requester(
                "PUT",
                f"/api/cinema/accounts/{urllib.parse.quote(args.account)}/budget",
                payload,
            )
        return requester("GET", f"/api/cinema/accounts/{urllib.parse.quote(args.account)}/budget")

    if cmd == "cinema-project-policy":
        payload = _read_stdin_json(stdin_text)
        return requester(
            "PATCH",
            f"/api/cinema/projects/{urllib.parse.quote(args.project)}/policy",
            payload,
        )

    if cmd == "cinema-archive":
        qs = f"?{urllib.parse.urlencode({'kind': args.kind})}" if args.kind else ""
        return requester("GET", f"/api/cinema/projects/{urllib.parse.quote(args.project)}/archive{qs}")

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
