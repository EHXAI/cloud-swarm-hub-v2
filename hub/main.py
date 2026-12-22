"""FastAPI application for Cloud Swarm Hub v2: REST API, targeted wake broker, async reaper, WebSocket live feed, MCP, and Dashboard."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from hub.cinema import CinemaService
from hub.config import HubConfig, load_config
from hub.db import SwarmDB, short_id
from hub.git_sync import GitSyncManager
from hub.mcp_server import handle_mcp_request
from hub.media_store import MediaStore
from hub.models import (
    BoardMessageCreateRequest,
    BundleSubmissionRequest,
    CinemaAccountBudgetRequest,
    CinemaAttemptReconcileRequest,
    CinemaEditRequest,
    CinemaGenerateRequest,
    CinemaImportRequest,
    CinemaPermitConsumeRequest,
    CinemaPlanRequest,
    CinemaProjectPolicyUpdateRequest,
    CinemaShotActionRequest,
    CinemaTokenCreateRequest,
    CinemaUsageObservationRequest,
    CollaborationModeUpdateRequest,
    ContextEntryRequest,
    DeliveryAckRequest,
    GoalCreateRequest,
    HeartbeatRequest,
    JoinPromptRequest,
    JoinPromptResponse,
    MediaPushChunkRequest,
    MediaPushCompleteRequest,
    MediaPushInitRequest,
    NodeProbeRequest,
    NodeRegisterRequest,
    NodeUpdateRequest,
    PolicyUpdateRequest,
    QuotaExhaustedRequest,
    RoleSwapRequest,
    TaskBulkCreateRequest,
    TaskUpdateRequest,
    TaskVerifyRequest,
    VideoCooldownRequest,
)
from hub.router import claim_next_work, handle_quota_exhausted

DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"

# WebSocket / realtime tuning (module-level so tests can monkeypatch short values).
WS_PING_INTERVAL_SECONDS = 20.0
WS_MAX_MISSED_PINGS = 3
BROADCAST_SEND_TIMEOUT_SECONDS = 2.5
REPO_INFO_CACHE_TTL_SECONDS = 3.0
SSE_KEEPALIVE_SECONDS = 15.0


class LiveBroker:
    """Manages WebSocket broadcasts and targeted zero-delay wake notifications for sleeping agents."""

    ROLE_TARGETS = frozenset({"coordinator", "coder", "verifier"})

    def __init__(self) -> None:
        self._ws_clients: set[WebSocket] = set()
        self._version: int = 0
        self._waiters: set[asyncio.Event] = set()
        self._channel_versions: dict[str, int] = {}
        self._channel_waiters: dict[str, set[asyncio.Event]] = {}

    @property
    def version(self) -> int:
        return self._version

    def _normalize_target_channel(self, target: str) -> str:
        t = target.strip().lower().lstrip("@")
        if t == "all":
            return "all"
        if t.startswith(("agent:", "role:")):
            return t
        if t in self.ROLE_TARGETS:
            return f"role:{t}"
        return f"agent:{t}"

    def notify_targets(self, targets: set[str] | None = None) -> None:
        self._version += 1
        for ev in list(self._waiters):
            ev.set()

        if targets is None:
            self._channel_versions["all"] = self._version
            for waiters in list(self._channel_waiters.values()):
                for ev in list(waiters):
                    ev.set()
            return

        channels = {self._normalize_target_channel(t) for t in targets if t and t.strip()}
        if "all" in channels:
            self._channel_versions["all"] = self._version
            for waiters in list(self._channel_waiters.values()):
                for ev in list(waiters):
                    ev.set()
            return

        for ch in channels:
            self._channel_versions[ch] = self._version
            for ev in list(self._channel_waiters.get(ch, ())):
                ev.set()

    def notify_change(self) -> None:
        self.notify_targets(targets=None)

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

    async def wait_for_agent(
        self,
        agent_id: str,
        role: str,
        since_version: int,
        timeout: float,
    ) -> bool:
        my_channels = {
            f"agent:{agent_id.strip().lower()}",
            f"role:{role.strip().lower()}",
            "all",
        }
        if any(self._channel_versions.get(ch, 0) > since_version for ch in my_channels):
            return True

        ev = asyncio.Event()
        for ch in my_channels:
            self._channel_waiters.setdefault(ch, set()).add(ev)
        try:
            if any(self._channel_versions.get(ch, 0) > since_version for ch in my_channels):
                return True
            await asyncio.wait_for(ev.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            for ch in my_channels:
                bucket = self._channel_waiters.get(ch)
                if bucket is not None:
                    bucket.discard(ev)
                    if not bucket:
                        self._channel_waiters.pop(ch, None)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._ws_clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._ws_clients.discard(ws)

    async def broadcast(
        self,
        event_type: str,
        state_payload: dict[str, Any],
        targets: set[str] | None = None,
    ) -> None:
        self.notify_targets(targets=targets)
        if not self._ws_clients:
            return
        message = {"type": event_type, "version": self._version, "state": state_payload}
        clients = list(self._ws_clients)

        async def _send(ws: WebSocket) -> None:
            await asyncio.wait_for(
                ws.send_json(message), timeout=BROADCAST_SEND_TIMEOUT_SECONDS
            )

        results = await asyncio.gather(
            *(_send(ws) for ws in clients), return_exceptions=True
        )
        for ws, result in zip(clients, results):
            if isinstance(result, BaseException):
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


def _build_join_prompt(req: JoinPromptRequest, cfg: HubConfig) -> JoinPromptResponse:
    ssh_target = os.environ.get("SWARM_SSH_TARGET", "").strip()
    if not ssh_target:
        host_hint = os.environ.get("SWARM_PUBLIC_HOST", "").strip()
        if not host_hint:
            host_hint = cfg.host if cfg.host not in ("0.0.0.0", "127.0.0.1", "") else "<VPS_IP>"
        ssh_target = f"swarm@{host_hint}"

    tier = req.tier or ("fast" if req.provider == "muse" else "high")
    max_slots_arg = f" --max-slots {req.max_slots}" if req.max_slots is not None else ""
    model_arg = f" --model {req.model_name}" if req.model_name else ""
    verifier_score_arg = (
        f" --verifier-score {req.verifier_score}" if req.verifier_score is not None else ""
    )
    model_score_args = f"{model_arg}{verifier_score_arg}"

    if req.provider == "muse":
        slots = req.max_slots if req.max_slots is not None else 1
        cli_snippet = (
            f"python3 skills/swarm-teamwork/scripts/swarm_client.py register "
            f"--id {req.agent_id} --provider muse --tier {tier} --role {req.role} --max-slots {slots}{model_score_args}"
        )
        prompt = (
            "Join the Cloud Swarm Hub as a full-feature Coder using the `swarm-teamwork` skill, and run in a persistent autonomous loop.\n\n"
            "1. Ensure `skills/swarm-teamwork/scripts/muse_workspace.py` exists locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).\n"
            "2. Export connection parameters:\n"
            f'   export SWARM_SSH_TARGET="{ssh_target}"\n'
            '   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"\n'
            f"3. Register with `--id {req.agent_id}`:\n"
            f"   {cli_snippet}\n"
            '   export SWARM_AGENT_ID="<id returned by register>"\n'
            "4. Loop forever: run `python3 <scripts>/swarm_wait.py --agent \"$SWARM_AGENT_ID\" --mode single --auto-ack`, "
            "pull snapshot via `muse_workspace.py pull --agent \"$SWARM_AGENT_ID\" --workdir ./muse_work`, "
            "check `context-list`, implement strictly inside `owned_paths`, test locally, and deliver via `muse_workspace.py push`."
        )
    elif req.provider in ("claude", "gpt", "custom"):
        cli_snippet = (
            f"python3 skills/swarm-teamwork/scripts/swarm_client.py register "
            f"--id {req.agent_id} --provider {req.provider} --tier {tier} --role {req.role}{max_slots_arg}{model_score_args}"
        )
        prompt = (
            "Connect to the `cloud-swarm-hub` MCP server (or CLI via Locked SSH-RPC) using the `swarm-teamwork` skill.\n"
            f'1. Call `register_node` with `id: "{req.agent_id}"`, `provider: "{req.provider}"`, `tier: "{tier}"`, `role: "{req.role}"` '
            f"(or run `{cli_snippet}`) and record your allocated agent ID.\n"
            "2. Loop: call `get_next_work`, check `get_context`, work strictly within `owned_paths`, call `ack_delivery` when `delivery_id` is present, "
            "and use `post_message` (`@coordinator` / `@verifier`) to collaborate."
        )
    else:
        cli_snippet = (
            f"python3 skills/swarm-teamwork/scripts/swarm_client.py register "
            f"--id {req.agent_id} --provider {req.provider} --tier {tier} --role {req.role}{max_slots_arg}{model_score_args}"
        )
        prompt = (
            "/goal\n"
            "Join the Cloud Swarm Hub using the `swarm-teamwork` skill.\n\n"
            "1. Ensure `skills/swarm-teamwork/scripts/swarm_client.py` exists locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).\n"
            "2. Export connection parameters:\n"
            f'   export SWARM_SSH_TARGET="{ssh_target}"\n'
            '   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"\n'
            f'   export SWARM_PROVIDER="{req.provider}"\n'
            f'   export SWARM_ROLE="{req.role}"\n'
            f"3. Register (`{cli_snippet}`), export the returned `id` as `SWARM_AGENT_ID`, and read ONLY the playbook matching your assigned `role`.\n"
            "4. Check `context-list`, work strictly inside `owned_paths` on isolated `swarm/<agent>/<task>` branches, and coordinate via `@coordinator` / `@verifier`.\n"
            '5. Whenever idle or after submitting work, run `python3 <scripts>/swarm_wait.py --agent "$SWARM_AGENT_ID" --auto-ack` in the background and end your turn immediately.'
        )

    return JoinPromptResponse(
        provider=req.provider,
        role=req.role,
        agent_id=req.agent_id,
        prompt=prompt,
        cli_snippet=cli_snippet,
    )


def create_app(config: HubConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    db = SwarmDB(
        cfg.db_path,
        default_policy=cfg.routing_policy,  # type: ignore[arg-type]
        lease_seconds=cfg.lease_seconds,
        offline_after_seconds=cfg.offline_after_seconds,
        bundle_offline_after_seconds=cfg.bundle_offline_after_seconds,
        ack_timeout_seconds=cfg.ack_timeout_seconds,
        verifier_ratio=cfg.verifier_ratio,
    )
    git_sync = GitSyncManager(
        repo_dir=cfg.repo_dir,
        worktree_dir=cfg.worktree_dir,
        base_branch=cfg.base_branch,
        auto_push=cfg.auto_push,
        git_ssh_command=cfg.git_ssh_command,
    )
    media_store = MediaStore(
        cfg.media_dir,
        max_media_bytes=cfg.max_media_bytes,
    )
    cinema = CinemaService(
        db=db,
        media_store=media_store,
        upload_ticket_ttl_seconds=cfg.upload_ticket_ttl_seconds,
        download_ticket_ttl_seconds=cfg.download_ticket_ttl_seconds,
        static_cinema_token=cfg.cinema_api_token,
        default_account_window_seconds=cfg.default_account_budget_window_seconds,
        default_account_max_attempts=cfg.default_account_max_attempts,
    )
    broker = LiveBroker()
    secret_slug = cfg.dashboard_path.strip("/")
    stealth_mode = bool(secret_slug)

    def _run_reclaim_cycle() -> bool:
        r1 = db.reclaim_unacked_deliveries()
        r2 = db.reclaim_expired_leases()
        r3 = db.reclaim_stale_nodes()
        return bool(r1 or r2 or r3)

    _repo_info_cache: dict[str, Any] = {"at": 0.0, "value": None}
    _repo_info_lock = threading.Lock()

    def _cached_repo_info() -> Any:
        now = time.monotonic()
        with _repo_info_lock:
            if (
                _repo_info_cache["value"] is not None
                and now - _repo_info_cache["at"] < REPO_INFO_CACHE_TTL_SECONDS
            ):
                return _repo_info_cache["value"]
            value = git_sync.repo_info()
            _repo_info_cache["at"] = now
            _repo_info_cache["value"] = value
            return value

    def build_state_snapshot() -> dict[str, Any]:
        _run_reclaim_cycle()
        repo_configured = git_sync.is_configured()
        return {
            "version": broker.version,
            "routing_policy": db.get_routing_policy(),
            "collaboration_mode": db.get_collaboration_mode(),
            "swarm_sizing": db.get_swarm_sizing().model_dump(),
            "repo_configured": repo_configured,
            "repo_info": _cached_repo_info(),
            "goals": [g.model_dump() for g in db.list_goals()],
            "nodes": [n.model_dump() for n in db.list_nodes()],
            "tasks": [t.model_dump() for t in db.list_tasks()],
            "bundles": [b.model_dump() for b in db.list_bundles(limit=30)],
            "messages": [m.model_dump() for m in db.list_messages(limit=120)],
            "context": [c.model_dump() for c in db.list_context()],
            # v5 Page 14: Lightweight Cinema summaries only (IDs, progress, metering — NEVER files, tickets, or permits).
            "cinema_projects": [
                p.model_dump()
                for p in cinema.list_projects(caller_owner_id="admin", is_admin=True)
            ],
            "cinema_account_budgets": [
                b.model_dump() for b in cinema.list_account_budgets()
            ],
            "metrics": db.get_metrics(repo_configured).model_dump(),
        }

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async def _reaper_loop() -> None:
            while True:
                await asyncio.sleep(30.0)
                try:
                    changed = await asyncio.to_thread(_run_reclaim_cycle)
                    if changed:
                        snap = await asyncio.to_thread(build_state_snapshot)
                        await broker.broadcast(
                            "reaper_reclaimed",
                            snap,
                            targets={"coordinator", "coder", "verifier"},
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

        reaper_task = asyncio.create_task(_reaper_loop())
        try:
            yield
        finally:
            reaper_task.cancel()
            try:
                await reaper_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="Cloud Swarm Hub",
        version="5.0.0",
        docs_url=None if stealth_mode else "/docs",
        redoc_url=None if stealth_mode else "/redoc",
        openapi_url=None if stealth_mode else "/openapi.json",
        lifespan=lifespan,
    )

    class _SSESafeGZipMiddleware:
        """Apply GZip compression to normal HTTP responses while bypassing SSE and binary media streams."""

        def __init__(self, asgi_app: Any, minimum_size: int = 500) -> None:
            self.raw_app = asgi_app
            self.gzip_app = GZipMiddleware(asgi_app, minimum_size=minimum_size)

        async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
            path = scope.get("path", "") if scope.get("type") == "http" else ""
            if path.endswith("/api/events") or "/api/cinema/media/" in path:
                await self.raw_app(scope, receive, send)
                return
            await self.gzip_app(scope, receive, send)

    app.add_middleware(_SSESafeGZipMiddleware, minimum_size=500)
    app.state.config = cfg
    app.state.db = db
    app.state.git_sync = git_sync
    app.state.media_store = media_store
    app.state.cinema = cinema
    app.state.broker = broker

    def require_auth(
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> None:
        provided = _extract_token(x_swarm_token, authorization)
        if not provided or not secrets.compare_digest(provided, cfg.api_token):
            raise HTTPException(status_code=401, detail="Invalid or missing SWARM_API_TOKEN.")

    def _resolve_token_identity(provided: str | None) -> dict[str, Any] | None:
        if not provided:
            return None
        if secrets.compare_digest(provided, cfg.api_token):
            return {
                "scope": "admin",
                "owner_id": "admin",
                "is_admin": True,
                "max_generation_budget": "cinematic",
            }
        return cinema.resolve_cinema_token(provided)

    def resolve_cinema_auth(
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        provided = _extract_token(x_swarm_token, authorization)
        identity = _resolve_token_identity(provided)
        if not identity:
            raise HTTPException(
                status_code=401,
                detail="Invalid or missing SWARM_API_TOKEN / Cinema token.",
            )
        return identity

    def _cinema_http_exc(exc: Exception) -> HTTPException:
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=403, detail=str(exc))
        msg = str(exc)
        if "not found" in msg.lower():
            return HTTPException(status_code=404, detail=msg)
        return HTTPException(status_code=400, detail=msg)

    class _RevalidateStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope: Any) -> Any:
            resp = await super().get_response(path, scope)
            resp.headers["Cache-Control"] = "no-cache"
            return resp

    # ---------- Static Dashboard (Secret URL Path when SWARM_DASHBOARD_PATH is set) ----------
    static_mount = f"/{secret_slug}/static" if stealth_mode else "/static"
    if DASHBOARD_DIR.exists():
        app.mount(static_mount, _RevalidateStaticFiles(directory=str(DASHBOARD_DIR)), name="static")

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
            "version": "2.0.0",
            "routing_policy": db.get_routing_policy(),
            "collaboration_mode": db.get_collaboration_mode(),
            "repo_configured": git_sync.is_configured(),
        }

    # ---------- State, Metrics & Routing Policy ----------
    @app.get("/api/state", dependencies=[Depends(require_auth)])
    async def get_state(
        since_version: int | None = Query(default=None),
    ) -> dict[str, Any]:
        if since_version is not None:
            changed = await asyncio.to_thread(_run_reclaim_cycle)
            if changed:
                broker.notify_targets(set())
            if since_version >= broker.version:
                return {"unchanged": True, "version": broker.version}
        return await asyncio.to_thread(build_state_snapshot)

    @app.get("/api/events")
    async def get_events(
        request: Request,
        token: str | None = Query(default=None),
        once: bool = Query(default=False),
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> StreamingResponse:
        provided = token or _extract_token(x_swarm_token, authorization)
        if not provided or not secrets.compare_digest(provided, cfg.api_token):
            raise HTTPException(status_code=401, detail="Invalid or missing SWARM_API_TOKEN.")

        async def _event_stream():
            snap = await asyncio.to_thread(build_state_snapshot)
            last_version = broker.version
            payload = {"type": "snapshot", "version": last_version, "state": snap}
            yield f"event: snapshot\ndata: {json.dumps(payload)}\n\n"
            if once:
                return
            while not await request.is_disconnected():
                changed = await broker.wait_for_change(
                    last_version, timeout=SSE_KEEPALIVE_SECONDS
                )
                if await request.is_disconnected():
                    break
                if changed:
                    snap = await asyncio.to_thread(build_state_snapshot)
                    last_version = broker.version
                    payload = {"type": "state", "version": last_version, "state": snap}
                    yield f"event: state\ndata: {json.dumps(payload)}\n\n"
                else:
                    yield ": keepalive\n\n"

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/events/poll", dependencies=[Depends(require_auth)])
    async def poll_events(since_version: int = Query(default=-1)) -> dict[str, Any]:
        current_version = broker.version
        if since_version >= 0 and current_version == since_version:
            return {"changed": False, "version": current_version}
        snap = await asyncio.to_thread(build_state_snapshot)
        return {"changed": True, "version": broker.version, "state": snap}

    @app.get("/api/metrics", dependencies=[Depends(require_auth)])
    async def get_metrics() -> dict[str, Any]:
        metrics = await asyncio.to_thread(db.get_metrics, git_sync.is_configured())
        return metrics.model_dump()

    @app.patch("/api/policy", dependencies=[Depends(require_auth)])
    async def update_policy(req: PolicyUpdateRequest) -> dict[str, Any]:
        policy = await asyncio.to_thread(db.set_routing_policy, req.routing_policy)
        await broker.broadcast(
            "policy_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coder", "coordinator"},
        )
        return {"routing_policy": policy}

    @app.patch("/api/collaboration-mode", dependencies=[Depends(require_auth)])
    async def update_collaboration_mode(req: CollaborationModeUpdateRequest) -> dict[str, Any]:
        try:
            mode = await asyncio.to_thread(db.set_collaboration_mode, req.collaboration_mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await broker.broadcast(
            "collaboration_mode_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder", "verifier"},
        )
        sizing = await asyncio.to_thread(db.get_swarm_sizing)
        return {"collaboration_mode": mode, "swarm_sizing": sizing.model_dump()}

    # ---------- Goals ----------
    @app.post("/api/goals", dependencies=[Depends(require_auth)])
    async def create_goal(req: GoalCreateRequest) -> dict[str, Any]:
        goal = await asyncio.to_thread(
            db.create_goal,
            req.title,
            req.description,
            req.repo_url,
            domain=req.domain,
            owner_id=req.owner_id,
            cinema_project_id=req.cinema_project_id,
        )
        await broker.broadcast(
            "goal_created",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator"},
        )
        return goal.model_dump()

    @app.get("/api/goals", dependencies=[Depends(require_auth)])
    async def list_goals() -> list[dict[str, Any]]:
        goals = await asyncio.to_thread(db.list_goals)
        return [g.model_dump() for g in goals]

    @app.patch("/api/goals/{goal_id}", dependencies=[Depends(require_auth)])
    async def update_goal(goal_id: str, status: str = Query(..., pattern="^(active|completed|paused)$")) -> dict[str, Any]:
        updated = await asyncio.to_thread(db.update_goal_status, goal_id, status)
        if not updated:
            raise HTTPException(status_code=404, detail="Goal not found.")
        await broker.broadcast(
            "goal_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator"},
        )
        return updated.model_dump()

    # ---------- Nodes, Auto-Roster, Drain & Join Prompts ----------
    @app.post("/api/nodes/register", dependencies=[Depends(require_auth)])
    async def register_node(req: NodeRegisterRequest) -> dict[str, Any]:
        node = await asyncio.to_thread(db.register_node, req)
        await broker.broadcast(
            "node_registered",
            await asyncio.to_thread(build_state_snapshot),
            targets={node.id},
        )
        return node.model_dump()

    @app.get("/api/nodes", dependencies=[Depends(require_auth)])
    async def list_nodes() -> list[dict[str, Any]]:
        nodes = await asyncio.to_thread(db.list_nodes)
        return [n.model_dump() for n in nodes]

    @app.patch("/api/nodes/{node_id}", dependencies=[Depends(require_auth)])
    async def update_node(node_id: str, req: NodeUpdateRequest) -> dict[str, Any]:
        try:
            node = await asyncio.to_thread(
                db.update_node,
                node_id=node_id,
                model_name=req.model_name,
                verifier_score=req.verifier_score,
                role=req.role,
                tier=req.tier,
                max_slots=req.max_slots,
                account_tag=req.account_tag,
                video_slots=req.video_slots,
                render_slots=req.render_slots,
                execution_env=req.execution_env,
                video_control_mode=req.video_control_mode,
                chat_policy=req.chat_policy,
                capabilities=req.capabilities,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not node:
            raise HTTPException(status_code=404, detail="Node not found.")
        await broker.broadcast(
            "node_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={node_id, "coordinator", "verifier"},
        )
        return node.model_dump()

    @app.delete("/api/nodes/{node_id}", dependencies=[Depends(require_auth)])
    async def delete_node(node_id: str) -> dict[str, bool]:
        deleted = await asyncio.to_thread(db.delete_node, node_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Node not found.")
        await broker.broadcast(
            "node_deleted",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder", "verifier"},
        )
        return {"deleted": True}

    @app.post("/api/nodes/{node_id}/drain", dependencies=[Depends(require_auth)])
    async def drain_node(node_id: str) -> dict[str, Any]:
        node = await asyncio.to_thread(db.set_node_status, node_id, "draining")
        if not node:
            raise HTTPException(status_code=404, detail="Node not found.")
        await broker.broadcast(
            "node_draining",
            await asyncio.to_thread(build_state_snapshot),
            targets={node_id},
        )
        return node.model_dump()

    @app.post("/api/nodes/{node_id}/heartbeat", dependencies=[Depends(require_auth)])
    async def heartbeat(node_id: str, req: HeartbeatRequest | None = None) -> dict[str, Any]:
        body = req or HeartbeatRequest()
        node = await asyncio.to_thread(db.heartbeat, node_id, status=body.status, extend_lease=body.extend_lease)
        if not node:
            raise HTTPException(status_code=404, detail="Node not found.")
        return node.model_dump()

    @app.post("/api/nodes/{node_id}/quota_exhausted", dependencies=[Depends(require_auth)])
    async def quota_exhausted(node_id: str, req: QuotaExhaustedRequest | None = None) -> dict[str, Any]:
        body = req or QuotaExhaustedRequest()
        try:
            result = await asyncio.to_thread(handle_quota_exhausted, db, node_id, reason=body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        targets: set[str] = {node_id}
        promoted = result.get("promoted_coordinator")
        if isinstance(promoted, str) and promoted:
            targets.add(promoted)
        if result.get("released_tasks"):
            targets.add("coder")
        await broker.broadcast("failover", await asyncio.to_thread(build_state_snapshot), targets=targets)
        return result

    @app.post("/api/nodes/{node_id}/video_cooldown", dependencies=[Depends(require_auth)])
    async def video_cooldown(node_id: str, req: VideoCooldownRequest | None = None) -> dict[str, Any]:
        body = req or VideoCooldownRequest()
        if body.cooldown_seconds is not None:
            effective_minutes = 0 if body.cooldown_seconds == 0 else max(1, (body.cooldown_seconds + 59) // 60)
        else:
            effective_minutes = body.cooldown_minutes
        try:
            result = await asyncio.to_thread(
                db.set_video_cooldown,
                node_id,
                reason=body.reason,
                cooldown_minutes=effective_minutes,
                clear=body.clear,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await broker.broadcast(
            "video_cooldown_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return result

    @app.post("/api/nodes/{node_id}/probe", dependencies=[Depends(require_auth)])
    async def record_node_probe(node_id: str, req: NodeProbeRequest) -> dict[str, Any]:
        try:
            node = await asyncio.to_thread(db.record_node_probe, node_id, req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await broker.broadcast(
            "node_probed",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", node_id},
        )
        return node.model_dump()

    @app.post("/api/join-prompt", dependencies=[Depends(require_auth)])
    async def join_prompt(req: JoinPromptRequest) -> dict[str, Any]:
        return _build_join_prompt(req, cfg).model_dump()

    # ---------- Delivery Acks ----------
    @app.post("/api/deliveries/ack", dependencies=[Depends(require_auth)])
    async def ack_delivery(req: DeliveryAckRequest) -> dict[str, bool]:
        acked = await asyncio.to_thread(db.ack_delivery, req.agent_id, req.delivery_id)
        if acked:
            await broker.broadcast(
                "delivery_acked",
                await asyncio.to_thread(build_state_snapshot),
                targets=set(),
            )
        return {"acked": acked}

    # ---------- Tasks ----------
    @app.post("/api/tasks", dependencies=[Depends(require_auth)])
    async def create_tasks(req: TaskBulkCreateRequest) -> dict[str, Any]:
        try:
            tasks = await asyncio.to_thread(
                db.create_tasks_bulk,
                req.goal_id,
                req.created_by,
                req.tasks,
                allow_same_wave_overlap=req.allow_same_wave_overlap,
            )
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg) from exc
        await broker.broadcast(
            "tasks_created",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coder"},
        )
        return {"tasks": [t.model_dump() for t in tasks]}

    @app.get("/api/tasks", dependencies=[Depends(require_auth)])
    async def list_tasks(
        goal_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        await asyncio.to_thread(db.reclaim_expired_leases)
        tasks = await asyncio.to_thread(db.list_tasks, goal_id=goal_id, status=status)
        return [t.model_dump() for t in tasks]

    @app.patch("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
    async def update_task(task_id: str, req: TaskUpdateRequest) -> dict[str, Any]:
        try:
            updated = await asyncio.to_thread(
                db.update_task,
                task_id=task_id,
                status=req.status,
                branch_name=req.branch_name,
                result_summary=req.result_summary,
                feedback=req.feedback,
                assigned_to=req.assigned_to,
                reviewer_id=req.reviewer_id,
                acceptance_criteria=req.acceptance_criteria,
                required_verify_score=req.required_verify_score,
                min_verify_passes=req.min_verify_passes,
                resolution_mode=req.resolution_mode,
                tie_break_verdict=req.tie_break_verdict,
                coordinator_id=req.coordinator_id,
                cinema_meta=req.cinema_meta,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Task not found.")

        targets: set[str] = set()
        if updated.status == "review":
            targets.update({"verifier", "coordinator"})
        elif updated.status == "failed":
            targets.add("coordinator")
            if updated.assigned_to:
                targets.add(updated.assigned_to)
        elif updated.status == "done":
            targets.update({"coder", "coordinator"})
        elif updated.status == "pending":
            targets.add("coder")
        else:
            targets.add("coordinator")

        await broker.broadcast("task_updated", await asyncio.to_thread(build_state_snapshot), targets=targets)
        return updated.model_dump()

    @app.post("/api/tasks/{task_id}/verify", dependencies=[Depends(require_auth)])
    async def verify_task(task_id: str, req: TaskVerifyRequest) -> dict[str, Any]:
        try:
            result = await asyncio.to_thread(db.submit_task_verification, task_id, req)
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg) from exc

        def _dump(value: Any) -> Any:
            return value.model_dump() if hasattr(value, "model_dump") else value

        wake_targets = result.get("wake_targets") or ["coordinator", "verifier"]
        await broker.broadcast(
            "task_verified",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(wake_targets),
        )
        return {
            "task": _dump(result["task"]),
            "verification": _dump(result["verification"]),
            "evaluation": _dump(result["evaluation"]),
        }

    @app.delete("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
    async def delete_task(task_id: str) -> dict[str, bool]:
        deleted = await asyncio.to_thread(db.delete_task, task_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Task not found.")
        await broker.broadcast(
            "task_deleted",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return {"deleted": True}

    # ---------- Smart Work Claim & Reactive Long-Poll ----------
    @app.get("/api/next", dependencies=[Depends(require_auth)])
    async def get_next(
        agent_id: str = Query(...),
        mode: str = Query(default="auto", pattern="^(auto|single|batch)$"),
        include_workspace: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(
                claim_next_work,
                db=db,
                agent_id=agent_id,
                mode=mode,
                include_workspace=include_workspace,
                git_sync=None,
                claim=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if res.actionable and include_workspace and git_sync.is_configured():
            res.workspace = await asyncio.to_thread(
                git_sync.export_workspace_snapshot,
                max_total_bytes=cfg.max_snapshot_bytes,
            )

        if res.actionable:
            await broker.broadcast(
                "work_claimed",
                await asyncio.to_thread(build_state_snapshot),
                targets=set(),
            )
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
                res = await asyncio.to_thread(
                    claim_next_work,
                    db=db,
                    agent_id=agent_id,
                    mode=mode,
                    include_workspace=include_workspace,
                    git_sync=None,
                    claim=True,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if res.actionable and include_workspace and git_sync.is_configured():
                res.workspace = await asyncio.to_thread(
                    git_sync.export_workspace_snapshot,
                    max_total_bytes=cfg.max_snapshot_bytes,
                )

            if res.actionable or res.reason == "quota_exhausted":
                if res.actionable:
                    await broker.broadcast(
                        "work_claimed",
                        await asyncio.to_thread(build_state_snapshot),
                        targets=set(),
                    )
                return res.model_dump()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return res.model_dump()

            await broker.wait_for_agent(
                agent_id=agent_id,
                role=res.role,
                since_version=version_before,
                timeout=min(remaining, 10.0),
            )

    # ---------- Muse Full-Coding Bundles & Workspace Snapshot ----------
    @app.post("/api/submit_bundle", dependencies=[Depends(require_auth)])
    async def submit_bundle(req: BundleSubmissionRequest) -> dict[str, Any]:
        owned_paths: list[str] = []
        for tid in req.task_ids:
            task = await asyncio.to_thread(db.get_task, tid)
            if not task:
                raise HTTPException(status_code=404, detail=f"Task '{tid}' not found.")
            owned_paths.extend(task.owned_paths)

        bundle_id = short_id("bundle")
        try:
            apply_res = await asyncio.to_thread(
                git_sync.apply_bundle,
                bundle_id=bundle_id,
                agent_id=req.agent_id,
                task_ids=req.task_ids,
                summary=req.summary,
                files=req.files,
                owned_paths=owned_paths,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        record = await asyncio.to_thread(
            db.record_bundle,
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
        targets = {"verifier", "coordinator"} if record.syntax_ok else {req.agent_id, "coordinator"}
        await broker.broadcast("bundle_submitted", await asyncio.to_thread(build_state_snapshot), targets=targets)
        return record.model_dump()

    @app.get("/api/bundles", dependencies=[Depends(require_auth)])
    async def list_bundles(limit: int = Query(default=30, ge=1, le=200)) -> list[dict[str, Any]]:
        bundles = await asyncio.to_thread(db.list_bundles, limit=limit)
        return [b.model_dump() for b in bundles]

    @app.get("/api/bundles/{bundle_id}", dependencies=[Depends(require_auth)])
    async def get_bundle(bundle_id: str) -> dict[str, Any]:
        bundle = await asyncio.to_thread(db.get_bundle_detail, bundle_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Bundle not found.")
        return bundle.model_dump()

    @app.get("/api/workspace/snapshot", dependencies=[Depends(require_auth)])
    async def workspace_snapshot(
        include_paths: str | None = Query(default=None),
    ) -> dict[str, Any]:
        paths = [p.strip() for p in include_paths.split(",") if p.strip()] if include_paths else None
        snap = await asyncio.to_thread(
            git_sync.export_workspace_snapshot,
            max_total_bytes=cfg.max_snapshot_bytes,
            include_paths=paths,
        )
        if snap is None:
            return {"configured": False, "workspace": None}
        return {"configured": True, "workspace": snap.model_dump()}

    # ---------- Shared Blackboard Context ----------
    @app.get("/api/context", dependencies=[Depends(require_auth)])
    async def list_context() -> list[dict[str, Any]]:
        entries = await asyncio.to_thread(db.list_context)
        return [c.model_dump() for c in entries]

    @app.get("/api/context/{key}", dependencies=[Depends(require_auth)])
    async def get_context_entry(key: str) -> dict[str, Any]:
        entry = await asyncio.to_thread(db.get_context, key)
        if not entry:
            raise HTTPException(status_code=404, detail="Context entry not found.")
        return entry.model_dump()

    @app.put("/api/context/{key}", dependencies=[Depends(require_auth)])
    async def set_context_entry(key: str, req: ContextEntryRequest) -> dict[str, Any]:
        entry = await asyncio.to_thread(db.set_context, key, req.value, req.updated_by)
        await broker.broadcast("context_updated", await asyncio.to_thread(build_state_snapshot), targets=set())
        return entry.model_dump()

    @app.delete("/api/context/{key}", dependencies=[Depends(require_auth)])
    async def delete_context_entry(key: str) -> dict[str, bool]:
        deleted = await asyncio.to_thread(db.delete_context, key)
        if not deleted:
            raise HTTPException(status_code=404, detail="Context entry not found.")
        await broker.broadcast("context_deleted", await asyncio.to_thread(build_state_snapshot), targets=set())
        return {"deleted": True}

    # ---------- Shared Board Messages ----------
    @app.post("/api/messages", dependencies=[Depends(require_auth)])
    async def post_message(req: BoardMessageCreateRequest) -> dict[str, Any]:
        msg = await asyncio.to_thread(
            db.post_message,
            sender_id=req.sender_id,
            content=req.content,
            recipient_id=req.recipient_id,
            kind=req.kind,
        )
        targets: set[str] = {m.strip().lower() for m in msg.mentions if m.strip()}
        if msg.recipient_id:
            targets.add(msg.recipient_id.strip().lower())
        await broker.broadcast("message_posted", await asyncio.to_thread(build_state_snapshot), targets=targets)
        return msg.model_dump()

    @app.get("/api/messages", dependencies=[Depends(require_auth)])
    async def list_messages(limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
        msgs = await asyncio.to_thread(db.list_messages, limit=limit)
        return [m.model_dump() for m in msgs]

    # ---------- Live Role Swap ----------
    @app.post("/api/roles/swap", dependencies=[Depends(require_auth)])
    async def swap_roles(req: RoleSwapRequest) -> dict[str, Any]:
        try:
            nodes = await asyncio.to_thread(db.swap_roles, req.node_a, req.node_b, req.new_role)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        targets: set[str] = {req.node_a}
        if req.node_b:
            targets.add(req.node_b)
        if req.new_role == "coordinator":
            targets.add("coordinator")
        await broker.broadcast("roles_swapped", await asyncio.to_thread(build_state_snapshot), targets=targets)
        return {"nodes": [n.model_dump() for n in nodes]}

    # ---------- Cinema Studio v3 & Media Store ----------
    @app.post("/api/cinema/tokens", dependencies=[Depends(require_auth)])
    async def create_cinema_token(req: CinemaTokenCreateRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(cinema.create_cinema_token, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.get("/api/cinema/tokens", dependencies=[Depends(require_auth)])
    async def list_cinema_tokens() -> list[dict[str, Any]]:
        tokens = await asyncio.to_thread(cinema.list_cinema_tokens)
        return [t.model_dump() for t in tokens]

    @app.delete("/api/cinema/tokens/{token_id}", dependencies=[Depends(require_auth)])
    async def revoke_cinema_token(token_id: str) -> dict[str, bool]:
        revoked = await asyncio.to_thread(cinema.revoke_cinema_token, token_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Cinema token not found.")
        return {"revoked": True}

    @app.post("/api/cinema/generate")
    async def cinema_generate(
        req: CinemaGenerateRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            project = await asyncio.to_thread(
                cinema.generate_video,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
                token_max_budget=auth.get("max_generation_budget", "economy"),
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_project_created",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator"},
        )
        return project.model_dump()

    # Owner-only Account Rolling-Window Budgets & Project Policy Controls (v5 Pages 4, 5, 8)
    @app.get("/api/cinema/accounts/budgets", dependencies=[Depends(require_auth)])
    async def cinema_list_account_budgets() -> list[dict[str, Any]]:
        budgets = await asyncio.to_thread(cinema.list_account_budgets)
        return [b.model_dump() for b in budgets]

    @app.get("/api/cinema/accounts/{account_tag}/budget", dependencies=[Depends(require_auth)])
    async def cinema_get_account_budget(account_tag: str) -> dict[str, Any]:
        rec = await asyncio.to_thread(cinema.get_account_budget, account_tag)
        return rec.model_dump()

    @app.put("/api/cinema/accounts/{account_tag}/budget", dependencies=[Depends(require_auth)])
    async def cinema_set_account_budget(
        account_tag: str, req: CinemaAccountBudgetRequest
    ) -> dict[str, Any]:
        try:
            rec = await asyncio.to_thread(cinema.set_account_budget, account_tag, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_account_budget_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return rec.model_dump()

    @app.patch("/api/cinema/projects/{project_id}/policy", dependencies=[Depends(require_auth)])
    async def cinema_update_project_policy(
        project_id: str, req: CinemaProjectPolicyUpdateRequest
    ) -> dict[str, Any]:
        try:
            proj = await asyncio.to_thread(cinema.update_project_policy, project_id, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_project_policy_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return proj.model_dump()

    @app.get("/api/cinema/projects/{project_id}/archive")
    async def cinema_project_archive(
        project_id: str,
        kind: str | None = Query(default=None),
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> list[dict[str, Any]]:
        try:
            assets = await asyncio.to_thread(
                cinema.search_project_archive,
                project_id,
                kind=kind,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
            return [a.model_dump() for a in assets]
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.post("/api/cinema/attempts/{attempt_id}/consume-permit", dependencies=[Depends(require_auth)])
    async def cinema_consume_permit(
        attempt_id: str, req: CinemaPermitConsumeRequest
    ) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(cinema.consume_take_permit, attempt_id, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_permit_consumed",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(),
        )
        return res

    @app.post("/api/cinema/attempts/{attempt_id}/reconcile", dependencies=[Depends(require_auth)])
    async def cinema_reconcile_attempt(
        attempt_id: str, req: CinemaAttemptReconcileRequest
    ) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(cinema.reconcile_take_attempt, attempt_id, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_attempt_reconciled",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return res

    @app.post("/api/cinema/usage-observations", dependencies=[Depends(require_auth)])
    async def cinema_record_usage_observation(
        req: CinemaUsageObservationRequest,
    ) -> dict[str, Any]:
        try:
            obs = await asyncio.to_thread(cinema.record_usage_observation, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_usage_observed",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(),
        )
        return obs.model_dump()

    @app.get("/api/cinema/usage-observations", dependencies=[Depends(require_auth)])
    async def cinema_list_usage_observations(
        account_tag: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        rows = await asyncio.to_thread(
            cinema.list_usage_observations,
            account_tag=account_tag,
            project_id=project_id,
            limit=limit,
        )
        return [r.model_dump() for r in rows]

    @app.post("/api/cinema/edit")
    async def cinema_edit(
        req: CinemaEditRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            project = await asyncio.to_thread(
                cinema.edit_video,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_edit_created",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return project.model_dump()

    @app.post("/api/cinema/import")
    async def cinema_import(
        req: CinemaImportRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(
                cinema.import_media,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_media_imported",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(),
        )
        return res

    @app.get("/api/cinema/projects")
    async def cinema_list_projects(
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> list[dict[str, Any]]:
        projects = await asyncio.to_thread(
            cinema.list_projects,
            caller_owner_id=auth["owner_id"],
            is_admin=auth["is_admin"],
        )
        return [p.model_dump() for p in projects]

    @app.get("/api/cinema/projects/{project_id}")
    async def cinema_project_status(
        project_id: str,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                cinema.get_project_status,
                project_id,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.get("/api/cinema/projects/{project_id}/result")
    async def cinema_project_result(
        project_id: str,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                cinema.get_project_result,
                project_id,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.post("/api/cinema/projects/{project_id}/cancel")
    async def cinema_project_cancel(
        project_id: str,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(
                cinema.cancel_project,
                project_id,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_project_cancelled",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return res

    @app.post("/api/cinema/projects/{project_id}/plan", dependencies=[Depends(require_auth)])
    async def cinema_plan_storyboard(project_id: str, req: CinemaPlanRequest) -> dict[str, Any]:
        try:
            project = await asyncio.to_thread(
                cinema.plan_storyboard,
                project_id,
                req,
                caller_owner_id="admin",
                is_admin=True,
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_storyboard_planned",
            await asyncio.to_thread(build_state_snapshot),
            targets={"coordinator", "coder"},
        )
        return project.model_dump()

    @app.post("/api/cinema/shots/{shot_id}/action", dependencies=[Depends(require_auth)])
    async def cinema_shot_action(shot_id: str, req: CinemaShotActionRequest) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(cinema.perform_shot_action, shot_id, req)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        targets: set[str] = {"coordinator"}
        if req.action in ("deliver_asset", "submit_assembly"):
            targets.add("verifier")
        elif req.action in ("submit_code_bundle", "select_concept"):
            targets.add("coder")
        await broker.broadcast(
            "cinema_shot_updated",
            await asyncio.to_thread(build_state_snapshot),
            targets=targets,
        )
        return res

    # Resumable Media Store endpoints (zero VPS rendering/probing)
    @app.post("/api/cinema/media/push/init")
    async def cinema_media_push_init(
        req: MediaPushInitRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                cinema.media_push_init,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.post("/api/cinema/media/push/chunk")
    async def cinema_media_push_chunk(
        req: MediaPushChunkRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                cinema.media_push_chunk,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.post("/api/cinema/media/push/complete")
    async def cinema_media_push_complete(
        req: MediaPushCompleteRequest,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            asset = await asyncio.to_thread(
                cinema.media_push_complete,
                req,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_media_ready",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(),
        )
        return asset.model_dump()

    @app.get("/api/cinema/media/{asset_id}/info")
    async def cinema_media_info(
        asset_id: str,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            asset = await asyncio.to_thread(
                cinema.media_info,
                asset_id,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
            return asset.model_dump()
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.get("/api/cinema/media/{asset_id}/chunk")
    async def cinema_media_pull_chunk(
        asset_id: str,
        offset: int = Query(default=0, ge=0),
        length: int = Query(default=524288, ge=1, le=2097152),
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                cinema.media_pull_chunk,
                asset_id,
                offset=offset,
                length=length,
                caller_owner_id=auth["owner_id"],
                is_admin=auth["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc

    @app.put("/api/cinema/media/upload/{ticket}")
    async def cinema_media_upload_ticket(
        ticket: str,
        request: Request,
        x_expected_sha256: str | None = Header(default=None),
    ) -> dict[str, Any]:
        cl_header = request.headers.get("content-length")
        if cl_header:
            try:
                if int(cl_header) > cfg.max_media_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Upload exceeds max_media_bytes ({cfg.max_media_bytes}).",
                    )
            except ValueError:
                pass
        raw = await request.body()
        if len(raw) > cfg.max_media_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds max_media_bytes ({cfg.max_media_bytes}).",
            )
        try:
            asset = await asyncio.to_thread(
                cinema.upload_via_ticket,
                ticket,
                raw,
                expected_sha256=x_expected_sha256,
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        await broker.broadcast(
            "cinema_media_uploaded",
            await asyncio.to_thread(build_state_snapshot),
            targets=set(),
        )
        return asset.model_dump()

    @app.get("/api/cinema/media/download/{ticket}")
    async def cinema_media_download_ticket(
        ticket: str,
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> FileResponse:
        try:
            path, asset = await asyncio.to_thread(cinema.resolve_download_ticket, ticket)
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        provided = _extract_token(x_swarm_token, authorization)
        if provided:
            identity = _resolve_token_identity(provided)
            if not identity:
                raise HTTPException(status_code=401, detail="Invalid token.")
            if not identity["is_admin"] and identity["owner_id"] != asset.owner_id:
                raise HTTPException(
                    status_code=403,
                    detail="Access denied: download ticket belongs to another Cinema project owner.",
                )
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Media file missing on disk.")
        return FileResponse(path=path, media_type=asset.mime_type, filename=asset.filename)

    @app.get("/api/cinema/media/{asset_id}/stream")
    async def cinema_media_stream(
        asset_id: str,
        token: str | None = Query(default=None),
        x_swarm_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> FileResponse:
        provided = token or _extract_token(x_swarm_token, authorization)
        identity = _resolve_token_identity(provided)
        if not identity:
            raise HTTPException(status_code=401, detail="Invalid or missing token.")
        try:
            path, asset = await asyncio.to_thread(
                cinema.resolve_asset_file,
                asset_id,
                caller_owner_id=identity["owner_id"],
                is_admin=identity["is_admin"],
            )
        except Exception as exc:
            raise _cinema_http_exc(exc) from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Media file missing on disk.")
        return FileResponse(path=path, media_type=asset.mime_type, filename=asset.filename)

    # ---------- Remote MCP Endpoint ----------
    @app.post("/mcp")
    async def mcp_endpoint(
        request: Request,
        auth: dict[str, Any] = Depends(resolve_cinema_auth),
    ) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc
        response, changed = await asyncio.to_thread(
            handle_mcp_request,
            payload,
            db=db,
            git_sync=git_sync,
            cinema=cinema,
            scope=auth["scope"],
            owner_id=auth["owner_id"],
            token_max_budget=auth.get("max_generation_budget", "economy"),
        )
        if changed:
            await broker.broadcast(
                "mcp_action",
                await asyncio.to_thread(build_state_snapshot),
                targets={"coordinator", "coder", "verifier"},
            )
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
            snap = await asyncio.to_thread(build_state_snapshot)
            await ws.send_json({"type": "snapshot", "version": broker.version, "state": snap})
            missed_pings = 0
            while True:
                try:
                    text = await asyncio.wait_for(
                        ws.receive_text(), timeout=WS_PING_INTERVAL_SECONDS
                    )
                except asyncio.TimeoutError:
                    missed_pings += 1
                    if missed_pings >= WS_MAX_MISSED_PINGS:
                        # Client sent nothing (no ping/pong/activity) for a
                        # bounded window: treat as dead/half-open and clean up.
                        try:
                            await ws.close(code=4408)
                        except Exception:
                            pass
                        break
                    await ws.send_json({"type": "ping", "version": broker.version})
                    continue
                missed_pings = 0
                msg_type = text.strip()
                if msg_type.startswith("{"):
                    try:
                        parsed = json.loads(msg_type)
                    except (ValueError, TypeError):
                        parsed = None
                    if isinstance(parsed, dict):
                        msg_type = str(parsed.get("type", ""))
                if msg_type == "ping":
                    await ws.send_json({"type": "pong", "version": broker.version})
                elif msg_type == "sync":
                    snap = await asyncio.to_thread(build_state_snapshot)
                    await ws.send_json(
                        {"type": "snapshot", "version": broker.version, "state": snap}
                    )
                # "pong" and anything else: activity noted, nothing to send.
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            broker.disconnect(ws)

    return app


app = create_app()
