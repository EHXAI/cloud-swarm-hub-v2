"""Shared Cinema Studio v3 domain service used identically by REST API, Dashboard, SSH Gate, and MCP.

Enforces all Cinema Studio v3 invariants:
- Zero rendering/transcoding/probing on the VPS (Media Store transfers only).
- Dual-domain independence (`cinema` goals coexist with `code` goals).
- Idempotent requests, non-destructive revisions with 0-indexed frame precision,
  subtitle-only zero-generative-cost edits, and scoped client ownership isolation.
- Three quality tiers (`standard`, `pro`, `ultra`) with independent code_fix and
  generative take counters, version-locked verification, and deterministic `needs_review` stop.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

from hub.db import SwarmDB, iso_now, parse_iso, short_id, utc_now
from hub.media_store import MediaStore, infer_mime_type, sanitize_filename
from hub.models import (
    CINEMA_MAX_GENERATIVE_TAKES,
    CINEMA_TIER_POLICIES,
    CinemaEditRequest,
    CinemaGenerateRequest,
    CinemaImportRequest,
    CinemaPlanRequest,
    CinemaProjectRecord,
    CinemaRevisionRecord,
    CinemaShotActionRequest,
    CinemaShotRecord,
    CinemaTokenCreateRequest,
    CinemaTokenRecord,
    MediaAssetRecord,
    MediaPushChunkRequest,
    MediaPushCompleteRequest,
    MediaPushInitRequest,
    TaskCreateItem,
    compute_edit_frame_window,
    select_cinema_engine,
)


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _request_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CinemaService:
    """Unified Cinema Studio v3 service shared by REST API, Dashboard, SSH Gate, and MCP."""

    def __init__(
        self,
        db: SwarmDB,
        media_store: MediaStore,
        upload_ticket_ttl_seconds: int = 600,
        download_ticket_ttl_seconds: int = 600,
        static_cinema_token: str | None = None,
    ) -> None:
        self.db = db
        self.media_store = media_store
        self.upload_ticket_ttl_seconds = max(30, int(upload_ticket_ttl_seconds))
        self.download_ticket_ttl_seconds = max(30, int(download_ticket_ttl_seconds))
        self.static_cinema_token = static_cinema_token

    # ---------- Scoped Cinema Tokens & Ownership ----------

    def create_cinema_token(self, req: CinemaTokenCreateRequest) -> dict[str, Any]:
        raw_token = req.token or f"cin_{secrets.token_urlsafe(24)}"
        tid = short_id("ctok")
        now = iso_now()
        preview = f"{raw_token[:8]}...{raw_token[-4:]}"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO cinema_tokens(id, owner_id, label, token_hash, token_preview, revoked, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (tid, req.owner_id, req.label, _hash_secret(raw_token), preview, now),
            )
            row = conn.execute("SELECT * FROM cinema_tokens WHERE id=?", (tid,)).fetchone()
        record = CinemaTokenRecord(
            id=row["id"],
            owner_id=row["owner_id"],
            label=row["label"],
            token_preview=row["token_preview"],
            created_at=row["created_at"],
            revoked=bool(row["revoked"]),
        )
        return {"token": raw_token, "record": record.model_dump()}

    def list_cinema_tokens(self) -> list[CinemaTokenRecord]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM cinema_tokens ORDER BY created_at DESC").fetchall()
            return [
                CinemaTokenRecord(
                    id=r["id"],
                    owner_id=r["owner_id"],
                    label=r["label"],
                    token_preview=r["token_preview"],
                    created_at=r["created_at"],
                    revoked=bool(r["revoked"]),
                )
                for r in rows
            ]

    def revoke_cinema_token(self, token_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE cinema_tokens SET revoked=1 WHERE id=?", (token_id,))
            return cur.rowcount > 0

    def resolve_cinema_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        if self.static_cinema_token and secrets.compare_digest(token, self.static_cinema_token):
            return {"scope": "cinema", "owner_id": "cinema", "is_admin": False}
        digest = _hash_secret(token)
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM cinema_tokens WHERE token_hash=? AND revoked=0",
                (digest,),
            ).fetchone()
            if not row:
                return None
            return {"scope": "cinema", "owner_id": row["owner_id"], "is_admin": False}

    def _assert_owner(self, record_owner: str, caller_owner_id: str, is_admin: bool) -> None:
        if is_admin:
            return
        if record_owner != caller_owner_id:
            raise PermissionError(
                f"Access denied: caller '{caller_owner_id}' cannot access resource owned by '{record_owner}'."
            )

    # ---------- Row Mappers ----------

    def _row_to_asset(self, row: sqlite3.Row) -> MediaAssetRecord:
        meta: dict[str, Any] = {}
        if row["metadata_json"]:
            try:
                parsed = json.loads(row["metadata_json"])
                if isinstance(parsed, dict):
                    meta = parsed
            except (ValueError, TypeError):
                meta = {}
        return MediaAssetRecord(
            id=row["id"],
            project_id=row["project_id"],
            owner_id=row["owner_id"],
            shot_id=row["shot_id"],
            revision_id=row["revision_id"],
            take_attempt_id=row["take_attempt_id"],
            kind=row["kind"],
            filename=row["filename"],
            mime_type=row["mime_type"],
            sha256=row["sha256"],
            size_bytes=int(row["size_bytes"] or 0),
            expected_size_bytes=int(row["expected_size_bytes"]) if row["expected_size_bytes"] is not None else None,
            received_bytes=int(row["received_bytes"] or 0),
            status=row["status"],
            version=int(row["version"] or 1),
            metadata=meta,
            created_by=row["created_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_revision(self, row: sqlite3.Row) -> CinemaRevisionRecord:
        edit_spec = None
        if row["edit_spec_json"]:
            try:
                edit_spec = json.loads(row["edit_spec_json"])
            except (ValueError, TypeError):
                edit_spec = None
        return CinemaRevisionRecord(
            id=row["id"],
            project_id=row["project_id"],
            parent_revision_id=row["parent_revision_id"],
            version_number=int(row["version_number"] or 1),
            mode=row["mode"],
            instruction=row["instruction"],
            edit_spec=edit_spec,
            status=row["status"],
            final_asset_id=row["final_asset_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_shot(self, conn: sqlite3.Connection, row: sqlite3.Row) -> CinemaShotRecord:
        trow = conn.execute("SELECT status FROM tasks WHERE id=?", (row["task_id"],)).fetchone()
        tstatus = trow["status"] if trow else "pending"

        def _jload(val: str | None, default: Any) -> Any:
            if not val:
                return default
            try:
                return json.loads(val)
            except (ValueError, TypeError):
                return default

        return CinemaShotRecord(
            id=row["id"],
            project_id=row["project_id"],
            revision_id=row["revision_id"],
            task_id=row["task_id"],
            seq_index=int(row["seq_index"]),
            title=row["title"],
            prompt=row["prompt"],
            start_sec=float(row["start_sec"]),
            end_sec=float(row["end_sec"]),
            duration_sec=float(row["duration_sec"]),
            engine=row["engine"],
            quality_tier=row["quality_tier"],
            phase=row["phase"],
            status=tstatus,
            depends_on_shot_ids=_jload(row["depends_on_shot_ids_json"], []),
            author_node_id=row["author_node_id"],
            renderer_node_id=row["renderer_node_id"],
            reviewer_node_id=row["reviewer_node_id"],
            code_version=int(row["code_version"] or 0),
            take_attempt_id=row["take_attempt_id"],
            gen_take_count=int(row["gen_take_count"] or 0),
            max_generative_takes=(
                int(row["max_generative_takes"])
                if row["max_generative_takes"] is not None
                else CINEMA_MAX_GENERATIVE_TAKES
            ),
            code_fix_count=int(row["code_fix_count"] or 0),
            max_code_fixes=(
                int(row["max_code_fixes"])
                if row["max_code_fixes"] is not None
                else 3
            ),
            asset_id=row["asset_id"],
            asset_version=int(row["asset_version"] or 0),
            preview_asset_id=row["preview_asset_id"],
            contact_sheet_asset_id=row["contact_sheet_asset_id"],
            render_bundle_asset_id=row["render_bundle_asset_id"],
            reference_asset_ids=_jload(row["reference_asset_ids_json"], []),
            concept_options=_jload(row["concept_options_json"], []),
            selected_concept_id=row["selected_concept_id"],
            edit_window=_jload(row["edit_window_json"], None),
            waiting_reason=row["waiting_reason"],
            last_score=float(row["last_score"]) if row["last_score"] is not None else None,
            last_rubric=_jload(row["last_rubric_json"], None),
            last_fix_recipe=_jload(row["last_fix_recipe_json"], None),
            rejected_history=_jload(row["rejected_history_json"], []),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _hydrate_project(self, conn: sqlite3.Connection, row: sqlite3.Row) -> CinemaProjectRecord:
        rev_rows = conn.execute(
            "SELECT * FROM cinema_revisions WHERE project_id=? ORDER BY version_number ASC",
            (row["id"],),
        ).fetchall()
        shot_rows = conn.execute(
            "SELECT * FROM cinema_shots WHERE project_id=? ORDER BY seq_index ASC, created_at ASC",
            (row["id"],),
        ).fetchall()
        edit_spec = None
        if row["edit_spec_json"]:
            try:
                edit_spec = json.loads(row["edit_spec_json"])
            except (ValueError, TypeError):
                edit_spec = None
        refs: list[str] = []
        if row["reference_asset_ids_json"]:
            try:
                refs = json.loads(row["reference_asset_ids_json"])
            except (ValueError, TypeError):
                refs = []
        return CinemaProjectRecord(
            id=row["id"],
            goal_id=row["goal_id"],
            owner_id=row["owner_id"],
            idempotency_key=row["idempotency_key"],
            title=row["title"],
            prompt=row["prompt"],
            mode=row["mode"],
            duration_sec=float(row["duration_sec"]),
            aspect_ratio=row["aspect_ratio"],
            fps=int(row["fps"]),
            quality_tier=row["quality_tier"],
            engine_override=row["engine_override"],
            status=row["status"],
            waiting_reason=row["waiting_reason"],
            current_revision_id=row["current_revision_id"],
            base_asset_id=row["base_asset_id"],
            final_asset_id=row["final_asset_id"],
            max_generative_takes=int(row["max_generative_takes"] or CINEMA_MAX_GENERATIVE_TAKES),
            reference_asset_ids=refs,
            edit_spec=edit_spec,
            shots=[self._row_to_shot(conn, sr) for sr in shot_rows],
            revisions=[self._row_to_revision(rr) for rr in rev_rows],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ---------- Project Lifecycle: Generate, Edit, Import, Plan, Cancel ----------

    def generate_video(
        self,
        req: CinemaGenerateRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> CinemaProjectRecord:
        effective_owner = (req.owner_id if (is_admin and req.owner_id) else caller_owner_id) or "admin"
        fp = _request_fingerprint(
            {
                "mode": "generate",
                "prompt": req.prompt.strip(),
                "duration_sec": req.duration_sec,
                "aspect_ratio": req.aspect_ratio,
                "fps": req.fps,
                "quality_tier": req.quality_tier,
                "engine_override": req.engine_override,
                "reference_asset_ids": req.reference_asset_ids,
            }
        )
        now = iso_now()
        with self.db.transaction() as conn:
            if req.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM cinema_projects WHERE owner_id=? AND idempotency_key=?",
                    (effective_owner, req.idempotency_key),
                ).fetchone()
                if existing:
                    if existing["request_hash"] and existing["request_hash"] != fp:
                        raise ValueError(
                            f"Idempotency key '{req.idempotency_key}' was already used with a different request payload."
                        )
                    return self._hydrate_project(conn, existing)

            pid = short_id("cin")
            gid = short_id("goal")
            rev_id = short_id("rev")
            title = (req.title or req.prompt.strip()[:72]).strip()

            # Verify referenced assets belong to caller (when provided)
            for aid in req.reference_asset_ids:
                arow = conn.execute("SELECT owner_id, status FROM media_assets WHERE id=?", (aid,)).fetchone()
                if not arow:
                    raise ValueError(f"Reference asset '{aid}' not found.")
                self._assert_owner(arow["owner_id"], effective_owner, is_admin)
                if arow["status"] != "complete":
                    raise ValueError(f"Reference asset '{aid}' is not complete (status='{arow['status']}').")

            conn.execute(
                """
                INSERT INTO goals(
                    id, title, description, repo_url, domain, owner_id, cinema_project_id,
                    status, current_wave, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, 'cinema', ?, ?, 'active', 0, ?, ?)
                """,
                (gid, f"[Cinema] {title}", req.prompt, effective_owner, pid, now, now),
            )
            conn.execute(
                """
                INSERT INTO cinema_projects(
                    id, goal_id, owner_id, idempotency_key, request_hash, title, prompt,
                    mode, duration_sec, aspect_ratio, fps, quality_tier, engine_override,
                    status, waiting_reason, current_revision_id, base_asset_id, final_asset_id,
                    max_generative_takes, reference_asset_ids_json, edit_spec_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'generate', ?, ?, ?, ?, ?, 'planning', NULL, ?, NULL, NULL, ?, ?, NULL, ?, ?)
                """,
                (
                    pid,
                    gid,
                    effective_owner,
                    req.idempotency_key,
                    fp,
                    title,
                    req.prompt,
                    req.duration_sec,
                    req.aspect_ratio,
                    req.fps,
                    req.quality_tier,
                    req.engine_override,
                    rev_id,
                    req.max_generative_takes,
                    json.dumps(req.reference_asset_ids),
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO cinema_revisions(
                    id, project_id, parent_revision_id, version_number, mode, instruction,
                    edit_spec_json, status, final_asset_id, created_at, updated_at
                ) VALUES (?, ?, NULL, 1, 'generate', ?, NULL, 'planning', NULL, ?, ?)
                """,
                (rev_id, pid, req.prompt, now, now),
            )
            brief_ctx = json.dumps(
                {
                    "project_id": pid,
                    "goal_id": gid,
                    "revision_id": rev_id,
                    "mode": "generate",
                    "prompt": req.prompt,
                    "duration_sec": req.duration_sec,
                    "aspect_ratio": req.aspect_ratio,
                    "fps": req.fps,
                    "quality_tier": req.quality_tier,
                    "engine_override": req.engine_override,
                    "reference_asset_ids": req.reference_asset_ids,
                    "max_generative_takes": req.max_generative_takes,
                },
                ensure_ascii=False,
            )
            conn.execute(
                """
                INSERT INTO context_entries(key, value, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, updated_at=excluded.updated_at
                """,
                (f"cinema:project:{pid}", brief_ctx, effective_owner, now),
            )
            self.db._insert_message(
                conn,
                sender_id=effective_owner,
                recipient_id=None,
                kind="system",
                content=(
                    f"@coordinator New Cinema project {pid} ({req.quality_tier}, {req.duration_sec}s, {req.aspect_ratio}): "
                    f"{title}. Plan storyboard & engines via cinema-plan."
                ),
            )
            row = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (pid,)).fetchone()
            return self._hydrate_project(conn, row)

    def edit_video(
        self,
        req: CinemaEditRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> CinemaProjectRecord:
        """Non-destructive frame-exact edit creating a new revision while preserving base assets."""
        effective_owner = (req.owner_id if (is_admin and req.owner_id) else caller_owner_id) or "admin"
        frame_window = compute_edit_frame_window(req.start_sec, req.end_sec, fps=req.fps)
        fp = _request_fingerprint(
            {
                "mode": "edit",
                "project_id": req.project_id,
                "base_asset_id": req.base_asset_id,
                "base_revision_id": req.base_revision_id,
                "instruction": req.instruction.strip(),
                "start_sec": req.start_sec,
                "end_sec": req.end_sec,
                "fps": req.fps,
                "keep_original_audio": req.keep_original_audio,
                "locked_elements": req.locked_elements,
                "subtitle_only": req.subtitle_only,
                "quality_tier": req.quality_tier,
                "engine_override": req.engine_override,
            }
        )
        now = iso_now()

        with self.db.transaction() as conn:
            if req.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM cinema_projects WHERE owner_id=? AND idempotency_key=?",
                    (effective_owner, req.idempotency_key),
                ).fetchone()
                if existing:
                    if existing["request_hash"] and existing["request_hash"] != fp:
                        raise ValueError(
                            f"Idempotency key '{req.idempotency_key}' was already used with different edit inputs."
                        )
                    return self._hydrate_project(conn, existing)

            base_asset_id = req.base_asset_id
            parent_rev_id = req.base_revision_id
            proj_row: sqlite3.Row | None = None

            if req.project_id:
                proj_row = conn.execute(
                    "SELECT * FROM cinema_projects WHERE id=?", (req.project_id,)
                ).fetchone()
                if not proj_row:
                    raise ValueError(f"Cinema project '{req.project_id}' not found.")
                self._assert_owner(proj_row["owner_id"], effective_owner, is_admin)
                base_asset_id = base_asset_id or proj_row["final_asset_id"] or proj_row["base_asset_id"]
                parent_rev_id = parent_rev_id or proj_row["current_revision_id"]

            if base_asset_id:
                arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (base_asset_id,)).fetchone()
                if not arow:
                    raise ValueError(f"Base asset '{base_asset_id}' not found.")
                self._assert_owner(arow["owner_id"], effective_owner, is_admin)
                if arow["status"] != "complete":
                    raise ValueError(f"Base asset '{base_asset_id}' is not complete (status='{arow['status']}').")
            elif not proj_row:
                raise ValueError("video_edit requires either project_id or base_asset_id.")

            # Determine edit engine: subtitle_only strictly uses ffmpeg_master (0 generative calls to Muse!)
            if req.subtitle_only:
                engine = "ffmpeg_master"
            elif req.engine_override:
                engine = req.engine_override
            else:
                engine = "ffmpeg_master"

            tier = req.quality_tier or (proj_row["quality_tier"] if proj_row else "pro")
            edit_spec = {
                **frame_window,
                "instruction": req.instruction,
                "base_asset_id": base_asset_id,
                "parent_revision_id": parent_rev_id,
                "keep_original_audio": req.keep_original_audio,
                "locked_elements": list(req.locked_elements),
                "subtitle_only": req.subtitle_only,
                "allow_expand_window": req.allow_expand_window,
                "locked_segments": [
                    {"start_sec": 0.0, "end_sec": req.start_sec},
                    {"start_sec": req.end_sec, "end_sec": None},
                ],
                "engine": engine,
            }

            if proj_row is None:
                pid = short_id("cin")
                gid = short_id("goal")
                title = f"Edit: {req.instruction.strip()[:60]}"
                conn.execute(
                    """
                    INSERT INTO goals(
                        id, title, description, repo_url, domain, owner_id, cinema_project_id,
                        status, current_wave, created_at, updated_at
                    ) VALUES (?, ?, ?, NULL, 'cinema', ?, ?, 'active', 1, ?, ?)
                    """,
                    (gid, f"[Cinema Edit] {title}", req.instruction, effective_owner, pid, now, now),
                )
                version_number = 1
                rev_id = short_id("rev")
                conn.execute(
                    """
                    INSERT INTO cinema_projects(
                        id, goal_id, owner_id, idempotency_key, request_hash, title, prompt,
                        mode, duration_sec, aspect_ratio, fps, quality_tier, engine_override,
                        status, waiting_reason, current_revision_id, base_asset_id, final_asset_id,
                        max_generative_takes, reference_asset_ids_json, edit_spec_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'edit', ?, '16:9', ?, ?, ?, 'producing', NULL, ?, ?, NULL, ?, '[]', ?, ?, ?)
                    """,
                    (
                        pid,
                        gid,
                        effective_owner,
                        req.idempotency_key,
                        fp,
                        title,
                        req.instruction,
                        max(2.0, req.end_sec),
                        req.fps,
                        tier,
                        engine,
                        rev_id,
                        base_asset_id,
                        CINEMA_MAX_GENERATIVE_TAKES,
                        json.dumps(edit_spec),
                        now,
                        now,
                    ),
                )
            else:
                pid = proj_row["id"]
                gid = proj_row["goal_id"]
                max_ver_row = conn.execute(
                    "SELECT COALESCE(MAX(version_number), 0) AS mv FROM cinema_revisions WHERE project_id=?",
                    (pid,),
                ).fetchone()
                version_number = int(max_ver_row["mv"] or 0) + 1
                rev_id = short_id("rev")
                conn.execute(
                    "UPDATE goals SET status='active', updated_at=? WHERE id=?",
                    (now, gid),
                )
                conn.execute(
                    """
                    UPDATE cinema_projects
                    SET mode='edit', current_revision_id=?, status='producing', waiting_reason=NULL,
                        edit_spec_json=?, quality_tier=?, idempotency_key=COALESCE(?, idempotency_key),
                        request_hash=COALESCE(?, request_hash), updated_at=?
                    WHERE id=?
                    """,
                    (
                        rev_id,
                        json.dumps(edit_spec),
                        tier,
                        req.idempotency_key,
                        fp,
                        now,
                        pid,
                    ),
                )

            conn.execute(
                """
                INSERT INTO cinema_revisions(
                    id, project_id, parent_revision_id, version_number, mode, instruction,
                    edit_spec_json, status, final_asset_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'edit', ?, ?, 'producing', NULL, ?, ?)
                """,
                (rev_id, pid, parent_rev_id, version_number, req.instruction, json.dumps(edit_spec), now, now),
            )

            # Create a single scoped non-destructive video_edit task + shot row
            shot_id = short_id("shot")
            task_id = short_id("task")
            policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
            max_code_fixes = int(policy["max_code_fixes"])
            initial_phase = "waiting_for_renderer" if engine == "ffmpeg_master" else "rendering"
            req_caps = ["ffmpeg_code"] if engine == "ffmpeg_master" else ["video_edit"]
            cinema_meta = {
                "project_id": pid,
                "revision_id": rev_id,
                "shot_id": shot_id,
                "engine": engine,
                "quality_tier": tier,
                "phase": initial_phase,
                "is_final_cut": True,
                "subtitle_only": req.subtitle_only,
                "edit_window": edit_spec,
                "base_asset_id": base_asset_id,
                "max_code_fixes": max_code_fixes,
                "max_generative_takes": 0 if req.subtitle_only else CINEMA_MAX_GENERATIVE_TAKES,
                "code_fix_count": 0,
                "gen_take_count": 0,
                "asset_version": 0,
                "code_version": 0,
                "rejected_history": [],
            }
            conn.execute(
                """
                INSERT INTO tasks(
                    id, goal_id, title, description, difficulty, kind, wave, priority, status,
                    owned_paths_json, depends_on_json, preferred_provider, required_capabilities_json,
                    acceptance_criteria, test_command, context_files_json, attempt_count, max_retries,
                    assigned_to, reviewer_id, review_lease_expires_at,
                    required_verify_score, current_verify_score, min_verify_passes, completed_verify_passes,
                    review_round, coder_reject_cycles, coordinator_interventions, resolution_mode, vote_summary_json,
                    branch_name, result_summary, feedback, lease_expires_at, cinema_meta_json,
                    created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'medium', 'video_edit', 1, 80, 'pending', '[]', '[]', ?, ?, ?, NULL, '[]', 0, 5, NULL, NULL, NULL, 2, 0, 1, 0, 1, 0, 0, 'normal', NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    gid,
                    f"Edit {req.start_sec}s-{req.end_sec}s (rev v{version_number})",
                    req.instruction,
                    "muse" if engine in ("muse_cinema", "ffmpeg_master") else None,
                    json.dumps(req_caps),
                    f"Frames {frame_window['start_frame']}..{frame_window['end_frame']} only; keep original audio={req.keep_original_audio}; base preserved.",
                    json.dumps(cinema_meta),
                    effective_owner,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO cinema_shots(
                    id, project_id, revision_id, task_id, seq_index, title, prompt,
                    start_sec, end_sec, duration_sec, engine, quality_tier, phase,
                    depends_on_shot_ids_json, max_generative_takes, max_code_fixes,
                    reference_asset_ids_json, edit_window_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?)
                """,
                (
                    shot_id,
                    pid,
                    rev_id,
                    task_id,
                    f"Edit {req.start_sec}s-{req.end_sec}s",
                    req.instruction,
                    req.start_sec,
                    req.end_sec,
                    req.end_sec - req.start_sec,
                    engine,
                    tier,
                    initial_phase,
                    0 if req.subtitle_only else CINEMA_MAX_GENERATIVE_TAKES,
                    max_code_fixes,
                    json.dumps([base_asset_id] if base_asset_id else []),
                    json.dumps(edit_spec),
                    now,
                    now,
                ),
            )
            self.db._insert_message(
                conn,
                sender_id=effective_owner,
                recipient_id=None,
                kind="system",
                content=(
                    f"@coordinator Non-destructive edit revision v{version_number} ({rev_id}) created on {pid} "
                    f"for frames {frame_window['start_frame']}..{frame_window['end_frame']} (engine={engine})."
                ),
            )
            row = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (pid,)).fetchone()
            return self._hydrate_project(conn, row)

    def import_media(
        self,
        req: CinemaImportRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
        url_resolver: Any = None,
        url_opener: Any = None,
    ) -> dict[str, Any]:
        """Support 3 import routes: upload_ticket, source_url (anti-SSRF), or media_push (SSH-RPC)."""
        effective_owner = (req.owner_id if (is_admin and req.owner_id) else caller_owner_id) or "admin"
        project_id = req.project_id or f"imports-{effective_owner}"
        safe_name = sanitize_filename(req.filename)
        mime = infer_mime_type(safe_name)
        now_dt = utc_now()
        now = now_dt.isoformat()

        if req.project_id:
            with self.db.read() as conn:
                prow = conn.execute("SELECT owner_id FROM cinema_projects WHERE id=?", (req.project_id,)).fetchone()
                if prow:
                    self._assert_owner(prow["owner_id"], effective_owner, is_admin)

        asset_id = short_id("asset")
        dest_path = self.media_store.asset_path(project_id, asset_id, safe_name)

        if req.mode == "source_url":
            if not req.source_url:
                raise ValueError("source_url is required when mode='source_url'.")
            kwargs: dict[str, Any] = {}
            if url_resolver is not None:
                kwargs["resolver"] = url_resolver
            if url_opener is not None:
                kwargs["opener"] = url_opener
            size, digest = self.media_store.fetch_from_public_url(
                url=req.source_url,
                dest_path=dest_path,
                kind=req.kind,
                filename=safe_name,
                **kwargs,
            )
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO media_assets(
                        id, project_id, owner_id, kind, filename, mime_type, storage_path,
                        sha256, size_bytes, expected_size_bytes, received_bytes, status, version,
                        metadata_json, created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'complete', 1, ?, ?, ?, ?)
                    """,
                    (
                        asset_id,
                        project_id,
                        effective_owner,
                        req.kind,
                        safe_name,
                        mime,
                        str(dest_path),
                        digest,
                        size,
                        size,
                        size,
                        json.dumps({"import_mode": "source_url"}),
                        effective_owner,
                        now,
                        now,
                    ),
                )
                arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
            return {"mode": "source_url", "asset": self._row_to_asset(arow).model_dump()}

        # upload_ticket or media_push
        self.media_store.init_file(dest_path, expected_size_bytes=req.expected_size_bytes)
        ticket_token: str | None = None
        expires_at: str | None = None
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO media_assets(
                    id, project_id, owner_id, kind, filename, mime_type, storage_path,
                    sha256, size_bytes, expected_size_bytes, received_bytes, status, version,
                    metadata_json, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'uploading', 1, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    project_id,
                    effective_owner,
                    req.kind,
                    safe_name,
                    mime,
                    str(dest_path),
                    req.expected_sha256,
                    req.expected_size_bytes,
                    json.dumps({"import_mode": req.mode}),
                    effective_owner,
                    now,
                    now,
                ),
            )
            if req.mode == "upload_ticket":
                ticket_token = f"up_{secrets.token_urlsafe(24)}"
                expires_at = (now_dt + timedelta(seconds=self.upload_ticket_ttl_seconds)).isoformat()
                conn.execute(
                    """
                    INSERT INTO media_tickets(token, ticket_type, asset_id, project_id, owner_id, expires_at, used, created_at)
                    VALUES (?, 'upload', ?, ?, ?, ?, 0, ?)
                    """,
                    (ticket_token, asset_id, project_id, effective_owner, expires_at, now),
                )
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
        res: dict[str, Any] = {
            "mode": req.mode,
            "asset": self._row_to_asset(arow).model_dump(),
        }
        if ticket_token:
            res["upload_ticket"] = ticket_token
            res["upload_url"] = f"/api/cinema/media/upload/{ticket_token}"
            res["expires_at"] = expires_at
        if req.mode == "media_push":
            res["media_push_hint"] = f"muse_media.py push-file --project {project_id} --asset-id {asset_id} --kind {req.kind} --file <local_path>"
        return res

    # ---------- Chunked Resumable Media Store Operations ----------

    def media_push_init(
        self,
        req: MediaPushInitRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        now = iso_now()
        safe_name = sanitize_filename(req.filename)
        mime = infer_mime_type(safe_name)
        with self.db.transaction() as conn:
            prow = conn.execute("SELECT owner_id FROM cinema_projects WHERE id=?", (req.project_id,)).fetchone()
            owner_id = prow["owner_id"] if prow else caller_owner_id
            if prow:
                self._assert_owner(owner_id, caller_owner_id, is_admin)

            # Resumable lookup by explicit asset_id or (project_id, take_attempt_id, filename)
            existing: sqlite3.Row | None = None
            if req.asset_id:
                existing = conn.execute("SELECT * FROM media_assets WHERE id=?", (req.asset_id,)).fetchone()
            elif req.take_attempt_id:
                existing = conn.execute(
                    "SELECT * FROM media_assets WHERE project_id=? AND take_attempt_id=? AND filename=? ORDER BY created_at DESC LIMIT 1",
                    (req.project_id, req.take_attempt_id, safe_name),
                ).fetchone()

            if existing:
                self._assert_owner(existing["owner_id"], caller_owner_id, is_admin)
                disk_path = Path(existing["storage_path"])
                received = disk_path.stat().st_size if disk_path.exists() else 0
                if existing["status"] != "complete":
                    self.media_store.init_file(disk_path, expected_size_bytes=req.expected_size_bytes or existing["expected_size_bytes"])
                    conn.execute(
                        "UPDATE media_assets SET received_bytes=?, updated_at=? WHERE id=?",
                        (received, now, existing["id"]),
                    )
                    existing = conn.execute("SELECT * FROM media_assets WHERE id=?", (existing["id"],)).fetchone()
                return {
                    "resumed": True,
                    "asset": self._row_to_asset(existing).model_dump(),
                }

            aid = short_id("asset")
            dest_path = self.media_store.asset_path(req.project_id, aid, safe_name)
            self.media_store.init_file(dest_path, expected_size_bytes=req.expected_size_bytes)
            ver_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS mv FROM media_assets WHERE project_id=? AND shot_id IS ?",
                (req.project_id, req.shot_id),
            ).fetchone()
            version = int(ver_row["mv"] or 0) + 1
            conn.execute(
                """
                INSERT INTO media_assets(
                    id, project_id, owner_id, shot_id, revision_id, take_attempt_id,
                    kind, filename, mime_type, storage_path, sha256, size_bytes,
                    expected_size_bytes, received_bytes, status, version, metadata_json,
                    created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'uploading', ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    req.project_id,
                    owner_id,
                    req.shot_id,
                    req.revision_id,
                    req.take_attempt_id,
                    req.kind,
                    safe_name,
                    mime,
                    str(dest_path),
                    req.expected_sha256,
                    req.expected_size_bytes,
                    version,
                    json.dumps(req.metadata or {}),
                    req.agent_id,
                    now,
                    now,
                ),
            )
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (aid,)).fetchone()
            return {"resumed": False, "asset": self._row_to_asset(arow).model_dump()}

    def media_push_chunk(
        self,
        req: MediaPushChunkRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        now = iso_now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM media_assets WHERE id=?", (req.asset_id,)).fetchone()
            if not row:
                raise ValueError(f"Media asset '{req.asset_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            if row["status"] == "complete":
                return {"asset_id": row["id"], "received_bytes": int(row["received_bytes"]), "status": "complete"}
            received = self.media_store.write_chunk_b64(
                Path(row["storage_path"]),
                offset=req.offset,
                data_b64=req.data_b64,
                expected_size_bytes=row["expected_size_bytes"],
            )
            conn.execute(
                "UPDATE media_assets SET received_bytes=?, updated_at=? WHERE id=?",
                (received, now, row["id"]),
            )
            return {"asset_id": row["id"], "received_bytes": received, "status": "uploading"}

    def media_push_complete(
        self,
        req: MediaPushCompleteRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> MediaAssetRecord:
        now = iso_now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM media_assets WHERE id=?", (req.asset_id,)).fetchone()
            if not row:
                raise ValueError(f"Media asset '{req.asset_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            expected_sha = req.expected_sha256 or row["sha256"]
            size, digest = self.media_store.complete_file(
                Path(row["storage_path"]),
                kind=row["kind"],
                filename=row["filename"],
                expected_sha256=expected_sha,
                expected_size_bytes=row["expected_size_bytes"],
            )
            existing_meta = json.loads(row["metadata_json"] or "{}")
            merged_meta = {**existing_meta, **(req.metadata or {})}
            conn.execute(
                """
                UPDATE media_assets
                SET sha256=?, size_bytes=?, received_bytes=?, status='complete',
                    metadata_json=?, updated_at=?
                WHERE id=?
                """,
                (digest, size, size, json.dumps(merged_meta), now, row["id"]),
            )
            updated = conn.execute("SELECT * FROM media_assets WHERE id=?", (row["id"],)).fetchone()
            return self._row_to_asset(updated)

    def media_info(
        self,
        asset_id: str,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> MediaAssetRecord:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                raise ValueError(f"Media asset '{asset_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            return self._row_to_asset(row)

    def media_pull_chunk(
        self,
        asset_id: str,
        offset: int = 0,
        length: int = 524288,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                raise ValueError(f"Media asset '{asset_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            if row["status"] != "complete":
                raise ValueError(f"Media asset '{asset_id}' is not complete (status='{row['status']}').")
            chunk = self.media_store.read_chunk(Path(row["storage_path"]), offset=offset, length=length)
            return {
                "asset_id": asset_id,
                "filename": row["filename"],
                "sha256": row["sha256"],
                "mime_type": row["mime_type"],
                **chunk,
            }

    def upload_via_ticket(self, ticket: str, raw_bytes: bytes, expected_sha256: str | None = None) -> MediaAssetRecord:
        now_dt = utc_now()
        now = now_dt.isoformat()
        with self.db.transaction() as conn:
            trow = conn.execute(
                "SELECT * FROM media_tickets WHERE token=? AND ticket_type='upload'",
                (ticket,),
            ).fetchone()
            if not trow:
                raise ValueError("Invalid upload ticket.")
            if trow["used"]:
                raise ValueError("Upload ticket was already used.")
            if parse_iso(trow["expires_at"]) < now_dt:
                raise ValueError("Upload ticket expired.")
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (trow["asset_id"],)).fetchone()
            if not arow:
                raise ValueError("Associated media asset not found.")
            dest = Path(arow["storage_path"])
            self.media_store.write_chunk(dest, 0, raw_bytes, expected_size_bytes=arow["expected_size_bytes"])
            size, digest = self.media_store.complete_file(
                dest,
                kind=arow["kind"],
                filename=arow["filename"],
                expected_sha256=expected_sha256 or arow["sha256"],
                expected_size_bytes=arow["expected_size_bytes"],
            )
            conn.execute("UPDATE media_tickets SET used=1 WHERE token=?", (ticket,))
            conn.execute(
                "UPDATE media_assets SET sha256=?, size_bytes=?, received_bytes=?, status='complete', updated_at=? WHERE id=?",
                (digest, size, size, now, arow["id"]),
            )
            updated = conn.execute("SELECT * FROM media_assets WHERE id=?", (arow["id"],)).fetchone()
            return self._row_to_asset(updated)

    def resolve_download_ticket(self, ticket: str) -> tuple[Path, MediaAssetRecord]:
        now_dt = utc_now()
        with self.db.read() as conn:
            trow = conn.execute(
                "SELECT * FROM media_tickets WHERE token=? AND ticket_type='download'",
                (ticket,),
            ).fetchone()
            if not trow:
                raise ValueError("Invalid download ticket.")
            if parse_iso(trow["expires_at"]) < now_dt:
                raise ValueError("Download ticket expired.")
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (trow["asset_id"],)).fetchone()
            if not arow or arow["status"] != "complete":
                raise ValueError("Media asset unavailable.")
            return Path(arow["storage_path"]), self._row_to_asset(arow)

    def resolve_asset_file(
        self,
        asset_id: str,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> tuple[Path, MediaAssetRecord]:
        with self.db.read() as conn:
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
            if not arow:
                raise ValueError(f"Media asset '{asset_id}' not found.")
            self._assert_owner(arow["owner_id"], caller_owner_id, is_admin)
            if arow["status"] != "complete":
                raise ValueError(f"Media asset '{asset_id}' is not complete.")
            return Path(arow["storage_path"]), self._row_to_asset(arow)

    # ---------- Storyboard Planning & Shot Actions ----------

    def plan_storyboard(
        self,
        project_id: str,
        req: CinemaPlanRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> CinemaProjectRecord:
        now = iso_now()
        with self.db.transaction() as conn:
            prow = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not prow:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            self._assert_owner(prow["owner_id"], caller_owner_id, is_admin)
            if prow["status"] == "cancelled":
                raise ValueError(f"Cinema project '{project_id}' is cancelled.")

            gid = prow["goal_id"]
            rev_id = prow["current_revision_id"] or short_id("rev")
            default_tier = prow["quality_tier"]
            max_gen = int(prow["max_generative_takes"] or CINEMA_MAX_GENERATIVE_TAKES)

            if req.soul_manifest:
                conn.execute(
                    """
                    INSERT INTO context_entries(key, value, updated_by, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, updated_at=excluded.updated_at
                    """,
                    (
                        f"cinema:soul:{project_id}",
                        json.dumps(req.soul_manifest, ensure_ascii=False),
                        req.created_by,
                        now,
                    ),
                )

            task_items: list[TaskCreateItem] = []
            shot_blueprints: list[dict[str, Any]] = []
            key_to_shot_id: dict[str, str] = {}

            for idx, sh in enumerate(req.shots, start=1):
                shot_id = short_id("shot")
                skey = sh.key or f"shot_{idx}"
                key_to_shot_id[skey] = shot_id
                engine = sh.engine or prow["engine_override"] or select_cinema_engine(
                    needs_realism=sh.needs_realism,
                    needs_exact_text_or_ui=sh.needs_exact_text_or_ui,
                    existing_clip_only=sh.existing_clip_only,
                )
                tier = sh.quality_tier or default_tier
                policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
                max_code_fixes = int(policy["max_code_fixes"])

                if engine == "motion_code":
                    task_kind = "video_code"
                    phase = "concept_select" if policy["multi_concept"] and not sh.concept_options else "authoring"
                    req_caps = ["ffmpeg_code"] if tier == "standard" else []
                    pref_provider = "muse" if tier == "standard" else "antigravity"
                elif engine == "hybrid":
                    task_kind = "video_shot"
                    phase = "concept_select" if policy["multi_concept"] and not sh.concept_options else "authoring"
                    req_caps = []
                    pref_provider = "muse" if tier == "standard" else "antigravity"
                elif engine == "ffmpeg_master":
                    task_kind = "video_render"
                    phase = "waiting_for_renderer"
                    req_caps = ["ffmpeg_code"]
                    pref_provider = "muse" if tier in ("standard", "pro") else None
                else:
                    # muse_cinema
                    task_kind = "video_shot"
                    phase = "rendering"
                    req_caps = ["video_gen"]
                    pref_provider = "muse"

                cinema_meta = {
                    "project_id": project_id,
                    "revision_id": rev_id,
                    "shot_id": shot_id,
                    "seq_index": sh.seq_index,
                    "engine": engine,
                    "quality_tier": tier,
                    "phase": phase,
                    "review_stage": "code_layer" if engine == "motion_code" else "final",
                    "start_sec": sh.start_sec,
                    "end_sec": sh.end_sec,
                    "duration_sec": max(0.5, sh.end_sec - sh.start_sec),
                    "reference_asset_ids": list(sh.reference_asset_ids),
                    "requires_audio": sh.requires_audio,
                    "requires_lip_sync": sh.requires_lip_sync,
                    "concept_options": list(sh.concept_options),
                    "selected_concept_id": None,
                    "max_generative_takes": max_gen,
                    "max_code_fixes": max_code_fixes,
                    "gen_take_count": 0,
                    "code_fix_count": 0,
                    "code_version": 0,
                    "asset_version": 0,
                    "rejected_history": [],
                }
                task_items.append(
                    TaskCreateItem(
                        key=skey,
                        title=sh.title,
                        description=sh.prompt,
                        difficulty="medium",
                        kind=task_kind,  # type: ignore[arg-type]
                        wave=sh.wave,
                        priority=max(10, 90 - sh.seq_index),
                        depends_on=list(sh.depends_on),
                        preferred_provider=pref_provider,  # type: ignore[arg-type]
                        required_capabilities=req_caps,
                        max_retries=10,
                        cinema_meta=cinema_meta,
                    )
                )
                shot_blueprints.append(
                    {
                        "shot_id": shot_id,
                        "key": skey,
                        "sh": sh,
                        "engine": engine,
                        "tier": tier,
                        "phase": phase,
                        "max_code_fixes": max_code_fixes,
                    }
                )

            if req.include_assembly:
                max_wave = max(sh.wave for sh in req.shots) + 1
                asm_shot_id = short_id("shot")
                asm_tier = default_tier
                asm_meta = {
                    "project_id": project_id,
                    "revision_id": rev_id,
                    "shot_id": asm_shot_id,
                    "seq_index": len(req.shots) + 1,
                    "engine": "ffmpeg_master",
                    "quality_tier": asm_tier,
                    "phase": "waiting_for_renderer",
                    "is_final_cut": True,
                    "max_generative_takes": 0,
                    "max_code_fixes": int(CINEMA_TIER_POLICIES[asm_tier]["max_code_fixes"]),
                    "gen_take_count": 0,
                    "code_fix_count": 0,
                    "code_version": 0,
                    "asset_version": 0,
                    "rejected_history": [],
                }
                task_items.append(
                    TaskCreateItem(
                        key="assembly_final",
                        title=f"Final Assembly — {prow['title']}",
                        description="Assemble all approved shots with loudness normalization (-14 LUFS), transitions, and subtitles on an allowed cloud media node (NEVER VPS).",
                        difficulty="medium",
                        kind="video_assembly",
                        wave=max_wave,
                        priority=95,
                        depends_on=[bp["key"] for bp in shot_blueprints],
                        preferred_provider="muse" if asm_tier in ("standard", "pro") else None,
                        required_capabilities=["ffmpeg_code"],
                        max_retries=5,
                        cinema_meta=asm_meta,
                    )
                )
                shot_blueprints.append(
                    {
                        "shot_id": asm_shot_id,
                        "key": "assembly_final",
                        "sh": None,
                        "engine": "ffmpeg_master",
                        "tier": asm_tier,
                        "phase": "waiting_for_renderer",
                        "max_code_fixes": int(CINEMA_TIER_POLICIES[asm_tier]["max_code_fixes"]),
                        "is_assembly": True,
                    }
                )

        # Create tasks via SwarmDB (validates cycles & wave ordering atomically)
        created_tasks = self.db.create_tasks_bulk(gid, req.created_by, task_items)

        with self.db.transaction() as conn:
            for bp, task in zip(shot_blueprints, created_tasks):
                sh = bp["sh"]
                if bp.get("is_assembly"):
                    conn.execute(
                        """
                        INSERT INTO cinema_shots(
                            id, project_id, revision_id, task_id, seq_index, title, prompt,
                            start_sec, end_sec, duration_sec, engine, quality_tier, phase,
                            depends_on_shot_ids_json, max_generative_takes, max_code_fixes,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, 'ffmpeg_master', ?, ?, ?, 0, ?, ?, ?)
                        """,
                        (
                            bp["shot_id"],
                            project_id,
                            rev_id,
                            task.id,
                            len(req.shots) + 1,
                            task.title,
                            task.description,
                            float(prow["duration_sec"]),
                            float(prow["duration_sec"]),
                            bp["tier"],
                            bp["phase"],
                            json.dumps([x["shot_id"] for x in shot_blueprints if not x.get("is_assembly")]),
                            bp["max_code_fixes"],
                            now,
                            now,
                        ),
                    )
                else:
                    dep_shot_ids = [key_to_shot_id.get(d, d) for d in sh.depends_on]
                    conn.execute(
                        """
                        INSERT INTO cinema_shots(
                            id, project_id, revision_id, task_id, seq_index, title, prompt,
                            start_sec, end_sec, duration_sec, engine, quality_tier, phase,
                            depends_on_shot_ids_json, max_generative_takes, max_code_fixes,
                            reference_asset_ids_json, concept_options_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            bp["shot_id"],
                            project_id,
                            rev_id,
                            task.id,
                            sh.seq_index,
                            sh.title,
                            sh.prompt,
                            sh.start_sec,
                            sh.end_sec,
                            max(0.5, sh.end_sec - sh.start_sec),
                            bp["engine"],
                            bp["tier"],
                            bp["phase"],
                            json.dumps(dep_shot_ids),
                            max_gen,
                            bp["max_code_fixes"],
                            json.dumps(sh.reference_asset_ids),
                            json.dumps(sh.concept_options),
                            now,
                            now,
                        ),
                    )
            conn.execute(
                "UPDATE cinema_projects SET status='producing', waiting_reason=NULL, updated_at=? WHERE id=?",
                (now, project_id),
            )
            conn.execute(
                "UPDATE cinema_revisions SET status='producing', updated_at=? WHERE id=?",
                (now, rev_id),
            )
            updated_proj = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            return self._hydrate_project(conn, updated_proj)

    def perform_shot_action(self, shot_id: str, req: CinemaShotActionRequest) -> dict[str, Any]:
        """Advance a shot through concept_select -> authoring -> waiting_for_renderer -> rendering -> reviewing."""
        now = iso_now()
        with self.db.transaction() as conn:
            srow = conn.execute("SELECT * FROM cinema_shots WHERE id=?", (shot_id,)).fetchone()
            if not srow:
                raise ValueError(f"Cinema shot '{shot_id}' not found.")
            trow = conn.execute("SELECT * FROM tasks WHERE id=?", (srow["task_id"],)).fetchone()
            if not trow:
                raise ValueError(f"Task '{srow['task_id']}' not found for shot '{shot_id}'.")
            prow = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (srow["project_id"],)).fetchone()
            if not prow:
                raise ValueError(f"Project '{srow['project_id']}' not found.")
            if prow["status"] == "cancelled":
                return {
                    "accepted": False,
                    "reason": "project_cancelled",
                    "shot": self._row_to_shot(conn, srow).model_dump(),
                }

            meta = json.loads(trow["cinema_meta_json"] or "{}")
            tier = str(srow["quality_tier"] or meta.get("quality_tier") or "pro").lower()
            policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
            agent_row = conn.execute("SELECT * FROM nodes WHERE id=?", (req.agent_id,)).fetchone()
            if not agent_row:
                raise ValueError(f"Agent '{req.agent_id}' is not registered.")

            if req.action == "submit_concepts":
                if not req.concept_options or len(req.concept_options) < 2:
                    raise ValueError("submit_concepts requires at least 2 concept_options for Ultra multi-concept selection.")
                if agent_row["provider"] not in policy["design_providers"]:
                    raise ValueError(
                        f"Tier '{tier}' requires design provider in {policy['design_providers']}, got '{agent_row['provider']}'."
                    )
                meta["concept_options"] = req.concept_options
                meta["author_node_id"] = req.agent_id
                meta["phase"] = "concept_select"
                conn.execute(
                    "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    "UPDATE cinema_shots SET concept_options_json=?, author_node_id=?, phase='concept_select', updated_at=? WHERE id=?",
                    (json.dumps(req.concept_options), req.agent_id, now, shot_id),
                )

            elif req.action == "select_concept":
                concepts = json.loads(srow["concept_options_json"] or "[]")
                concept_ids = {str(c.get("id")) for c in concepts if isinstance(c, dict) and c.get("id")}
                if not req.selected_concept_id or (concept_ids and req.selected_concept_id not in concept_ids):
                    raise ValueError(f"Invalid selected_concept_id '{req.selected_concept_id}'.")
                meta["selected_concept_id"] = req.selected_concept_id
                meta["phase"] = "authoring"
                conn.execute(
                    "UPDATE tasks SET status='pending', assigned_to=NULL, lease_expires_at=NULL, cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    "UPDATE cinema_shots SET selected_concept_id=?, phase='authoring', updated_at=? WHERE id=?",
                    (req.selected_concept_id, now, shot_id),
                )

            elif req.action == "submit_code_bundle":
                # Author submits executable render bundle -> handed off to allowed cloud renderer
                if agent_row["provider"] not in policy["author_providers"]:
                    raise ValueError(
                        f"Tier '{tier}' forbids provider '{agent_row['provider']}' from authoring code (allowed: {policy['author_providers']})."
                    )
                if policy["multi_concept"] and not (srow["selected_concept_id"] or meta.get("selected_concept_id")):
                    raise ValueError("Ultra tier requires selecting a concept before submitting code render bundle.")
                if req.render_bundle_asset_id:
                    arow = conn.execute("SELECT status FROM media_assets WHERE id=?", (req.render_bundle_asset_id,)).fetchone()
                    if not arow or arow["status"] != "complete":
                        raise ValueError(f"Render bundle asset '{req.render_bundle_asset_id}' must be complete.")

                new_code_ver = int(srow["code_version"] or 0) + 1
                meta["code_version"] = new_code_ver
                meta["author_node_id"] = req.agent_id
                meta["render_bundle_asset_id"] = req.render_bundle_asset_id
                meta["code_spec"] = req.code_spec
                meta["phase"] = "waiting_for_renderer"
                meta["waiting_reason"] = "waiting_for_renderer"
                # Release author and queue task for eligible cloud renderer!
                conn.execute(
                    """
                    UPDATE tasks
                    SET kind='video_render', status='pending', assigned_to=NULL, lease_expires_at=NULL,
                        result_summary=?, required_capabilities_json=?, cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        req.code_summary or f"Code bundle v{new_code_ver} submitted by {req.agent_id}",
                        json.dumps(["ffmpeg_code"]),
                        json.dumps(meta),
                        now,
                        trow["id"],
                    ),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET author_node_id=?, code_version=?, render_bundle_asset_id=?,
                        phase='waiting_for_renderer', waiting_reason='waiting_for_renderer', updated_at=?
                    WHERE id=?
                    """,
                    (req.agent_id, new_code_ver, req.render_bundle_asset_id, now, shot_id),
                )
                if self.db._count_active_slots(conn, req.agent_id) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, req.agent_id),
                    )

            elif req.action == "register_take_attempt":
                # PDF v3 Page 6 Rule 2: register take_attempt_id BEFORE invoking Muse generative API!
                existing_attempt = srow["take_attempt_id"] or meta.get("take_attempt_id")
                attempt_id = req.take_attempt_id or short_id("take")
                cur_takes = int(srow["gen_take_count"] or 0)
                max_takes = int(srow["max_generative_takes"] or CINEMA_MAX_GENERATIVE_TAKES)

                if existing_attempt and existing_attempt == attempt_id:
                    # Idempotent retry of same attempt after disconnect — DO NOT increment counter!
                    meta["take_attempt_status"] = "in_flight"
                    meta["waiting_reason"] = None
                elif existing_attempt and meta.get("take_attempt_status") == "uncertain":
                    raise ValueError(
                        f"Shot '{shot_id}' has an uncertain in-flight attempt '{existing_attempt}'. "
                        "Inspect/resume existing upload before registering a new generative take."
                    )
                else:
                    if not req.replay_only:
                        if cur_takes >= max_takes:
                            raise ValueError(
                                f"Generative take budget exhausted ({cur_takes}/{max_takes}) for shot '{shot_id}'."
                            )
                        cur_takes += 1
                    meta["take_attempt_id"] = attempt_id
                    meta["take_attempt_status"] = "in_flight"
                    meta["gen_take_count"] = cur_takes
                    meta["renderer_node_id"] = req.agent_id
                    meta["waiting_reason"] = None
                meta["phase"] = "rendering"
                conn.execute(
                    "UPDATE tasks SET status='in_progress', assigned_to=?, cinema_meta_json=?, updated_at=? WHERE id=?",
                    (req.agent_id, json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET take_attempt_id=?, gen_take_count=?, renderer_node_id=?,
                        phase='rendering', waiting_reason=NULL, updated_at=?
                    WHERE id=?
                    """,
                    (attempt_id, cur_takes, req.agent_id, now, shot_id),
                )

            elif req.action in ("deliver_asset", "submit_assembly"):
                if not req.asset_id:
                    raise ValueError(f"{req.action} requires a completed asset_id.")
                arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (req.asset_id,)).fetchone()
                if not arow:
                    raise ValueError(f"Media asset '{req.asset_id}' not found.")
                if arow["status"] != "complete":
                    raise ValueError(
                        f"Cannot deliver incomplete media asset '{req.asset_id}' (status='{arow['status']}')."
                    )
                if not req.technical_ok:
                    raise ValueError("Cannot submit shot for review when local technical preflight failed.")

                # Enforce cloud-only media execution across ALL Cinema deliveries (no personal/local rendering)
                if agent_row["execution_env"] != "cloud":
                    raise ValueError(
                        f"Cloud rendering required; node '{req.agent_id}' has execution_env='{agent_row['execution_env']}'."
                    )
                if trow["kind"] in ("video_render", "video_assembly") or (
                    trow["kind"] == "video_edit" and srow["engine"] != "muse_cinema"
                ):
                    if agent_row["provider"] not in policy["allowed_render_providers"]:
                        raise ValueError(
                            f"Tier '{tier}' forbids rendering on provider '{agent_row['provider']}' "
                            f"(allowed: {policy['allowed_render_providers']})."
                        )

                new_asset_ver = int(srow["asset_version"] or 0) + 1
                gen_takes = int(srow["gen_take_count"] or 0)
                if trow["kind"] == "video_shot" and srow["engine"] in ("muse_cinema", "hybrid") and gen_takes == 0 and not req.replay_only:
                    gen_takes = 1

                meta["asset_id"] = req.asset_id
                meta["asset_version"] = new_asset_ver
                meta["preview_asset_id"] = req.preview_asset_id or meta.get("preview_asset_id")
                meta["contact_sheet_asset_id"] = req.contact_sheet_asset_id or meta.get("contact_sheet_asset_id")
                meta["renderer_node_id"] = req.agent_id
                if not meta.get("author_node_id"):
                    meta["author_node_id"] = req.agent_id
                meta["gen_take_count"] = gen_takes
                meta["take_attempt_status"] = "delivered"
                meta["phase"] = "reviewing"
                meta["waiting_reason"] = None
                if req.action == "submit_assembly":
                    meta["is_final_cut"] = True

                # Store asset metadata reported by the media node (never computed by VPS)
                if req.metadata:
                    existing_ameta = json.loads(arow["metadata_json"] or "{}")
                    conn.execute(
                        "UPDATE media_assets SET metadata_json=?, shot_id=?, updated_at=? WHERE id=?",
                        (json.dumps({**existing_ameta, **req.metadata}), shot_id, now, req.asset_id),
                    )

                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND verdict='leased'",
                    (trow["id"],),
                )
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='review', result_summary=?, lease_expires_at=NULL,
                        reviewer_id=NULL, review_lease_expires_at=NULL,
                        current_verify_score=0, completed_verify_passes=0,
                        cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        req.code_summary or f"Delivered {req.asset_id} (v{new_asset_ver}) by {req.agent_id}",
                        json.dumps(meta),
                        now,
                        trow["id"],
                    ),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET asset_id=?, asset_version=?, preview_asset_id=?, contact_sheet_asset_id=?,
                        renderer_node_id=?, author_node_id=COALESCE(author_node_id, ?),
                        gen_take_count=?, phase='reviewing', waiting_reason=NULL, updated_at=?
                    WHERE id=?
                    """,
                    (
                        req.asset_id,
                        new_asset_ver,
                        meta.get("preview_asset_id"),
                        meta.get("contact_sheet_asset_id"),
                        req.agent_id,
                        req.agent_id,
                        gen_takes,
                        now,
                        shot_id,
                    ),
                )
                if self.db._count_active_slots(conn, req.agent_id) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, req.agent_id),
                    )
                self.db._insert_message(
                    conn,
                    sender_id=req.agent_id,
                    recipient_id=None,
                    kind="system",
                    content=(
                        f"@verifier Cinema shot {shot_id} ({srow['title']}) delivered asset {req.asset_id} "
                        f"(v{new_asset_ver}, tier={tier}, engine={srow['engine']}). Ready for review."
                    ),
                )

            updated_shot = conn.execute("SELECT * FROM cinema_shots WHERE id=?", (shot_id,)).fetchone()
            updated_task = conn.execute("SELECT * FROM tasks WHERE id=?", (trow["id"],)).fetchone()
            return {
                "accepted": True,
                "shot": self._row_to_shot(conn, updated_shot).model_dump(),
                "task": self.db._row_to_task(updated_task, conn).model_dump(),
            }

    # ---------- Status, Result, List, Cancel ----------

    def list_projects(
        self,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> list[CinemaProjectRecord]:
        with self.db.read() as conn:
            if is_admin:
                rows = conn.execute("SELECT * FROM cinema_projects ORDER BY created_at DESC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cinema_projects WHERE owner_id=? ORDER BY created_at DESC",
                    (caller_owner_id,),
                ).fetchall()
            return [self._hydrate_project(conn, r) for r in rows]

    def get_project_status(
        self,
        project_id: str,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            proj = self._hydrate_project(conn, row)
            total_shots = len(proj.shots)
            done_shots = sum(1 for s in proj.shots if s.phase == "done" or s.status == "done")
            waiting_reasons = [s.waiting_reason for s in proj.shots if s.waiting_reason]
            if proj.waiting_reason and proj.waiting_reason not in waiting_reasons:
                waiting_reasons.insert(0, proj.waiting_reason)
            return {
                "project": proj.model_dump(),
                "progress": {
                    "done_shots": done_shots,
                    "total_shots": total_shots,
                    "percent": round((done_shots / total_shots) * 100) if total_shots else 0,
                    "total_generative_takes": sum(s.gen_take_count for s in proj.shots),
                    "total_code_fixes": sum(s.code_fix_count for s in proj.shots),
                    "waiting_reasons": waiting_reasons,
                },
            }

    def get_project_result(
        self,
        project_id: str,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        now_dt = utc_now()
        now = now_dt.isoformat()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            if row["status"] != "done" or not row["final_asset_id"]:
                return {
                    "ready": False,
                    "project_id": project_id,
                    "status": row["status"],
                    "waiting_reason": row["waiting_reason"],
                    "final_asset": None,
                    "download_url": None,
                }
            arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (row["final_asset_id"],)).fetchone()
            if not arow or arow["status"] != "complete":
                return {
                    "ready": False,
                    "project_id": project_id,
                    "status": row["status"],
                    "waiting_reason": "final_asset_incomplete",
                    "final_asset": None,
                    "download_url": None,
                }
            dl_token = f"dl_{secrets.token_urlsafe(24)}"
            expires_at = (now_dt + timedelta(seconds=self.download_ticket_ttl_seconds)).isoformat()
            conn.execute(
                """
                INSERT INTO media_tickets(token, ticket_type, asset_id, project_id, owner_id, expires_at, used, created_at)
                VALUES (?, 'download', ?, ?, ?, ?, 0, ?)
                """,
                (dl_token, arow["id"], project_id, row["owner_id"], expires_at, now),
            )
            asset = self._row_to_asset(arow)
            return {
                "ready": True,
                "project_id": project_id,
                "revision_id": row["current_revision_id"],
                "status": "done",
                "final_asset": asset.model_dump(),
                "download_ticket": dl_token,
                "download_url": f"/api/cinema/media/download/{dl_token}",
                "expires_at": expires_at,
            }

    def cancel_project(
        self,
        project_id: str,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> dict[str, Any]:
        now = iso_now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            self._assert_owner(row["owner_id"], caller_owner_id, is_admin)
            conn.execute(
                "UPDATE cinema_projects SET status='cancelled', waiting_reason='cancelled_by_user', updated_at=? WHERE id=?",
                (now, project_id),
            )
            conn.execute(
                "UPDATE cinema_revisions SET status='cancelled', updated_at=? WHERE project_id=? AND status!='done'",
                (now, project_id),
            )
            conn.execute(
                "UPDATE cinema_shots SET phase='cancelled', waiting_reason='cancelled_by_user', updated_at=? WHERE project_id=? AND phase!='done'",
                (now, project_id),
            )
            conn.execute(
                "UPDATE goals SET status='paused', updated_at=? WHERE id=?",
                (now, row["goal_id"]),
            )
            # Stop assigning pending tasks (in-flight Muse calls may finish externally but are ignored)
            cur = conn.execute(
                "UPDATE tasks SET status='failed', feedback='Cancelled by video_cancel', attempt_count=max_retries, updated_at=? WHERE goal_id=? AND status IN ('pending', 'assigned')",
                (now, row["goal_id"]),
            )
            self.db._insert_message(
                conn,
                sender_id=caller_owner_id,
                recipient_id=None,
                kind="system",
                content=f"Cinema project {project_id} cancelled; stopped {cur.rowcount} queued/assigned task(s).",
            )
            return {
                "project_id": project_id,
                "status": "cancelled",
                "stopped_tasks": cur.rowcount,
            }
