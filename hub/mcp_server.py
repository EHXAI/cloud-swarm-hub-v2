"""Remote MCP (JSON-RPC 2.0) endpoint exposing Swarm Teamwork tools to Claude, Cursor, and other MCP clients."""

from __future__ import annotations

import json
from typing import Any

from hub.db import SwarmDB, short_id
from hub.git_sync import GitSyncManager
from hub.models import (
    BundleSubmissionRequest,
    NodeRegisterRequest,
    RoleSwapRequest,
    TaskBulkCreateRequest,
    TaskUpdateRequest,
)
from hub.router import claim_next_work, handle_quota_exhausted

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "register_node",
        "description": "Register or refresh an AI agent in the Cloud Swarm Hub roster.",
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "provider": {"type": "string", "enum": ["antigravity", "gemini", "muse", "claude", "gpt", "custom"]},
                "tier": {"type": "string", "enum": ["high", "medium", "fast"]},
                "role": {"type": "string", "enum": ["auto", "coordinator", "coder", "verifier"]},
                "transport": {"type": "string", "enum": ["git_branch", "bundle"]},
                "max_slots": {"type": "integer", "minimum": 1, "maximum": 20},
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
]


def handle_mcp_request(
    payload: dict[str, Any],
    db: SwarmDB,
    git_sync: GitSyncManager,
) -> tuple[dict[str, Any], bool]:
    """Process a JSON-RPC 2.0 MCP message and return (response_dict, state_changed)."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    if method == "initialize":
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "cloud-swarm-hub", "version": "1.0.0"},
                    "capabilities": {"tools": {}},
                },
            },
            False,
        )

    if method == "tools/list":
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": MCP_TOOLS},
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

    try:
        if tool_name == "register_node":
            req = NodeRegisterRequest(**args)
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
            res = {
                "routing_policy": db.get_routing_policy(),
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
    except Exception as exc:
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            },
            False,
        )
