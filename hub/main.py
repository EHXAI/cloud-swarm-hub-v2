"""FastAPI application for Cloud Swarm Hub: REST API, instant wake long-poll, WebSocket live feed, MCP, and Dashboard."""

from __future__ import annotations

import asyncio
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from hub.config import HubConfig, load_config
from hub.db import SwarmDB, short_id
from hub.git_sync import GitSyncManager
from hub.mcp_server import handle_mcp_request
from hub.models import (
    BoardMessageCreateRequest,
    BundleSubmissionRequest,
    GoalCreateRequest,
    HeartbeatRequest,
    NodeRegisterRequest,
    PolicyUpdateRequest,
    QuotaExhaustedRequest,
    RoleSwapRequest,
    TaskBulkCreateRequest,
    TaskUpdateRequest,
)
from hub.router import claim_next_work, handle_quota_exhausted

DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"


class LiveBroker:
    """Manages WebSocket broadcasts and zero-delay wake notifications for sleeping agents."""

    def __init__(self) -> None:
        self._ws_clients: set[WebSocket] = set()
        self._version: int = 0
        self._waiters: set[asyncio.Event] = set()

    @property
    def version(self) -> int:
        return self._version

    def notify_change(self) -> None:
        self._version += 1
        for ev in list(self._waiters):
            ev.set()

    async def wait_for_change(self, since_version: int, timeout: float) -> bool:
        if self._version > since_version:
            return True
        ev = asyncio.Event()
        self._waiters.add(ev)
        try:
            if self._version > since_version:
                return True
            await asyncio.wait_for(ev.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            self._waiters.discard(ev)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._ws_clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._ws_clients.discard(ws)

    async def broadcast(self, event_type: str, state_payload: dict[str, Any]) -> None:
        self.notify_change()
        if not self._ws_clients:
            return
        message = {"type": event_type, "version": self._version, "state": state_payload}
        stale: list[WebSocket] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._ws_clients.discard(ws)


def _extract_token(
    x_swarm_token: str | None = None,
    authorization: str | None = None,
) -> str | None:
    if x_swarm_token:
        return x_swarm_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def create_app(config: HubConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    db = SwarmDB(cfg.db_path, default_policy=cfg.routing_policy, lease_seconds=cfg.lease_seconds)  # type: ignore[arg-type]
    git_sync = GitSyncManager(
        repo_dir=cfg.repo_dir,
        worktree_dir=cfg.worktree_dir,
        base_branch=cfg.base_branch,
        auto_push=cfg.auto_push,
        git_ssh_command=cfg.git_ssh_command,
    )
    broker = LiveBroker()
    secret_slug = cfg.dashboard_path.strip("/")
    stealth_mode = bool(secret_slug)

    app = FastAPI(
        title="Cloud Swarm Hub",
        version="1.0.0",
        docs_url=None if stealth_mode else "/docs",
        redoc_url=None if stealth_mode else "/redoc",
        openapi_url=None if stealth_mode else "/openapi.json",
    )
    app.state.config = cfg
    app.state.db = db
    app.state.git_sync = git_sync
    app.state.broker = broker

    def require_auth(
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> None:
        provided = _extract_token(x_swarm_token, authorization)
        if not provided or not secrets.compare_digest(provided, cfg.api_token):
            raise HTTPException(status_code=401, detail="Invalid or missing SWARM_API_TOKEN.")

    def build_state_snapshot() -> dict[str, Any]:
        db.reclaim_expired_leases()
        return {
            "routing_policy": db.get_routing_policy(),
            "repo_configured": git_sync.is_configured(),
            "goals": [g.model_dump() for g in db.list_goals()],
            "nodes": [n.model_dump() for n in db.list_nodes()],
            "tasks": [t.model_dump() for t in db.list_tasks()],
            "bundles": [b.model_dump() for b in db.list_bundles(limit=30)],
            "messages": [m.model_dump() for m in db.list_messages(limit=120)],
        }

    # ---------- Static Dashboard (Secret URL Path when SWARM_DASHBOARD_PATH is set) ----------
    static_mount = f"/{secret_slug}/static" if stealth_mode else "/static"
    if DASHBOARD_DIR.exists():
        app.mount(static_mount, StaticFiles(directory=str(DASHBOARD_DIR)), name="static")

    def render_dashboard_html() -> HTMLResponse:
        index_path = DASHBOARD_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Dashboard not installed.")
        html = index_path.read_text(encoding="utf-8")
        if stealth_mode:
            html = html.replace('href="/static/', f'href="/{secret_slug}/static/')
            html = html.replace('src="/static/', f'src="/{secret_slug}/static/')
        return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

    if stealth_mode:
        @app.get(f"/{secret_slug}")
        @app.get(f"/{secret_slug}/")
        async def secret_dashboard() -> HTMLResponse:
            return render_dashboard_html()
    else:
        @app.get("/")
        async def index() -> HTMLResponse:
            return render_dashboard_html()

    @app.get("/health")
    async def health(
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if stealth_mode:
            provided = _extract_token(x_swarm_token, authorization)
            if not provided or not secrets.compare_digest(provided, cfg.api_token):
                raise HTTPException(status_code=404, detail="Not Found")
        return {
            "status": "ok",
            "version": "1.0.0",
            "routing_policy": db.get_routing_policy(),
            "repo_configured": git_sync.is_configured(),
        }

    # ---------- State & Routing Policy ----------
    @app.get("/api/state", dependencies=[Depends(require_auth)])
    async def get_state() -> dict[str, Any]:
        return build_state_snapshot()

    @app.patch("/api/policy", dependencies=[Depends(require_auth)])
    async def update_policy(req: PolicyUpdateRequest) -> dict[str, Any]:
        policy = db.set_routing_policy(req.routing_policy)
        await broker.broadcast("policy_updated", build_state_snapshot())
        return {"routing_policy": policy}

    # ---------- Goals ----------
    @app.post("/api/goals", dependencies=[Depends(require_auth)])
    async def create_goal(req: GoalCreateRequest) -> dict[str, Any]:
        goal = db.create_goal(req.title, req.description, req.repo_url)
        await broker.broadcast("goal_created", build_state_snapshot())
        return goal.model_dump()

    @app.get("/api/goals", dependencies=[Depends(require_auth)])
    async def list_goals() -> list[dict[str, Any]]:
        return [g.model_dump() for g in db.list_goals()]

    @app.patch("/api/goals/{goal_id}", dependencies=[Depends(require_auth)])
    async def update_goal(goal_id: str, status: str = Query(..., pattern="^(active|completed|paused)$")) -> dict[str, Any]:
        updated = db.update_goal_status(goal_id, status)
        if not updated:
            raise HTTPException(status_code=404, detail="Goal not found.")
        await broker.broadcast("goal_updated", build_state_snapshot())
        return updated.model_dump()

    # ---------- Nodes & Auto-Roster ----------
    @app.post("/api/nodes/register", dependencies=[Depends(require_auth)])
    async def register_node(req: NodeRegisterRequest) -> dict[str, Any]:
        node = db.register_node(req)
        await broker.broadcast("node_registered", build_state_snapshot())
        return node.model_dump()

    @app.get("/api/nodes", dependencies=[Depends(require_auth)])
    async def list_nodes() -> list[dict[str, Any]]:
        return [n.model_dump() for n in db.list_nodes()]

    @app.post("/api/nodes/{node_id}/heartbeat", dependencies=[Depends(require_auth)])
    async def heartbeat(node_id: str, req: HeartbeatRequest | None = None) -> dict[str, Any]:
        body = req or HeartbeatRequest()
        node = db.heartbeat(node_id, status=body.status, extend_lease=body.extend_lease)
        if not node:
            raise HTTPException(status_code=404, detail="Node not found.")
        return node.model_dump()

    @app.post("/api/nodes/{node_id}/quota_exhausted", dependencies=[Depends(require_auth)])
    async def quota_exhausted(node_id: str, req: QuotaExhaustedRequest | None = None) -> dict[str, Any]:
        body = req or QuotaExhaustedRequest()
        try:
            result = handle_quota_exhausted(db, node_id, reason=body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await broker.broadcast("failover", build_state_snapshot())
        return result

    # ---------- Tasks ----------
    @app.post("/api/tasks", dependencies=[Depends(require_auth)])
    async def create_tasks(req: TaskBulkCreateRequest) -> dict[str, Any]:
        try:
            tasks = db.create_tasks_bulk(req.goal_id, req.created_by, req.tasks)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await broker.broadcast("tasks_created", build_state_snapshot())
        return {"tasks": [t.model_dump() for t in tasks]}

    @app.get("/api/tasks", dependencies=[Depends(require_auth)])
    async def list_tasks(
        goal_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        db.reclaim_expired_leases()
        return [t.model_dump() for t in db.list_tasks(goal_id=goal_id, status=status)]

    @app.patch("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
    async def update_task(task_id: str, req: TaskUpdateRequest) -> dict[str, Any]:
        updated = db.update_task(
            task_id=task_id,
            status=req.status,
            branch_name=req.branch_name,
            result_summary=req.result_summary,
            feedback=req.feedback,
            assigned_to=req.assigned_to,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Task not found.")
        await broker.broadcast("task_updated", build_state_snapshot())
        return updated.model_dump()

    # ---------- Smart Work Claim & Reactive Long-Poll ----------
    @app.get("/api/next", dependencies=[Depends(require_auth)])
    async def get_next(
        agent_id: str = Query(...),
        mode: str = Query(default="auto", pattern="^(auto|single|batch)$"),
        include_workspace: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            res = claim_next_work(
                db=db,
                agent_id=agent_id,
                mode=mode,
                include_workspace=include_workspace,
                git_sync=git_sync,
                claim=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if res.actionable:
            await broker.broadcast("work_claimed", build_state_snapshot())
        return res.model_dump()

    @app.get("/api/wait/{agent_id}", dependencies=[Depends(require_auth)])
    async def wait_for_turn(
        agent_id: str,
        timeout: int = Query(default=25, ge=1, le=55),
        mode: str = Query(default="auto", pattern="^(auto|single|batch)$"),
        include_workspace: bool = Query(default=False),
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            version_before = broker.version
            try:
                res = claim_next_work(
                    db=db,
                    agent_id=agent_id,
                    mode=mode,
                    include_workspace=include_workspace,
                    git_sync=git_sync,
                    claim=True,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if res.actionable or res.reason == "quota_exhausted":
                if res.actionable:
                    await broker.broadcast("work_claimed", build_state_snapshot())
                return res.model_dump()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return res.model_dump()

            await broker.wait_for_change(version_before, timeout=min(remaining, 10.0))

    # ---------- Muse Full-Coding Bundles & Workspace Snapshot ----------
    @app.post("/api/submit_bundle", dependencies=[Depends(require_auth)])
    async def submit_bundle(req: BundleSubmissionRequest) -> dict[str, Any]:
        owned_paths: list[str] = []
        for tid in req.task_ids:
            task = db.get_task(tid)
            if not task:
                raise HTTPException(status_code=404, detail=f"Task '{tid}' not found.")
            owned_paths.extend(task.owned_paths)

        bundle_id = short_id("bundle")
        try:
            apply_res = git_sync.apply_bundle(
                bundle_id=bundle_id,
                agent_id=req.agent_id,
                task_ids=req.task_ids,
                summary=req.summary,
                files=req.files,
                owned_paths=owned_paths,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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
        await broker.broadcast("bundle_submitted", build_state_snapshot())
        return record.model_dump()

    @app.get("/api/bundles", dependencies=[Depends(require_auth)])
    async def list_bundles(limit: int = Query(default=30, ge=1, le=200)) -> list[dict[str, Any]]:
        return [b.model_dump() for b in db.list_bundles(limit=limit)]

    @app.get("/api/workspace/snapshot", dependencies=[Depends(require_auth)])
    async def workspace_snapshot() -> dict[str, Any]:
        snap = git_sync.export_workspace_snapshot()
        if snap is None:
            return {"configured": False, "workspace": None}
        return {"configured": True, "workspace": snap.model_dump()}

    # ---------- Shared Board Messages ----------
    @app.post("/api/messages", dependencies=[Depends(require_auth)])
    async def post_message(req: BoardMessageCreateRequest) -> dict[str, Any]:
        msg = db.post_message(
            sender_id=req.sender_id,
            content=req.content,
            recipient_id=req.recipient_id,
            kind=req.kind,
        )
        await broker.broadcast("message_posted", build_state_snapshot())
        return msg.model_dump()

    @app.get("/api/messages", dependencies=[Depends(require_auth)])
    async def list_messages(limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
        return [m.model_dump() for m in db.list_messages(limit=limit)]

    # ---------- Live Role Swap ----------
    @app.post("/api/roles/swap", dependencies=[Depends(require_auth)])
    async def swap_roles(req: RoleSwapRequest) -> dict[str, Any]:
        try:
            nodes = db.swap_roles(req.node_a, req.node_b, req.new_role)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await broker.broadcast("roles_swapped", build_state_snapshot())
        return {"nodes": [n.model_dump() for n in nodes]}

    # ---------- Remote MCP Endpoint ----------
    @app.post("/mcp", dependencies=[Depends(require_auth)])
    async def mcp_endpoint(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc
        response, changed = handle_mcp_request(payload, db=db, git_sync=git_sync)
        if changed:
            await broker.broadcast("mcp_action", build_state_snapshot())
        return JSONResponse(content=response)

    # ---------- Live Dashboard WebSocket ----------
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket, token: str | None = Query(default=None)) -> None:
        header_token = _extract_token(
            ws.headers.get("x-swarm-token"),
            ws.headers.get("authorization"),
        )
        effective = token or header_token
        if not effective or not secrets.compare_digest(effective, cfg.api_token):
            await ws.close(code=4401)
            return

        await broker.connect(ws)
        try:
            await ws.send_json({"type": "snapshot", "version": broker.version, "state": build_state_snapshot()})
            while True:
                # Keepalive / optional ping from client
                text = await ws.receive_text()
                if text == "ping":
                    await ws.send_json({"type": "pong"})
        except WebSocketDisconnect:
            broker.disconnect(ws)
        except Exception:
            broker.disconnect(ws)

    return app


app = create_app()
