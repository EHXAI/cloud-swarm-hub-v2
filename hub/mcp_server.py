"""Remote MCP (JSON-RPC 2.0) endpoint exposing Swarm Teamwork tools to Claude, Cursor, and other MCP clients."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from hub.db import SwarmDB, short_id
from hub.git_sync import GitSyncManager
from hub.models import (
    BundleSubmissionRequest,
    CinemaEditRequest,
    CinemaGenerateRequest,
    CinemaImportRequest,
    NodeRegisterRequest,
    RoleSwapRequest,
    TaskBulkCreateRequest,
    TaskUpdateRequest,
    TaskVerifyRequest,
)
from hub.router import claim_next_work, handle_quota_exhausted

if TYPE_CHECKING:
    from hub.cinema import CinemaService

CINEMA_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "video_generate",
        "description": "Generate a new video project from a prompt. Coding quality (`quality`: standard/pro/ultra) and video generator cap (`generation_budget`: zero/economy/balanced/cinematic) are separate choices; defaults are pro + economy. Only the owner can raise budget above token ceiling.",
        "inputSchema": {
            "type": "object",
            "required": ["prompt"],
            "properties": {
                "prompt": {"type": "string"},
                "title": {"type": "string"},
                "duration_sec": {"type": "number", "minimum": 2, "maximum": 600, "default": 15},
                "aspect_ratio": {"type": "string", "default": "9:16"},
                "fps": {"type": "integer", "minimum": 12, "maximum": 60, "default": 24},
                "quality": {"type": "string", "enum": ["standard", "pro", "ultra"], "default": "pro"},
                "quality_tier": {"type": "string", "enum": ["standard", "pro", "ultra"], "default": "pro"},
                "generation_budget": {
                    "type": "string",
                    "enum": ["zero", "economy", "balanced", "cinematic"],
                    "default": "economy",
                },
                "build_method": {"type": "string", "enum": ["muse_cinema", "motion_code", "hybrid", "ffmpeg_master"]},
                "engine_override": {"type": "string", "enum": ["muse_cinema", "motion_code", "hybrid", "ffmpeg_master"]},
                "reference_asset_ids": {"type": "array", "items": {"type": "string"}},
                "idempotency_key": {"type": "string"},
            },
        },
    },
    {
        "name": "video_import",
        "description": "Import a user image, audio, subtitle, or video file via upload_ticket, public source_url (SSRF-safe IP-pinned, no redirects), or SSH media_push.",
        "inputSchema": {
            "type": "object",
            "required": ["filename"],
            "properties": {
                "project_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["upload_ticket", "source_url", "media_push"], "default": "upload_ticket"},
                "kind": {"type": "string", "enum": ["video", "image", "audio", "subtitle"], "default": "video"},
                "filename": {"type": "string"},
                "expected_size_bytes": {"type": "integer", "minimum": 1},
                "expected_sha256": {"type": "string"},
                "source_url": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
        },
    },
    {
        "name": "video_edit",
        "description": "Create a non-destructive frame-exact edit revision on the same project without resetting generation budget counters. Supports zero-generative-cost layers (subtitle, price_text, overlay, color_mask).",
        "inputSchema": {
            "type": "object",
            "required": ["instruction", "start_sec", "end_sec"],
            "properties": {
                "project_id": {"type": "string"},
                "base_asset_id": {"type": "string"},
                "base_revision_id": {"type": "string"},
                "instruction": {"type": "string"},
                "start_sec": {"type": "number", "minimum": 0},
                "end_sec": {"type": "number", "exclusiveMinimum": 0},
                "fps": {"type": "integer", "minimum": 12, "maximum": 60, "default": 24},
                "keep_original_audio": {"type": "boolean", "default": True},
                "locked_elements": {"type": "array", "items": {"type": "string"}},
                "subtitle_only": {"type": "boolean", "default": False},
                "edit_layer": {
                    "type": "string",
                    "enum": ["auto", "subtitle", "price_text", "overlay", "color_mask", "generative"],
                },
                "editable_layer_key": {"type": "string"},
                "layer_patch": {"type": "object"},
                "allow_expand_window": {"type": "boolean", "default": False},
                "quality": {"type": "string", "enum": ["standard", "pro", "ultra"]},
                "quality_tier": {"type": "string", "enum": ["standard", "pro", "ultra"]},
                "engine_override": {"type": "string", "enum": ["muse_cinema", "motion_code", "hybrid", "ffmpeg_master"]},
                "idempotency_key": {"type": "string"},
            },
        },
    },
    {
        "name": "video_status",
        "description": "Inspect control path, sent messages, receipted jobs, unknown items, video seconds breakdown, remaining project/account budget, latest usage indicator, timeline segments, and waiting reasons.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "video_result",
        "description": "Fetch the approved final revision specs and a short-lived scoped download URL/ticket for a completed Cinema project.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "video_cancel",
        "description": "Cancel a Cinema project, stopping new work assignment so late results are never auto-merged.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
            },
        },
    },
]

CINEMA_TOOL_NAMES: frozenset[str] = frozenset(t["name"] for t in CINEMA_MCP_TOOLS)

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "register_node",
        "description": "Register or refresh an AI agent in the Cloud Swarm Hub roster.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "default": "auto", "description": "Omit or use 'auto' for unlimited zero-numbering scaling; the Hub allocates the next sequential ID."},
                "name": {"type": "string"},
                "provider": {"type": "string", "enum": ["antigravity", "gemini", "muse", "claude", "gpt", "custom"]},
                "tier": {"type": "string", "enum": ["high", "medium", "fast"]},
                "role": {"type": "string", "enum": ["auto", "coordinator", "coder", "verifier"]},
                "transport": {"type": "string", "enum": ["git_branch", "bundle"]},
                "max_slots": {"type": "integer", "minimum": 1, "maximum": 20},
                "capabilities": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "model_name": {"type": "string", "description": "Model name (e.g. neon=6, hydrogen=4, muse=2 verifier weight)."},
                "verifier_score": {"type": "integer", "minimum": 1, "maximum": 20},
                "account_tag": {"type": "string"},
                "video_slots": {"type": "integer", "minimum": 0, "maximum": 10},
                "render_slots": {"type": "integer", "minimum": 0, "maximum": 10},
                "execution_env": {"type": "string", "enum": ["cloud", "local", "unknown"]},
                "video_control_mode": {"type": "string", "enum": ["controlled", "chat_only", "none"]},
                "chat_policy": {"type": "string", "enum": ["strict", "owner_approved_chat"]},
            },
        },
    },
    {
        "name": "get_next_work",
        "description": "Claim the next available task(s), review queue, or unread @mention messages for an agent.",
        "inputSchema": {
            "type": "object",
            "required": ["agent_id"],
            "properties": {
                "agent_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["auto", "single", "batch"]},
                "include_workspace": {"type": "boolean"},
            },
        },
    },
    {
        "name": "create_tasks",
        "description": "Create a wave of tasks (with difficulty and owned_paths file locks) for a goal.",
        "inputSchema": {
            "type": "object",
            "required": ["goal_id", "created_by", "tasks"],
            "properties": {
                "goal_id": {"type": "string"},
                "created_by": {"type": "string"},
                "tasks": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "update_task",
        "description": "Update task status (in_progress, review, done, failed), branch_name, result_summary, or feedback.",
        "inputSchema": {
            "type": "object",
            "required": ["task_id"],
            "properties": {
                "task_id": {"type": "string"},
                "status": {"type": "string"},
                "branch_name": {"type": "string"},
                "result_summary": {"type": "string"},
                "feedback": {"type": "string"},
                "assigned_to": {"type": "string"},
                "reviewer_id": {"type": "string"},
                "acceptance_criteria": {"type": "string"},
                "required_verify_score": {"type": "integer", "minimum": 1, "maximum": 20},
                "min_verify_passes": {"type": "integer", "minimum": 1, "maximum": 10},
                "resolution_mode": {"type": "string", "enum": ["normal", "weighted_vote", "coordinator_override"]},
                "tie_break_verdict": {"type": "string", "enum": ["done", "failed"]},
                "coordinator_id": {"type": "string"},
            },
        },
    },
    {
        "name": "submit_bundle",
        "description": "Submit multiple created/updated/deleted files for one or more tasks in a single JSON bundle.",
        "inputSchema": {
            "type": "object",
            "required": ["agent_id", "task_ids", "summary", "files"],
            "properties": {
                "agent_id": {"type": "string"},
                "task_ids": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"},
                "files": {"type": "array", "items": {"type": "object"}},
                "test_command": {"type": "string"},
                "test_output": {"type": "string"},
                "board_message": {"type": "string"},
            },
        },
    },
    {
        "name": "post_message",
        "description": "Post a message to the shared Swarm board (supports @agent-id, @coordinator, @verifier, @all).",
        "inputSchema": {
            "type": "object",
            "required": ["sender_id", "content"],
            "properties": {
                "sender_id": {"type": "string"},
                "recipient_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["chat", "handoff", "system", "feedback", "question"]},
                "content": {"type": "string"},
            },
        },
    },
    {
        "name": "read_board",
        "description": "Read recent board messages, current roster, and active goal tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
        },
    },
    {
        "name": "swap_role",
        "description": "Swap roles between two nodes or assign a new role to a node.",
        "inputSchema": {
            "type": "object",
            "required": ["node_a"],
            "properties": {
                "node_a": {"type": "string"},
                "node_b": {"type": "string"},
                "new_role": {"type": "string", "enum": ["coordinator", "coder", "verifier"]},
            },
        },
    },
    {
        "name": "report_quota_exhausted",
        "description": "Report that an agent hit quota exhaustion, releasing its tasks and triggering Coordinator auto-failover if needed.",
        "inputSchema": {
            "type": "object",
            "required": ["node_id"],
            "properties": {
                "node_id": {"type": "string"},
                "reason": {"type": "string"},
            },
        },
    },
    {
        "name": "ack_delivery",
        "description": "Acknowledge a two-phase delivery so the wakeup is not rolled back and redelivered.",
        "inputSchema": {"type": "object", "required": ["agent_id", "delivery_id"],
                        "properties": {"agent_id": {"type": "string"}, "delivery_id": {"type": "string"}}},
    },
    {
        "name": "deregister_node",
        "description": "Remove a node from the roster, releasing its task/review leases.",
        "inputSchema": {"type": "object", "required": ["agent_id"],
                        "properties": {"agent_id": {"type": "string"}}},
    },
    {
        "name": "drain_node",
        "description": "Put a node into draining mode so it receives no new tasks.",
        "inputSchema": {"type": "object", "required": ["agent_id"],
                        "properties": {"agent_id": {"type": "string"}}},
    },
    {
        "name": "get_bundle",
        "description": "Fetch a submitted bundle with its files (repo-free bundle retrieval).",
        "inputSchema": {"type": "object", "required": ["bundle_id"],
                        "properties": {"bundle_id": {"type": "string"}}},
    },
    {
        "name": "set_context",
        "description": "Add or update a shared blackboard / contract entry.",
        "inputSchema": {"type": "object", "required": ["key", "value"],
                        "properties": {"key": {"type": "string"}, "value": {"type": "string"},
                                       "updated_by": {"type": "string"}}},
    },
    {
        "name": "get_context",
        "description": "Read one shared blackboard / contract entry by key.",
        "inputSchema": {"type": "object", "required": ["key"],
                        "properties": {"key": {"type": "string"}}},
    },
    {
        "name": "list_context",
        "description": "List all shared blackboard / contract entries.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cancel_task",
        "description": "Cancel/delete a task by ID.",
        "inputSchema": {"type": "object", "required": ["task_id"],
                        "properties": {"task_id": {"type": "string"}}},
    },
    {
        "name": "set_collaboration_mode",
        "description": "Set the real backend collaboration mode (swarm, teamwork, or high_precision / دقت زیاد).",
        "inputSchema": {"type": "object", "required": ["collaboration_mode"],
                        "properties": {"collaboration_mode": {"type": "string",
                                       "enum": ["swarm", "teamwork", "high_precision"]}}},
    },
    {
        "name": "update_node",
        "description": "Update a node's model_name, verifier_score, role, tier, or max_slots.",
        "inputSchema": {"type": "object", "required": ["node_id"],
                        "properties": {"node_id": {"type": "string"},
                                       "model_name": {"type": "string"},
                                       "verifier_score": {"type": "integer", "minimum": 1, "maximum": 20},
                                       "role": {"type": "string", "enum": ["coordinator", "coder", "verifier"]},
                                       "tier": {"type": "string", "enum": ["high", "medium", "fast"]},
                                       "max_slots": {"type": "integer", "minimum": 1, "maximum": 20}}},
    },
    {
        "name": "verify_task",
        "description": "Submit a weighted verifier verdict (approve, approve_with_nits, reject) for a task in review.",
        "inputSchema": {"type": "object", "required": ["task_id", "verifier_id", "verdict"],
                        "properties": {"task_id": {"type": "string"},
                                       "verifier_id": {"type": "string"},
                                       "verdict": {"type": "string",
                                                   "enum": ["approve", "approve_with_nits", "reject"]},
                                       "severity": {"type": "string", "enum": ["none", "nit", "blocker"]},
                                       "notes": {"type": "string"},
                                       "checklist": {"type": "object"},
                                       "tests_passed": {"type": "boolean"},
                                       "syntax_ok": {"type": "boolean"},
                                       "asset_version": {"type": "integer", "minimum": 1},
                                       "take_attempt_id": {"type": "string"},
                                       "rubric_scores": {"type": "object"},
                                       "technical_ok": {"type": "boolean"},
                                       "critical_defect": {"type": "boolean"},
                                       "fix_recipe": {"type": "object"},
                                       "replay_only": {"type": "boolean"}}},
    },
    {
        "name": "get_metrics",
        "description": "Swarm metrics: nodes by role/provider/status, tasks by status, bundles, context entries.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    *CINEMA_MCP_TOOLS,
]


def handle_mcp_request(
    payload: dict[str, Any],
    db: SwarmDB,
    git_sync: GitSyncManager,
    cinema: CinemaService | None = None,
    scope: str = "admin",
    owner_id: str = "admin",
    token_max_budget: str = "economy",
) -> tuple[dict[str, Any], bool]:
    """Process a JSON-RPC 2.0 MCP message and return (response_dict, state_changed)."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}
    is_admin = scope == "admin"

    if method == "initialize":
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {
                        "name": "cloud-swarm-hub",
                        "version": "5.0.0" if cinema is not None else "2.0.0",
                    },
                    "capabilities": {"tools": {}},
                },
            },
            False,
        )

    if method == "tools/list":
        visible_tools = MCP_TOOLS if is_admin else CINEMA_MCP_TOOLS
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": visible_tools},
            },
            False,
        )

    if method != "tools/call":
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            },
            False,
        )

    tool_name = params.get("name", "")
    args = params.get("arguments") or {}
    state_changed = False

    if not is_admin and tool_name not in CINEMA_TOOL_NAMES:
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32003,
                    "message": f"Forbidden: scoped Cinema token cannot call tool '{tool_name}'.",
                },
            },
            False,
        )

    try:
        if tool_name in CINEMA_TOOL_NAMES:
            if cinema is None:
                raise RuntimeError("Cinema Studio service is not enabled on this hub instance.")
            if tool_name == "video_generate":
                req = CinemaGenerateRequest(**args)
                res = cinema.generate_video(
                    req,
                    caller_owner_id=owner_id,
                    is_admin=is_admin,
                    token_max_budget=token_max_budget,
                ).model_dump()
                state_changed = True
            elif tool_name == "video_import":
                req = CinemaImportRequest(**args)
                res = cinema.import_media(
                    req, caller_owner_id=owner_id, is_admin=is_admin
                )
                state_changed = True
            elif tool_name == "video_edit":
                req = CinemaEditRequest(**args)
                res = cinema.edit_video(
                    req, caller_owner_id=owner_id, is_admin=is_admin
                ).model_dump()
                state_changed = True
            elif tool_name == "video_status":
                res = cinema.get_project_status(
                    args["project_id"], caller_owner_id=owner_id, is_admin=is_admin
                )
            elif tool_name == "video_result":
                res = cinema.get_project_result(
                    args["project_id"], caller_owner_id=owner_id, is_admin=is_admin
                )
            elif tool_name == "video_cancel":
                res = cinema.cancel_project(
                    args["project_id"], caller_owner_id=owner_id, is_admin=is_admin
                )
                state_changed = True
        elif tool_name == "register_node":
            req = NodeRegisterRequest(**{"id": "auto", **args})
            res = db.register_node(req).model_dump()
            state_changed = True
        elif tool_name == "get_next_work":
            res = claim_next_work(
                db=db,
                agent_id=args["agent_id"],
                mode=args.get("mode", "auto"),
                include_workspace=bool(args.get("include_workspace", False)),
                git_sync=git_sync,
                claim=True,
            ).model_dump()
            state_changed = True
        elif tool_name == "create_tasks":
            req = TaskBulkCreateRequest(**args)
            created = db.create_tasks_bulk(req.goal_id, req.created_by, req.tasks)
            res = {"tasks": [t.model_dump() for t in created]}
            state_changed = True
        elif tool_name == "update_task":
            task_id = args["task_id"]
            upd = TaskUpdateRequest(**{k: v for k, v in args.items() if k != "task_id"})
            updated = db.update_task(
                task_id=task_id,
                status=upd.status,
                branch_name=upd.branch_name,
                result_summary=upd.result_summary,
                feedback=upd.feedback,
                assigned_to=upd.assigned_to,
                reviewer_id=upd.reviewer_id,
                acceptance_criteria=upd.acceptance_criteria,
                required_verify_score=upd.required_verify_score,
                min_verify_passes=upd.min_verify_passes,
                resolution_mode=upd.resolution_mode,
                tie_break_verdict=upd.tie_break_verdict,
                coordinator_id=upd.coordinator_id,
                cinema_meta=upd.cinema_meta,
            )
            if not updated:
                raise ValueError(f"Task '{task_id}' not found.")
            res = updated.model_dump()
            state_changed = True
        elif tool_name == "submit_bundle":
            req = BundleSubmissionRequest(**args)
            owned_paths: list[str] = []
            for tid in req.task_ids:
                t = db.get_task(tid)
                if not t:
                    raise ValueError(f"Task '{tid}' not found.")
                owned_paths.extend(t.owned_paths)
            bundle_id = short_id("bundle")
            apply_res = git_sync.apply_bundle(
                bundle_id=bundle_id,
                agent_id=req.agent_id,
                task_ids=req.task_ids,
                summary=req.summary,
                files=req.files,
                owned_paths=owned_paths,
            )
            record = db.record_bundle(
                bundle_id=bundle_id,
                agent_id=req.agent_id,
                task_ids=req.task_ids,
                summary=req.summary,
                branch_name=apply_res.branch_name,
                pushed=apply_res.pushed,
                syntax_ok=apply_res.syntax_ok,
                syntax_errors=apply_res.syntax_errors,
                files_payload=[f.model_dump() for f in req.files],
                test_command=req.test_command,
                test_output=req.test_output,
                board_message=req.board_message,
            )
            res = record.model_dump()
            state_changed = True
        elif tool_name == "post_message":
            msg = db.post_message(
                sender_id=args["sender_id"],
                content=args["content"],
                recipient_id=args.get("recipient_id"),
                kind=args.get("kind", "chat"),
            )
            res = msg.model_dump()
            state_changed = True
        elif tool_name == "read_board":
            limit = int(args.get("limit", 50))
            mode_fn = getattr(db, "get_collaboration_mode", None)
            sizing_fn = getattr(db, "get_swarm_sizing", None)
            sizing = sizing_fn() if callable(sizing_fn) else None
            res = {
                "routing_policy": db.get_routing_policy(),
                "collaboration_mode": mode_fn() if callable(mode_fn) else "swarm",
                "swarm_sizing": (
                    sizing.model_dump() if hasattr(sizing, "model_dump") else sizing
                ),
                "active_goal": (g.model_dump() if (g := db.get_active_goal()) else None),
                "nodes": [n.model_dump() for n in db.list_nodes()],
                "tasks": [t.model_dump() for t in db.list_tasks()],
                "messages": [m.model_dump() for m in db.list_messages(limit=limit)],
            }
        elif tool_name == "swap_role":
            req = RoleSwapRequest(**args)
            nodes = db.swap_roles(req.node_a, req.node_b, req.new_role)
            res = {"nodes": [n.model_dump() for n in nodes]}
            state_changed = True
        elif tool_name == "report_quota_exhausted":
            res = handle_quota_exhausted(
                db=db,
                node_id=args["node_id"],
                reason=args.get("reason", "quota_exhausted"),
            )
            state_changed = True
        elif tool_name == "ack_delivery":
            res = {"acked": db.ack_delivery(args["agent_id"], args["delivery_id"])}
            state_changed = True
        elif tool_name == "deregister_node":
            agent_id = args.get("agent_id") or args.get("node_id")
            res = {"deleted": db.delete_node(agent_id), "agent_id": agent_id}
            state_changed = True
        elif tool_name == "drain_node":
            agent_id = args.get("agent_id") or args.get("node_id")
            node = db.set_node_status(agent_id, "draining")
            if node is None:
                raise ValueError(f"Node '{agent_id}' not found.")
            res = node.model_dump()
            state_changed = True
        elif tool_name == "get_bundle":
            bundle_id = args.get("bundle_id") or args.get("id")
            detail = db.get_bundle_detail(bundle_id)
            if detail is None:
                raise ValueError(f"Bundle '{bundle_id}' not found.")
            res = detail.model_dump()
        elif tool_name == "set_context":
            entry = db.set_context(
                key=args["key"], value=args["value"],
                updated_by=args.get("updated_by") or "coordinator",
            )
            res = entry.model_dump()
            state_changed = True
        elif tool_name == "get_context":
            entry = db.get_context(args["key"])
            if entry is None:
                raise ValueError(f"Context key '{args['key']}' not found.")
            res = entry.model_dump()
        elif tool_name == "list_context":
            res = {"entries": [e.model_dump() for e in db.list_context()]}
        elif tool_name == "cancel_task":
            task_id = args.get("task_id") or args.get("id")
            res = {"deleted": db.delete_task(task_id), "task_id": task_id}
            state_changed = True
        elif tool_name == "set_collaboration_mode":
            mode = args.get("collaboration_mode") or args.get("mode")
            new_mode = db.set_collaboration_mode(mode)
            sizing_fn = getattr(db, "get_swarm_sizing", None)
            sizing = sizing_fn() if callable(sizing_fn) else None
            res = {
                "collaboration_mode": new_mode,
                "swarm_sizing": (
                    sizing.model_dump() if hasattr(sizing, "model_dump") else sizing
                ),
            }
            state_changed = True
        elif tool_name == "update_node":
            node_id = args.get("node_id") or args.get("agent_id")
            node = db.update_node(
                node_id=node_id,
                model_name=args.get("model_name"),
                verifier_score=args.get("verifier_score"),
                role=args.get("role"),
                tier=args.get("tier"),
                max_slots=args.get("max_slots"),
                account_tag=args.get("account_tag"),
                video_slots=args.get("video_slots"),
                render_slots=args.get("render_slots"),
                execution_env=args.get("execution_env"),
                video_control_mode=args.get("video_control_mode"),
                chat_policy=args.get("chat_policy"),
                capabilities=args.get("capabilities"),
            )
            if node is None:
                raise ValueError(f"Node '{node_id}' not found.")
            res = node.model_dump()
            state_changed = True
        elif tool_name == "verify_task":
            task_id = args["task_id"]
            verify_req = TaskVerifyRequest(
                **{k: v for k, v in args.items() if k != "task_id"}
            )
            result = db.submit_task_verification(task_id, verify_req)

            def _dump(value: Any) -> Any:
                return value.model_dump() if hasattr(value, "model_dump") else value

            res = {
                "task": _dump(result["task"]),
                "verification": _dump(result["verification"]),
                "evaluation": _dump(result["evaluation"]),
                "wake_targets": result.get("wake_targets") or [],
            }
            state_changed = True
        elif tool_name == "get_metrics":
            res = db.get_metrics(repo_configured=git_sync.is_configured()).model_dump()
        else:
            return (
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
                },
                False,
            )

        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                    "structuredContent": res,
                },
            },
            state_changed,
        )
    except PermissionError as exc:
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32003, "message": str(exc)},
            },
            False,
        )
    except Exception as exc:
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            },
            False,
        )
