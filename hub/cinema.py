"""Shared Cinema Architecture v5 domain service used identically by REST API, Dashboard, SSH Gate, and MCP.

Enforces all Swarm Cinema Architecture v5 invariants (Pages 1-15):
- Zero rendering/transcoding/probing on the VPS (Media Store transfers only).
- Dual-domain independence (`cinema` goals coexist with `code` goals).
- Separate Coding Quality Tier (`standard` / `pro` / `ultra`) and Generation Budget
  (`zero` / `economy` / `balanced` / `cinematic`, default `pro` + `economy`).
- Timeline-vs-Take separation: multiple timeline cuts with different IDs map onto ONE raw
  take/file via `[source_in_sec, source_out_sec]` + optional crop/transform; editable layers
  (price/text/subtitle/logo/mask/code) re-render at 0 generative cost.
- Atomic pre-send reservation across WHOLE-PROJECT cap + ACCOUNT rolling-window cap +
  conditional owner-approved regeneration, issuing a cryptographic one-time `permit_token`
  consumed right at tool execution time.
- Two execution paths (`controlled` vs `chat_only`): strict default blocks uncontrolled chat
  and prepares code preview + manual prompt; optional owner-approved chat dispatch logs
  message_id, keeps internal execution count strictly `None` (unknown, distinct from 0), and
  halts further dispatches on that account & project until reconciled.
- Four independent metering numbers (`sent_messages`, `actual_attempts`, `video_seconds`,
  `reported_usage`) where unknown is ALWAYS `None` (never faked as 0 or guessed from MP4 count).
- Non-destructive revisions on the SAME project ID: edits, tab switches, or tier upgrades NEVER
  reset project generation budget counters.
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
    CINEMA_BUDGET_RANK,
    CINEMA_GENERATION_BUDGET_POLICIES,
    CINEMA_MAX_GENERATIVE_TAKES,
    CINEMA_MAX_SINGLE_CLIP_SECONDS,
    CINEMA_TIER_POLICIES,
    CinemaAccountBudgetRecord,
    CinemaAccountBudgetRequest,
    CinemaAttemptReconcileRequest,
    CinemaEditRequest,
    CinemaEditableLayerRecord,
    CinemaGenerateRequest,
    CinemaImportRequest,
    CinemaPermitConsumeRequest,
    CinemaPlanRequest,
    CinemaProjectPolicyUpdateRequest,
    CinemaProjectRecord,
    CinemaRevisionRecord,
    CinemaShotActionRequest,
    CinemaShotRecord,
    CinemaTakeAttemptRecord,
    CinemaTimelineSegmentRecord,
    CinemaTokenCreateRequest,
    CinemaTokenRecord,
    CinemaUsageObservationRecord,
    CinemaUsageObservationRequest,
    MediaAssetRecord,
    MediaPushChunkRequest,
    MediaPushCompleteRequest,
    MediaPushInitRequest,
    TaskCreateItem,
    build_strict_chat_clip_prompt,
    compute_edit_frame_window,
    compute_plan_tradeoff_summary,
    select_cinema_engine,
)

NON_GENERATIVE_EDIT_LAYERS = frozenset({"subtitle", "price_text", "overlay", "color_mask"})


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _request_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _jload(val: str | None, default: Any) -> Any:
    if not val:
        return default
    try:
        return json.loads(val)
    except (ValueError, TypeError):
        return default


class CinemaService:
    """Unified Cinema Architecture v5 service shared by REST API, Dashboard, SSH Gate, and MCP."""

    def __init__(
        self,
        db: SwarmDB,
        media_store: MediaStore,
        upload_ticket_ttl_seconds: int = 600,
        download_ticket_ttl_seconds: int = 600,
        static_cinema_token: str | None = None,
        default_account_window_seconds: int = 86400,
        default_account_max_attempts: int | None = None,
    ) -> None:
        self.db = db
        self.media_store = media_store
        self.upload_ticket_ttl_seconds = max(30, int(upload_ticket_ttl_seconds))
        self.download_ticket_ttl_seconds = max(30, int(download_ticket_ttl_seconds))
        self.static_cinema_token = static_cinema_token
        self.default_account_window_seconds = max(60, int(default_account_window_seconds))
        self.default_account_max_attempts = default_account_max_attempts
        if self.default_account_max_attempts is not None:
            now = iso_now()
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO cinema_account_budgets(
                        account_tag, max_attempts, window_seconds, max_requested_seconds,
                        chat_policy, updated_by, updated_at
                    ) VALUES ('default', ?, ?, NULL, 'strict', 'config', ?)
                    """,
                    (self.default_account_max_attempts, self.default_account_window_seconds, now),
                )

    # ---------- Scoped Cinema Tokens & Ownership ----------

    def create_cinema_token(self, req: CinemaTokenCreateRequest) -> dict[str, Any]:
        raw_token = req.token or f"cin_{secrets.token_urlsafe(24)}"
        tid = short_id("ctok")
        now = iso_now()
        preview = f"{raw_token[:8]}...{raw_token[-4:]}"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO cinema_tokens(
                    id, owner_id, label, max_generation_budget, token_hash, token_preview, revoked, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (tid, req.owner_id, req.label, req.max_generation_budget, _hash_secret(raw_token), preview, now),
            )
            row = conn.execute("SELECT * FROM cinema_tokens WHERE id=?", (tid,)).fetchone()
        keys = row.keys()
        record = CinemaTokenRecord(
            id=row["id"],
            owner_id=row["owner_id"],
            label=row["label"],
            max_generation_budget=(
                row["max_generation_budget"]
                if "max_generation_budget" in keys and row["max_generation_budget"]
                else "economy"
            ),
            token_preview=row["token_preview"],
            created_at=row["created_at"],
            revoked=bool(row["revoked"]),
        )
        return {"token": raw_token, "record": record.model_dump()}

    def list_cinema_tokens(self) -> list[CinemaTokenRecord]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM cinema_tokens ORDER BY created_at DESC").fetchall()
            out: list[CinemaTokenRecord] = []
            for r in rows:
                keys = r.keys()
                out.append(
                    CinemaTokenRecord(
                        id=r["id"],
                        owner_id=r["owner_id"],
                        label=r["label"],
                        max_generation_budget=(
                            r["max_generation_budget"]
                            if "max_generation_budget" in keys and r["max_generation_budget"]
                            else "economy"
                        ),
                        token_preview=r["token_preview"],
                        created_at=r["created_at"],
                        revoked=bool(r["revoked"]),
                    )
                )
            return out

    def revoke_cinema_token(self, token_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE cinema_tokens SET revoked=1 WHERE id=?", (token_id,))
            return cur.rowcount > 0

    def resolve_cinema_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        if self.static_cinema_token and secrets.compare_digest(token, self.static_cinema_token):
            return {
                "scope": "cinema",
                "owner_id": "cinema",
                "is_admin": False,
                "max_generation_budget": "economy",
            }
        digest = _hash_secret(token)
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM cinema_tokens WHERE token_hash=? AND revoked=0",
                (digest,),
            ).fetchone()
            if not row:
                return None
            keys = row.keys()
            return {
                "scope": "cinema",
                "owner_id": row["owner_id"],
                "is_admin": False,
                "max_generation_budget": (
                    row["max_generation_budget"]
                    if "max_generation_budget" in keys and row["max_generation_budget"]
                    else "economy"
                ),
            }

    def _assert_owner(self, record_owner: str, caller_owner_id: str, is_admin: bool) -> None:
        if is_admin:
            return
        if record_owner != caller_owner_id:
            raise PermissionError(
                f"Access denied: caller '{caller_owner_id}' cannot access resource owned by '{record_owner}'."
            )

    def _assert_project_asset_isolation(
        self,
        arow: sqlite3.Row,
        target_project_id: str,
        effective_owner: str,
        is_admin: bool,
    ) -> None:
        """v5 Page 3 & 15: assets from one project must NOT enter another project without permission."""
        self._assert_owner(arow["owner_id"], effective_owner, is_admin)
        asset_proj = arow["project_id"]
        allowed_shared_imports = {target_project_id, f"imports-{effective_owner}", f"imports-{arow['owner_id']}"}
        if asset_proj and asset_proj not in allowed_shared_imports:
            raise PermissionError(
                f"Project isolation violation: asset '{arow['id']}' belongs to project '{asset_proj}' "
                f"and cannot be used inside project '{target_project_id}'."
            )

    # ---------- Account Rolling-Window Budgets & Owner Policies (v5 Pages 4, 5, 8) ----------

    def _hydrate_account_budget(
        self, conn: sqlite3.Connection, account_tag: str, row: sqlite3.Row | None
    ) -> CinemaAccountBudgetRecord:
        now_dt = utc_now()
        window_seconds = int(row["window_seconds"]) if row else self.default_account_window_seconds
        max_attempts = int(row["max_attempts"]) if (row and row["max_attempts"] is not None) else None
        max_seconds = (
            float(row["max_requested_seconds"])
            if (row and row["max_requested_seconds"] is not None)
            else None
        )
        chat_policy = str(row["chat_policy"]) if (row and row["chat_policy"]) else "strict"
        cutoff = (now_dt - timedelta(seconds=window_seconds)).isoformat()
        used_rows = conn.execute(
            """
            SELECT requested_seconds FROM cinema_take_attempts
            WHERE account_tag=? AND status != 'released_not_sent' AND created_at >= ?
            """,
            (account_tag, cutoff),
        ).fetchall()
        used_att = len(used_rows)
        used_sec = round(sum(float(r["requested_seconds"] or 0.0) for r in used_rows), 2)
        unc_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM cinema_take_attempts WHERE account_tag=? AND status='uncertain' AND reconciled=0",
            (account_tag,),
        ).fetchone()
        unc_halt = bool(unc_row and int(unc_row["cnt"]) > 0)
        rem_att = None if max_attempts is None else max(0, max_attempts - used_att)
        rem_sec = None if max_seconds is None else round(max(0.0, max_seconds - used_sec), 2)
        return CinemaAccountBudgetRecord(
            account_tag=account_tag,
            max_attempts=max_attempts,
            window_seconds=window_seconds,
            max_requested_seconds=max_seconds,
            chat_policy=chat_policy,  # type: ignore[arg-type]
            used_attempts_in_window=used_att,
            used_requested_seconds_in_window=used_sec,
            remaining_attempts=rem_att,
            remaining_requested_seconds=rem_sec,
            uncertain_halt=unc_halt,
            updated_by=row["updated_by"] if row else "default",
            updated_at=row["updated_at"] if row else now_dt.isoformat(),
        )

    def set_account_budget(self, account_tag: str, req: CinemaAccountBudgetRequest) -> CinemaAccountBudgetRecord:
        acct = (account_tag or "default").strip() or "default"
        now = iso_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO cinema_account_budgets(
                    account_tag, max_attempts, window_seconds, max_requested_seconds,
                    chat_policy, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_tag) DO UPDATE SET
                    max_attempts=excluded.max_attempts,
                    window_seconds=excluded.window_seconds,
                    max_requested_seconds=excluded.max_requested_seconds,
                    chat_policy=excluded.chat_policy,
                    updated_by=excluded.updated_by,
                    updated_at=excluded.updated_at
                """,
                (
                    acct,
                    req.max_attempts,
                    req.window_seconds,
                    req.max_requested_seconds,
                    req.chat_policy,
                    req.updated_by,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM cinema_account_budgets WHERE account_tag=?", (acct,)).fetchone()
            return self._hydrate_account_budget(conn, acct, row)

    def get_account_budget(self, account_tag: str) -> CinemaAccountBudgetRecord:
        acct = (account_tag or "default").strip() or "default"
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM cinema_account_budgets WHERE account_tag=?", (acct,)).fetchone()
            return self._hydrate_account_budget(conn, acct, row)

    def list_account_budgets(self) -> list[CinemaAccountBudgetRecord]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM cinema_account_budgets ORDER BY account_tag ASC").fetchall()
            return [self._hydrate_account_budget(conn, r["account_tag"], r) for r in rows]

    def update_project_policy(
        self,
        project_id: str,
        req: CinemaProjectPolicyUpdateRequest,
    ) -> CinemaProjectRecord:
        """Owner-only budget/regen/chat policy update. NEVER resets consumed project counters (v5 Page 4 & 8)."""
        now = iso_now()
        with self.db.transaction() as conn:
            prow = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not prow:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            pkeys = prow.keys()
            cur_budget = (
                prow["generation_budget"]
                if "generation_budget" in pkeys and prow["generation_budget"]
                else "economy"
            )
            cur_regen = bool(prow["allow_regeneration"]) if "allow_regeneration" in pkeys else False
            cur_chat = bool(prow["allow_uncontrolled_chat"]) if "allow_uncontrolled_chat" in pkeys else False
            cur_acct = prow["account_tag"] if "account_tag" in pkeys and prow["account_tag"] else "default"

            new_budget = req.generation_budget if req.generation_budget is not None else cur_budget
            new_regen = req.allow_regeneration if req.allow_regeneration is not None else cur_regen
            new_chat = req.allow_uncontrolled_chat if req.allow_uncontrolled_chat is not None else cur_chat
            new_acct = req.account_tag if req.account_tag is not None else cur_acct

            if new_budget == "zero":
                new_regen = False
                new_chat = False
            elif new_budget == "economy":
                new_regen = False

            max_att = int(CINEMA_GENERATION_BUDGET_POLICIES[new_budget]["max_attempts"])
            conn.execute(
                """
                UPDATE cinema_projects
                SET generation_budget=?, max_generative_takes=?, allow_regeneration=?,
                    allow_uncontrolled_chat=?, account_tag=?, updated_at=?
                WHERE id=?
                """,
                (new_budget, max_att, 1 if new_regen else 0, 1 if new_chat else 0, new_acct, now, project_id),
            )
            self.db._insert_message(
                conn,
                sender_id=req.updated_by,
                recipient_id=None,
                kind="system",
                content=(
                    f"Owner updated Cinema policy for {project_id}: budget={new_budget}, "
                    f"allow_regen={new_regen}, allow_chat={new_chat}, account={new_acct} (consumed history preserved)."
                ),
            )
            updated = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            return self._hydrate_project(conn, updated)

    # ---------- Usage Meter Observations (v5 Page 6) ----------

    def record_usage_observation(self, req: CinemaUsageObservationRequest) -> CinemaUsageObservationRecord:
        """Log before/after/standalone account usage indicator. Unknown/concurrent delta stays None."""
        oid = short_id("uobs")
        now = iso_now()
        attributed_delta: float | None = None
        with self.db.transaction() as conn:
            if (
                req.phase == "after"
                and (req.take_attempt_id or req.project_id)
                and req.indicator_value is not None
                and not req.concurrent_usage_detected
                and req.counter_updated is not False
            ):
                if req.take_attempt_id:
                    before_row = conn.execute(
                        """
                        SELECT indicator_value FROM cinema_usage_observations
                        WHERE take_attempt_id=? AND phase='before' AND indicator_value IS NOT NULL
                        ORDER BY observed_at DESC LIMIT 1
                        """,
                        (req.take_attempt_id,),
                    ).fetchone()
                else:
                    before_row = conn.execute(
                        """
                        SELECT indicator_value FROM cinema_usage_observations
                        WHERE account_tag=? AND project_id=? AND phase='before' AND indicator_value IS NOT NULL
                        ORDER BY observed_at DESC LIMIT 1
                        """,
                        (req.account_tag, req.project_id),
                    ).fetchone()
                if before_row and before_row["indicator_value"] is not None:
                    delta = round(float(req.indicator_value) - float(before_row["indicator_value"]), 4)
                    # If counter did not change and counter_updated wasn't explicitly confirmed, keep delta unknown
                    if delta != 0.0 or req.counter_updated is True:
                        attributed_delta = delta
            conn.execute(
                """
                INSERT INTO cinema_usage_observations(
                    id, account_tag, project_id, take_attempt_id, phase, window_type,
                    indicator_value, indicator_unit, concurrent_usage_detected,
                    counter_updated, attributed_delta, raw_output, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    req.account_tag,
                    req.project_id,
                    req.take_attempt_id,
                    req.phase,
                    req.window_type,
                    req.indicator_value,
                    req.indicator_unit,
                    1 if req.concurrent_usage_detected else 0,
                    None if req.counter_updated is None else (1 if req.counter_updated else 0),
                    attributed_delta,
                    req.raw_output,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM cinema_usage_observations WHERE id=?", (oid,)).fetchone()
        return self._row_to_usage_obs(row)

    def list_usage_observations(
        self, account_tag: str | None = None, project_id: str | None = None, limit: int = 50
    ) -> list[CinemaUsageObservationRecord]:
        with self.db.read() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if account_tag:
                clauses.append("account_tag=?")
                params.append(account_tag)
            if project_id:
                clauses.append("project_id=?")
                params.append(project_id)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(max(1, min(int(limit), 200)))
            rows = conn.execute(
                f"SELECT * FROM cinema_usage_observations {where} ORDER BY observed_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return [self._row_to_usage_obs(r) for r in rows]

    # ---------- Project Archive Search (v5 Page 3: Strict Project Isolation) ----------

    def search_project_archive(
        self,
        project_id: str,
        kind: str | None = None,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
    ) -> list[MediaAssetRecord]:
        """Return ONLY complete assets belonging strictly to this project (never cross-project)."""
        with self.db.read() as conn:
            prow = conn.execute("SELECT owner_id FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            if not prow:
                raise ValueError(f"Cinema project '{project_id}' not found.")
            self._assert_owner(prow["owner_id"], caller_owner_id, is_admin)
            if kind:
                rows = conn.execute(
                    "SELECT * FROM media_assets WHERE project_id=? AND status='complete' AND kind=? ORDER BY created_at DESC",
                    (project_id, kind),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM media_assets WHERE project_id=? AND status='complete' ORDER BY created_at DESC",
                    (project_id,),
                ).fetchall()
            return [self._row_to_asset(r) for r in rows]

    # ---------- Row Mappers ----------

    def _row_to_usage_obs(self, row: sqlite3.Row) -> CinemaUsageObservationRecord:
        return CinemaUsageObservationRecord(
            id=row["id"],
            account_tag=row["account_tag"],
            project_id=row["project_id"],
            take_attempt_id=row["take_attempt_id"],
            phase=row["phase"],
            window_type=row["window_type"],
            indicator_value=float(row["indicator_value"]) if row["indicator_value"] is not None else None,
            indicator_unit=row["indicator_unit"],
            concurrent_usage_detected=bool(row["concurrent_usage_detected"]),
            counter_updated=None if row["counter_updated"] is None else bool(row["counter_updated"]),
            attributed_delta=float(row["attributed_delta"]) if row["attributed_delta"] is not None else None,
            raw_output=row["raw_output"],
            observed_at=row["observed_at"],
        )

    def _row_to_asset(self, row: sqlite3.Row) -> MediaAssetRecord:
        meta = _jload(row["metadata_json"], {})
        if not isinstance(meta, dict):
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
        return CinemaRevisionRecord(
            id=row["id"],
            project_id=row["project_id"],
            parent_revision_id=row["parent_revision_id"],
            version_number=int(row["version_number"] or 1),
            mode=row["mode"],
            instruction=row["instruction"],
            edit_spec=_jload(row["edit_spec_json"], None),
            status=row["status"],
            final_asset_id=row["final_asset_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_timeline_segment(self, row: sqlite3.Row) -> CinemaTimelineSegmentRecord:
        return CinemaTimelineSegmentRecord(
            id=row["id"],
            project_id=row["project_id"],
            revision_id=row["revision_id"],
            seq_index=int(row["seq_index"]),
            title=row["title"],
            segment_type=row["segment_type"],
            timeline_start_sec=float(row["timeline_start_sec"]),
            timeline_end_sec=float(row["timeline_end_sec"]),
            source_shot_id=row["source_shot_id"],
            source_take_id=row["source_take_id"],
            source_asset_id=row["source_asset_id"],
            source_in_sec=float(row["source_in_sec"] or 0.0),
            source_out_sec=float(row["source_out_sec"] or 0.0),
            crop_transform=_jload(row["crop_transform_json"], None),
            editable_layer_key=row["editable_layer_key"],
            reused_from_archive=bool(row["reused_from_archive"]),
            audio_source=row["audio_source"] or "original",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_editable_layer(self, row: sqlite3.Row) -> CinemaEditableLayerRecord:
        return CinemaEditableLayerRecord(
            id=row["id"],
            project_id=row["project_id"],
            revision_id=row["revision_id"],
            layer_key=row["layer_key"],
            layer_type=row["layer_type"],
            content=_jload(row["content_json"], {}),
            code_asset_id=row["code_asset_id"],
            dependency_versions=_jload(row["dependency_versions_json"], {}),
            font_versions=_jload(row["font_versions_json"], {}),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_take_attempt(self, row: sqlite3.Row) -> CinemaTakeAttemptRecord:
        return CinemaTakeAttemptRecord(
            id=row["id"],
            project_id=row["project_id"],
            shot_id=row["shot_id"],
            revision_id=row["revision_id"],
            account_tag=row["account_tag"],
            node_id=row["node_id"],
            operation_type=row["operation_type"],
            control_path=row["control_path"],
            requested_seconds=float(row["requested_seconds"] or 0.0),
            delivered_seconds=float(row["delivered_seconds"]) if row["delivered_seconds"] is not None else None,
            input_video_seconds=float(row["input_video_seconds"] or 0.0),
            permit_consumed=bool(row["permit_consumed"]),
            permit_consumed_at=row["permit_consumed_at"],
            provider_job_id=row["provider_job_id"],
            chat_message_id=row["chat_message_id"],
            internal_execution_count=(
                int(row["internal_execution_count"]) if row["internal_execution_count"] is not None else None
            ),
            status=row["status"],
            provider_refunded=bool(row["provider_refunded"]),
            refund_note=row["refund_note"],
            reconciled=bool(row["reconciled"]),
            reconciled_by=row["reconciled_by"],
            reconciled_notes=row["reconciled_notes"],
            asset_id=row["asset_id"],
            asset_sha256=row["asset_sha256"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_shot(self, conn: sqlite3.Connection, row: sqlite3.Row) -> CinemaShotRecord:
        keys = row.keys()
        trow = conn.execute("SELECT status FROM tasks WHERE id=?", (row["task_id"],)).fetchone()
        tstatus = trow["status"] if trow else "pending"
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
            render_stage=row["render_stage"] if "render_stage" in keys and row["render_stage"] else "final",
            operation_type=row["operation_type"] if "operation_type" in keys and row["operation_type"] else "generate",
            requested_seconds=float(row["requested_seconds"]) if "requested_seconds" in keys and row["requested_seconds"] is not None else float(row["duration_sec"]),
            reused_asset_id=row["reused_asset_id"] if "reused_asset_id" in keys else None,
            manual_prompt=row["manual_prompt"] if "manual_prompt" in keys else None,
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
            max_code_fixes=(int(row["max_code_fixes"]) if row["max_code_fixes"] is not None else 3),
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
        keys = row.keys()
        pid = row["id"]
        rev_rows = conn.execute(
            "SELECT * FROM cinema_revisions WHERE project_id=? ORDER BY version_number ASC",
            (pid,),
        ).fetchall()
        shot_rows = conn.execute(
            "SELECT * FROM cinema_shots WHERE project_id=? ORDER BY seq_index ASC, created_at ASC",
            (pid,),
        ).fetchall()
        seg_rows = conn.execute(
            "SELECT * FROM cinema_timeline_segments WHERE project_id=? ORDER BY seq_index ASC, created_at ASC",
            (pid,),
        ).fetchall()
        layer_rows = conn.execute(
            "SELECT * FROM cinema_editable_layers WHERE project_id=? ORDER BY created_at ASC",
            (pid,),
        ).fetchall()
        att_rows = conn.execute(
            "SELECT * FROM cinema_take_attempts WHERE project_id=? ORDER BY created_at ASC",
            (pid,),
        ).fetchall()

        gen_budget = (
            row["generation_budget"]
            if "generation_budget" in keys and row["generation_budget"]
            else "economy"
        )
        acct = row["account_tag"] if "account_tag" in keys and row["account_tag"] else "default"
        budget_status = self.db.compute_cinema_budget_status(conn, pid, account_tag=acct)
        metering = self.db.compute_cinema_metering(conn, pid, account_tag=acct)
        tier = row["quality_tier"] or "pro"

        return CinemaProjectRecord(
            id=pid,
            goal_id=row["goal_id"],
            owner_id=row["owner_id"],
            idempotency_key=row["idempotency_key"],
            title=row["title"],
            prompt=row["prompt"],
            mode=row["mode"],
            duration_sec=float(row["duration_sec"]),
            aspect_ratio=row["aspect_ratio"],
            fps=int(row["fps"]),
            quality=tier,
            quality_tier=tier,
            generation_budget=gen_budget,
            account_tag=acct,
            allow_regeneration=bool(row["allow_regeneration"]) if "allow_regeneration" in keys else False,
            allow_uncontrolled_chat=bool(row["allow_uncontrolled_chat"]) if "allow_uncontrolled_chat" in keys else False,
            control_path=metering["control_path"],
            engine_override=row["engine_override"],
            status=row["status"],
            waiting_reason=row["waiting_reason"],
            current_revision_id=row["current_revision_id"],
            base_asset_id=row["base_asset_id"],
            final_asset_id=row["final_asset_id"],
            max_generative_takes=int(
                CINEMA_GENERATION_BUDGET_POLICIES.get(gen_budget, CINEMA_GENERATION_BUDGET_POLICIES["economy"])["max_attempts"]
            ),
            reference_asset_ids=_jload(row["reference_asset_ids_json"], []),
            edit_spec=_jload(row["edit_spec_json"], None),
            plan_summary=_jload(row["plan_summary_json"], None) if "plan_summary_json" in keys else None,
            shots=[self._row_to_shot(conn, sr) for sr in shot_rows],
            revisions=[self._row_to_revision(rr) for rr in rev_rows],
            timeline_segments=[self._row_to_timeline_segment(sg) for sg in seg_rows],
            editable_layers=[self._row_to_editable_layer(lr) for lr in layer_rows],
            take_attempts=[self._row_to_take_attempt(ar) for ar in att_rows],
            metering=metering,
            budget_status=budget_status,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ---------- Project Lifecycle: Generate, Edit, Import, Plan, Cancel ----------

    def generate_video(
        self,
        req: CinemaGenerateRequest,
        caller_owner_id: str = "admin",
        is_admin: bool = True,
        token_max_budget: str = "economy",
    ) -> CinemaProjectRecord:
        effective_owner = (req.owner_id if (is_admin and req.owner_id) else caller_owner_id) or "admin"

        # v5 Page 8: Only owner/admin can raise generation_budget above token ceiling or authorize regen/chat!
        if not is_admin:
            max_rank = CINEMA_BUDGET_RANK.get(token_max_budget, 1)
            req_rank = CINEMA_BUDGET_RANK.get(req.generation_budget, 1)
            if req_rank > max_rank:
                raise PermissionError(
                    f"Scoped Cinema client cannot request generation_budget='{req.generation_budget}' "
                    f"(owner ceiling is '{token_max_budget}'). Only the owner can raise budget."
                )
            if req.allow_uncontrolled_chat:
                raise PermissionError(
                    "Only the owner can authorize uncontrolled chat-mode video consumption."
                )
            if req.allow_regeneration:
                raise PermissionError(
                    "Only the owner can authorize conditional video regeneration."
                )

        allow_regen = bool(req.allow_regeneration) if req.generation_budget in ("balanced", "cinematic") else False
        allow_chat = bool(req.allow_uncontrolled_chat) if req.generation_budget != "zero" else False
        budget_policy = CINEMA_GENERATION_BUDGET_POLICIES[req.generation_budget]
        max_takes = int(budget_policy["max_attempts"])

        fp = _request_fingerprint(
            {
                "mode": "generate",
                "prompt": req.prompt.strip(),
                "duration_sec": req.duration_sec,
                "aspect_ratio": req.aspect_ratio,
                "fps": req.fps,
                "quality_tier": req.quality_tier,
                "generation_budget": req.generation_budget,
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

            # Verify referenced assets belong to caller and respect project isolation (v5 Page 3)
            for aid in req.reference_asset_ids:
                arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (aid,)).fetchone()
                if not arow:
                    raise ValueError(f"Reference asset '{aid}' not found.")
                self._assert_project_asset_isolation(arow, pid, effective_owner, is_admin)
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
                    mode, duration_sec, aspect_ratio, fps, quality_tier, generation_budget,
                    account_tag, allow_regeneration, allow_uncontrolled_chat,
                    engine_override, status, waiting_reason, current_revision_id,
                    base_asset_id, final_asset_id, max_generative_takes,
                    reference_asset_ids_json, edit_spec_json, plan_summary_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'generate', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planning', NULL, ?, NULL, NULL, ?, ?, NULL, NULL, ?, ?)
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
                    req.generation_budget,
                    req.account_tag,
                    1 if allow_regen else 0,
                    1 if allow_chat else 0,
                    req.engine_override,
                    rev_id,
                    max_takes,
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
                    "quality": req.quality_tier,
                    "quality_tier": req.quality_tier,
                    "generation_budget": req.generation_budget,
                    "account_tag": req.account_tag,
                    "engine_override": req.engine_override,
                    "reference_asset_ids": req.reference_asset_ids,
                    "max_attempts": max_takes,
                    "max_requested_seconds": budget_policy["max_requested_seconds"],
                    "max_regenerations": budget_policy["max_regenerations"],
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
                    f"@coordinator New Cinema v5 project {pid} "
                    f"(quality={req.quality_tier}, budget={req.generation_budget}, {req.duration_sec}s, {req.aspect_ratio}): "
                    f"{title}. Search archive, plan timeline & takes via cinema-plan."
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
        """Non-destructive frame-exact edit creating a new revision on the SAME project (v5 Page 4 & 13).

        NEVER resets project generation budget counters or grants fresh generation quota!
        """
        effective_owner = (req.owner_id if (is_admin and req.owner_id) else caller_owner_id) or "admin"
        frame_window = compute_edit_frame_window(req.start_sec, req.end_sec, fps=req.fps)
        edit_layer = (req.edit_layer or ("subtitle" if req.subtitle_only else "auto")).lower()
        is_non_generative_layer = (
            req.subtitle_only
            or edit_layer in NON_GENERATIVE_EDIT_LAYERS
            or bool(req.editable_layer_key)
        )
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
                "edit_layer": edit_layer,
                "editable_layer_key": req.editable_layer_key,
                "layer_patch": req.layer_patch,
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
                if proj_row:
                    self._assert_project_asset_isolation(arow, proj_row["id"], effective_owner, is_admin)
                else:
                    self._assert_owner(arow["owner_id"], effective_owner, is_admin)
                if arow["status"] != "complete":
                    raise ValueError(f"Base asset '{base_asset_id}' is not complete (status='{arow['status']}').")
            elif not proj_row:
                raise ValueError("video_edit requires either project_id or base_asset_id.")

            # Determine edit engine: price/text/subtitle/logo/overlay/color_mask NEVER touch video generator!
            if req.subtitle_only or edit_layer in ("subtitle", "overlay", "color_mask"):
                engine = "ffmpeg_master"
                is_generative_edit = False
            elif edit_layer == "price_text" or (req.editable_layer_key and edit_layer != "generative"):
                engine = "motion_code"
                is_generative_edit = False
            elif edit_layer == "generative" or req.engine_override == "muse_cinema":
                engine = "muse_cinema"
                is_generative_edit = True
            elif req.engine_override:
                engine = req.engine_override
                is_generative_edit = engine in ("muse_cinema", "hybrid")
            else:
                engine = "ffmpeg_master"
                is_generative_edit = False

            tier = req.quality_tier or (proj_row["quality_tier"] if proj_row else "pro")
            edit_spec = {
                **frame_window,
                "instruction": req.instruction,
                "base_asset_id": base_asset_id,
                "parent_revision_id": parent_rev_id,
                "keep_original_audio": req.keep_original_audio,
                "locked_elements": list(req.locked_elements),
                "subtitle_only": req.subtitle_only,
                "edit_layer": edit_layer,
                "editable_layer_key": req.editable_layer_key,
                "layer_patch": req.layer_patch,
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
                gen_budget = "zero" if is_non_generative_layer else "economy"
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
                        mode, duration_sec, aspect_ratio, fps, quality_tier, generation_budget,
                        account_tag, allow_regeneration, allow_uncontrolled_chat,
                        engine_override, status, waiting_reason, current_revision_id,
                        base_asset_id, final_asset_id, max_generative_takes,
                        reference_asset_ids_json, edit_spec_json, plan_summary_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'edit', ?, '16:9', ?, ?, ?, 'default', 0, 0, ?, 'producing', NULL, ?, ?, NULL, ?, '[]', ?, NULL, ?, ?)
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
                        gen_budget,
                        engine,
                        rev_id,
                        base_asset_id,
                        int(CINEMA_GENERATION_BUDGET_POLICIES[gen_budget]["max_attempts"]),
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
                # v5 Page 4 & 13: NEVER reset generation_budget, max_generative_takes, or consumed attempts!
                # Preserve previous approved final_asset_id so it stays usable if edit hits waiting_for_budget!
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

            # Update editable layer record if targeting a reusable layer (v5 Page 13)
            if req.editable_layer_key:
                existing_layer = conn.execute(
                    "SELECT * FROM cinema_editable_layers WHERE project_id=? AND layer_key=? ORDER BY created_at DESC LIMIT 1",
                    (pid, req.editable_layer_key),
                ).fetchone()
                merged_content = {
                    **(_jload(existing_layer["content_json"], {}) if existing_layer else {}),
                    **(req.layer_patch or {"instruction": req.instruction}),
                }
                conn.execute(
                    """
                    INSERT INTO cinema_editable_layers(
                        id, project_id, revision_id, layer_key, layer_type, content_json,
                        code_asset_id, dependency_versions_json, font_versions_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        short_id("lyr"),
                        pid,
                        rev_id,
                        req.editable_layer_key,
                        existing_layer["layer_type"] if existing_layer else ("price" if edit_layer == "price_text" else "text"),
                        json.dumps(merged_content, ensure_ascii=False),
                        existing_layer["code_asset_id"] if existing_layer else None,
                        existing_layer["dependency_versions_json"] if existing_layer else "{}",
                        existing_layer["font_versions_json"] if existing_layer else "{}",
                        now,
                        now,
                    ),
                )

            # Re-check BOTH project & account budgets if generative edit is requested (v5 Page 13)
            req_sec = float(req.requested_seconds or min(CINEMA_MAX_SINGLE_CLIP_SECONDS, max(1.0, req.end_sec - req.start_sec)))
            edit_waiting_reason: str | None = None
            rev_status = "producing"
            if is_generative_edit:
                bstatus = self.db.compute_cinema_budget_status(conn, pid)
                if bstatus["uncertain_halt"]:
                    edit_waiting_reason = "waiting_for_reconciliation"
                    rev_status = "waiting_for_reconciliation"
                elif bstatus["effective_remaining_attempts"] <= 0 or bstatus["effective_remaining_seconds"] < req_sec:
                    edit_waiting_reason = f"waiting_for_budget:{bstatus['generation_budget']}"
                    rev_status = "waiting_for_budget"
                    conn.execute(
                        "UPDATE cinema_projects SET status='waiting_for_budget', waiting_reason=?, updated_at=? WHERE id=?",
                        (edit_waiting_reason, now, pid),
                    )

            conn.execute(
                """
                INSERT INTO cinema_revisions(
                    id, project_id, parent_revision_id, version_number, mode, instruction,
                    edit_spec_json, status, final_asset_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'edit', ?, ?, ?, NULL, ?, ?)
                """,
                (rev_id, pid, parent_rev_id, version_number, req.instruction, json.dumps(edit_spec), rev_status, now, now),
            )

            shot_id = short_id("shot")
            task_id = short_id("task")
            policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
            max_code_fixes = int(policy["max_code_fixes"])
            if edit_waiting_reason:
                initial_phase = "waiting_for_budget" if "budget" in edit_waiting_reason else "waiting_for_reconciliation"
                task_kind = "video_edit"
                req_caps = ["video_gen", "video_edit"]
                pref_provider = "muse"
            elif engine == "motion_code":
                initial_phase = "authoring"
                task_kind = "video_code"
                req_caps = ["ffmpeg_code"] if tier == "standard" else []
                pref_provider = "muse" if tier == "standard" else "antigravity"
            elif engine == "ffmpeg_master":
                initial_phase = "waiting_for_renderer"
                task_kind = "video_edit"
                req_caps = ["ffmpeg_code"]
                pref_provider = "muse" if tier in ("standard", "pro") else None
            else:
                initial_phase = "rendering"
                task_kind = "video_edit"
                req_caps = ["video_gen", "video_edit"]
                pref_provider = "muse"

            bstatus_now = self.db.compute_cinema_budget_status(conn, pid)
            proj_max_gen = int(bstatus_now["project_cap"]["max_attempts"])
            cinema_meta = {
                "project_id": pid,
                "revision_id": rev_id,
                "shot_id": shot_id,
                "engine": engine,
                "quality_tier": tier,
                "phase": initial_phase,
                "waiting_reason": edit_waiting_reason,
                "operation_type": "generative_edit" if is_generative_edit else "generate",
                "requested_seconds": req_sec if is_generative_edit else 0.0,
                "render_stage": "final",
                "is_final_cut": True,
                "subtitle_only": req.subtitle_only,
                "edit_layer": edit_layer,
                "editable_layer_key": req.editable_layer_key,
                "edit_window": edit_spec,
                "base_asset_id": base_asset_id,
                "max_code_fixes": max_code_fixes,
                "max_generative_takes": 0 if not is_generative_edit else proj_max_gen,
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
                ) VALUES (?, ?, ?, ?, 'medium', ?, 1, 80, 'pending', '[]', '[]', ?, ?, ?, NULL, '[]', 0, 5, NULL, NULL, NULL, 2, 0, 1, 0, 1, 0, 0, 'normal', NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    gid,
                    f"Edit {req.start_sec}s-{req.end_sec}s (rev v{version_number})",
                    req.instruction,
                    task_kind,
                    pref_provider,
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
                    start_sec, end_sec, duration_sec, engine, quality_tier, render_stage,
                    operation_type, requested_seconds, phase, waiting_reason,
                    depends_on_shot_ids_json, max_generative_takes, max_code_fixes,
                    reference_asset_ids_json, edit_window_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 'final', ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?)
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
                    "generative_edit" if is_generative_edit else "generate",
                    req_sec if is_generative_edit else 0.0,
                    initial_phase,
                    edit_waiting_reason,
                    0 if not is_generative_edit else proj_max_gen,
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
                    f"@coordinator Non-destructive edit revision v{version_number} ({rev_id}) on {pid} "
                    f"for frames {frame_window['start_frame']}..{frame_window['end_frame']} "
                    f"(engine={engine}, layer={edit_layer}, waiting={edit_waiting_reason or 'none'})."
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
        """Support 3 import routes: upload_ticket, source_url (anti-SSRF + IP pinning), or media_push (SSH-RPC)."""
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
                    self.media_store.init_file(
                        disk_path, expected_size_bytes=req.expected_size_bytes or existing["expected_size_bytes"]
                    )
                    conn.execute(
                        "UPDATE media_assets SET received_bytes=?, updated_at=? WHERE id=?",
                        (received, now, existing["id"]),
                    )
                    existing = conn.execute("SELECT * FROM media_assets WHERE id=?", (existing["id"],)).fetchone()
                return {"resumed": True, "asset": self._row_to_asset(existing).model_dump()}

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
            existing_meta = _jload(row["metadata_json"], {})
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
            if row["take_attempt_id"]:
                conn.execute(
                    "UPDATE cinema_take_attempts SET asset_id=?, asset_sha256=?, updated_at=? WHERE id=?",
                    (row["id"], digest, now, row["take_attempt_id"]),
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

    # ---------- Storyboard & Timeline Planning (v5 Pages 3, 4, 12, 14) ----------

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

            pkeys = prow.keys()
            gid = prow["goal_id"]
            rev_id = prow["current_revision_id"] or short_id("rev")
            default_tier = prow["quality_tier"]
            gen_budget = (
                prow["generation_budget"]
                if "generation_budget" in pkeys and prow["generation_budget"]
                else "economy"
            )
            max_gen = int(
                CINEMA_GENERATION_BUDGET_POLICIES.get(gen_budget, CINEMA_GENERATION_BUDGET_POLICIES["economy"])["max_attempts"]
            )
            proj_owner = prow["owner_id"]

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
            summary_shots: list[dict[str, Any]] = []

            for idx, sh in enumerate(req.shots, start=1):
                shot_id = short_id("shot")
                skey = sh.key or f"shot_{idx}"
                key_to_shot_id[skey] = shot_id

                # Validate project isolation on reused or reference assets (v5 Page 3)
                for aid in list(sh.reference_asset_ids) + ([sh.reused_asset_id] if sh.reused_asset_id else []):
                    arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (aid,)).fetchone()
                    if not arow:
                        raise ValueError(f"Referenced asset '{aid}' not found.")
                    self._assert_project_asset_isolation(arow, project_id, proj_owner, is_admin=False)
                    if arow["status"] != "complete":
                        raise ValueError(f"Referenced asset '{aid}' is not complete.")

                engine = sh.engine or prow["engine_override"] or select_cinema_engine(
                    needs_realism=sh.needs_realism,
                    needs_exact_text_or_ui=sh.needs_exact_text_or_ui,
                    existing_clip_only=sh.existing_clip_only or bool(sh.reused_asset_id),
                )
                if sh.reused_asset_id and engine == "muse_cinema":
                    # Existing suitable archive clip -> 0 generative calls! (v5 Page 3 & 12)
                    engine = "ffmpeg_master"

                tier = sh.quality_tier or default_tier
                policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
                max_code_fixes = int(policy["max_code_fixes"])
                dur_sec = max(0.5, sh.end_sec - sh.start_sec)
                req_sec = float(sh.requested_seconds) if sh.requested_seconds is not None else dur_sec
                if engine in ("muse_cinema", "hybrid") and not sh.reused_asset_id:
                    if req_sec > CINEMA_MAX_SINGLE_CLIP_SECONDS:
                        raise ValueError(
                            f"Single generative clip '{sh.title}' requests {req_sec}s, exceeding Meta/Muse max of {CINEMA_MAX_SINGLE_CLIP_SECONDS}s (split into <=30s clips)."
                        )

                manual_prompt: str | None = None
                waiting_reason: str | None = None

                if engine == "motion_code":
                    task_kind = "video_code"
                    phase = "concept_select" if policy["multi_concept"] and not sh.concept_options else "authoring"
                    req_caps = ["ffmpeg_code"] if tier == "standard" else []
                    pref_provider = "muse" if tier == "standard" else "antigravity"
                elif engine == "hybrid":
                    task_kind = "video_shot"
                    manual_prompt = build_strict_chat_clip_prompt(sh.prompt, req_sec)
                    if gen_budget == "zero" and not sh.reused_asset_id:
                        phase = "waiting_for_budget"
                        waiting_reason = "waiting_for_budget:zero"
                    else:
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
                    manual_prompt = build_strict_chat_clip_prompt(sh.prompt, req_sec)
                    if gen_budget == "zero":
                        phase = "waiting_for_budget"
                        waiting_reason = "waiting_for_budget:zero"
                    else:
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
                    "render_stage": sh.render_stage,
                    "operation_type": sh.operation_type,
                    "requested_seconds": req_sec if engine in ("muse_cinema", "hybrid") and not sh.reused_asset_id else 0.0,
                    "input_video_seconds": sh.input_video_seconds,
                    "reused_asset_id": sh.reused_asset_id,
                    "manual_prompt": manual_prompt,
                    "required_render_features": list(sh.required_render_features),
                    "editable_layer_key": sh.editable_layer_key,
                    "phase": phase,
                    "waiting_reason": waiting_reason,
                    "review_stage": "code_layer" if engine in ("motion_code", "hybrid") else "final",
                    "start_sec": sh.start_sec,
                    "end_sec": sh.end_sec,
                    "duration_sec": dur_sec,
                    "reference_asset_ids": list(sh.reference_asset_ids),
                    "requires_audio": sh.requires_audio,
                    "requires_lip_sync": sh.requires_lip_sync,
                    "concept_options": list(sh.concept_options),
                    "selected_concept_id": None,
                    "max_generative_takes": max_gen if engine in ("muse_cinema", "hybrid") else 0,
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
                        "waiting_reason": waiting_reason,
                        "requested_seconds": cinema_meta["requested_seconds"],
                        "manual_prompt": manual_prompt,
                        "max_code_fixes": max_code_fixes,
                    }
                )
                summary_shots.append(
                    {
                        "shot_id": shot_id,
                        "engine": engine,
                        "requested_seconds": cinema_meta["requested_seconds"],
                        "duration_sec": dur_sec,
                        "reused_asset_id": sh.reused_asset_id,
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
                    "render_stage": "final",
                    "operation_type": "generate",
                    "requested_seconds": 0.0,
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
                        description="Assemble all approved shots/timeline cuts with loudness normalization (-14 LUFS), transitions, and editable overlays on an allowed cloud media node (NEVER VPS).",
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
                        "waiting_reason": None,
                        "requested_seconds": 0.0,
                        "manual_prompt": None,
                        "max_code_fixes": int(CINEMA_TIER_POLICIES[asm_tier]["max_code_fixes"]),
                        "is_assembly": True,
                    }
                )

        created_tasks = self.db.create_tasks_bulk(gid, req.created_by, task_items)

        with self.db.transaction() as conn:
            for bp, task in zip(shot_blueprints, created_tasks):
                sh = bp["sh"]
                if bp.get("is_assembly"):
                    conn.execute(
                        """
                        INSERT INTO cinema_shots(
                            id, project_id, revision_id, task_id, seq_index, title, prompt,
                            start_sec, end_sec, duration_sec, engine, quality_tier, render_stage,
                            operation_type, requested_seconds, phase, waiting_reason,
                            depends_on_shot_ids_json, max_generative_takes, max_code_fixes,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, 'ffmpeg_master', ?, 'final', 'generate', 0.0, ?, NULL, ?, 0, ?, ?, ?)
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
                            start_sec, end_sec, duration_sec, engine, quality_tier, render_stage,
                            operation_type, requested_seconds, reused_asset_id, manual_prompt,
                            phase, waiting_reason, depends_on_shot_ids_json,
                            max_generative_takes, max_code_fixes,
                            reference_asset_ids_json, concept_options_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                            sh.render_stage,
                            sh.operation_type,
                            bp["requested_seconds"],
                            sh.reused_asset_id,
                            bp["manual_prompt"],
                            bp["phase"],
                            bp["waiting_reason"],
                            json.dumps(dep_shot_ids),
                            max_gen if bp["engine"] in ("muse_cinema", "hybrid") else 0,
                            bp["max_code_fixes"],
                            json.dumps(sh.reference_asset_ids),
                            json.dumps(sh.concept_options),
                            now,
                            now,
                        ),
                    )

            # Persist timeline segments (multiple timeline cuts -> ONE shared raw take/file — v5 Pages 3, 12, 14)
            seg_dicts: list[dict[str, Any]] = []
            for seg in req.timeline_segments:
                seg_id = short_id("seg")
                src_shot_id = key_to_shot_id.get(seg.source_shot_key, seg.source_shot_key) if seg.source_shot_key else None
                src_asset_id = seg.source_asset_id
                if src_asset_id:
                    arow = conn.execute("SELECT * FROM media_assets WHERE id=?", (src_asset_id,)).fetchone()
                    if not arow:
                        raise ValueError(f"Timeline segment asset '{src_asset_id}' not found.")
                    self._assert_project_asset_isolation(arow, project_id, proj_owner, is_admin=False)
                conn.execute(
                    """
                    INSERT INTO cinema_timeline_segments(
                        id, project_id, revision_id, seq_index, title, segment_type,
                        timeline_start_sec, timeline_end_sec, source_shot_id, source_take_id,
                        source_asset_id, source_in_sec, source_out_sec, crop_transform_json,
                        editable_layer_key, reused_from_archive, audio_source, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seg_id,
                        project_id,
                        rev_id,
                        seg.seq_index,
                        seg.title,
                        seg.segment_type,
                        seg.timeline_start_sec,
                        seg.timeline_end_sec,
                        src_shot_id,
                        seg.source_take_id,
                        src_asset_id,
                        seg.source_in_sec,
                        seg.source_out_sec if seg.source_out_sec > 0 else (seg.timeline_end_sec - seg.timeline_start_sec),
                        json.dumps(seg.crop_transform) if seg.crop_transform else None,
                        seg.editable_layer_key,
                        1 if seg.reused_from_archive else 0,
                        seg.audio_source,
                        now,
                        now,
                    ),
                )
                seg_dicts.append(seg.model_dump())

            # Persist reusable editable layers (v5 Page 13)
            for lyr in req.editable_layers:
                conn.execute(
                    """
                    INSERT INTO cinema_editable_layers(
                        id, project_id, revision_id, layer_key, layer_type, content_json,
                        code_asset_id, dependency_versions_json, font_versions_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        short_id("lyr"),
                        project_id,
                        rev_id,
                        lyr.layer_key,
                        lyr.layer_type,
                        json.dumps(lyr.content, ensure_ascii=False),
                        lyr.code_asset_id,
                        json.dumps(lyr.dependency_versions),
                        json.dumps(lyr.font_versions),
                        now,
                        now,
                    ),
                )

            plan_summary = compute_plan_tradeoff_summary(
                summary_shots, seg_dicts, req.tradeoff_alternatives
            )
            plan_summary["manual_prompts"] = [
                {
                    "shot_id": bp["shot_id"],
                    "title": bp["sh"].title,
                    "requested_seconds": bp["requested_seconds"],
                    "prompt": bp["manual_prompt"],
                }
                for bp in shot_blueprints
                if bp.get("manual_prompt")
            ]

            any_waiting_budget = any(bp.get("phase") == "waiting_for_budget" for bp in shot_blueprints)
            proj_status = "waiting_for_budget" if (any_waiting_budget and all(bp.get("phase") in ("waiting_for_budget", "waiting_for_renderer") for bp in shot_blueprints if not bp.get("is_assembly"))) else "producing"
            proj_wait = "waiting_for_budget:zero" if any_waiting_budget and gen_budget == "zero" else None

            conn.execute(
                "UPDATE cinema_projects SET status=?, waiting_reason=?, plan_summary_json=?, updated_at=? WHERE id=?",
                (proj_status, proj_wait, json.dumps(plan_summary, ensure_ascii=False), now, project_id),
            )
            conn.execute(
                "UPDATE cinema_revisions SET status=?, updated_at=? WHERE id=?",
                (proj_status, now, rev_id),
            )
            updated_proj = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
            return self._hydrate_project(conn, updated_proj)

    # ---------- Atomic Reservations, Permits, Chat Dispatch, Reconciliation & Shot Actions ----------

    def _reserve_controlled_attempt_conn(
        self,
        conn: sqlite3.Connection,
        srow: sqlite3.Row,
        trow: sqlite3.Row,
        prow: sqlite3.Row,
        agent_row: sqlite3.Row,
        meta: dict[str, Any],
        req: CinemaShotActionRequest,
        now: str,
    ) -> dict[str, Any]:
        """Atomic pre-send reservation across project cap + account rolling-window cap + regen cap (v5 Page 4-6)."""
        shot_id = srow["id"]
        project_id = prow["id"]
        revision_id = srow["revision_id"]
        akey = agent_row.keys()
        control_mode = (
            agent_row["video_control_mode"]
            if "video_control_mode" in akey and agent_row["video_control_mode"]
            else "controlled"
        )
        if control_mode == "chat_only":
            raise PermissionError(
                f"Node '{req.agent_id}' is registered as video_control_mode='chat_only'. "
                "Controlled take reservation is unavailable; use record_chat_dispatch with owner approval or keep strict mode."
            )
        if control_mode == "none":
            raise PermissionError(f"Node '{req.agent_id}' has video_control_mode='none' and cannot generate video.")

        acct = (
            (agent_row["account_tag"] if "account_tag" in akey and agent_row["account_tag"] else None)
            or (prow["account_tag"] if "account_tag" in prow.keys() and prow["account_tag"] else None)
            or "default"
        )
        attempt_id = req.take_attempt_id or short_id("take")
        req_sec = float(
            req.requested_seconds
            if req.requested_seconds is not None
            else (meta.get("requested_seconds") or srow["duration_sec"] or 6.0)
        )
        if req_sec <= 0 or req_sec > CINEMA_MAX_SINGLE_CLIP_SECONDS:
            raise ValueError(
                f"requested_seconds={req_sec} must be between >0 and {CINEMA_MAX_SINGLE_CLIP_SECONDS}s."
            )
        op_type = req.operation_type or str(meta.get("operation_type") or "generate")

        # 1. Idempotency: repeated request with SAME take_attempt_id returns the SAME record (v5 Page 6 Step 2)!
        existing_att = conn.execute(
            "SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)
        ).fetchone()
        if existing_att:
            if existing_att["project_id"] != project_id:
                raise PermissionError(f"take_attempt_id '{attempt_id}' belongs to a different project.")
            # Resume in_flight if reconnecting after uncertain disconnect on THIS exact attempt
            if existing_att["status"] == "uncertain" and not existing_att["reconciled"]:
                conn.execute(
                    "UPDATE cinema_take_attempts SET status='in_flight', node_id=?, updated_at=? WHERE id=?",
                    (req.agent_id, now, attempt_id),
                )
                meta["take_attempt_status"] = "in_flight"
                meta["waiting_reason"] = None
                meta["phase"] = "rendering"
                conn.execute(
                    "UPDATE tasks SET status='in_progress', assigned_to=?, cinema_meta_json=?, updated_at=? WHERE id=?",
                    (req.agent_id, json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    "UPDATE cinema_shots SET phase='rendering', waiting_reason=NULL, updated_at=? WHERE id=?",
                    (now, shot_id),
                )
                existing_att = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
            return {
                "take_attempt_id": attempt_id,
                "attempt": self._row_to_take_attempt(existing_att).model_dump(),
                "idempotent_replay": True,
                "permit_token": None,
            }

        # Check if shot already has an uncertain DIFFERENT attempt -> halt duplicate!
        existing_shot_att = srow["take_attempt_id"] or meta.get("take_attempt_id")
        if existing_shot_att and existing_shot_att != attempt_id and meta.get("take_attempt_status") == "uncertain":
            raise ValueError(
                f"Shot '{shot_id}' has an uncertain attempt '{existing_shot_att}'. Reconcile or resume before reserving another."
            )

        # 2. Enforce atomic project + account + regen + uncertain_halt checks (skip ONLY if replay_only)
        if not req.replay_only:
            bstatus = self.db.compute_cinema_budget_status(conn, project_id, account_tag=acct)
            btier = bstatus["generation_budget"]
            pcap = bstatus["project_cap"]
            acap = bstatus["account_cap"]
            if bstatus["uncertain_halt"]:
                raise ValueError(
                    f"uncertain_consumption_halt: unresolved uncertain attempt on project '{project_id}' or account '{acct}'."
                )
            if btier == "zero":
                raise ValueError(
                    f"waiting_for_budget: project '{project_id}' has generation_budget='zero' (0 attempts allowed)."
                )
            if op_type == "regenerate":
                if btier in ("zero", "economy") or pcap["max_regenerations"] <= 0:
                    raise ValueError(f"regeneration_forbidden_in_budget:{btier}")
                if not bstatus["allow_regeneration"]:
                    raise PermissionError("regeneration_requires_owner_approval")
                if pcap["remaining_regenerations"] <= 0:
                    raise ValueError(
                        f"regeneration_cap_exhausted:{pcap['used_regenerations']}/{pcap['max_regenerations']}"
                    )
            if pcap["remaining_attempts"] <= 0:
                raise ValueError(
                    f"waiting_for_budget: project attempt cap reached ({pcap['used_attempts']}/{pcap['max_attempts']} in {btier})."
                )
            if pcap["remaining_requested_seconds"] < req_sec:
                raise ValueError(
                    f"waiting_for_budget: project requested-seconds cap exceeded ({pcap['used_requested_seconds']}+{req_sec} > {pcap['max_requested_seconds']}s)."
                )
            if acap["remaining_attempts"] is not None and acap["remaining_attempts"] <= 0:
                raise ValueError(
                    f"waiting_for_budget: account '{acct}' rolling-window attempt cap reached ({acap['used_attempts_in_window']}/{acap['max_attempts']})."
                )
            if acap["remaining_requested_seconds"] is not None and acap["remaining_requested_seconds"] < req_sec:
                raise ValueError(
                    f"waiting_for_budget: account '{acct}' rolling-window seconds cap exceeded."
                )

        # 3. Issue cryptographic one-time permit (stored ONLY as hash!) and insert ledger row
        permit_token = f"prm_{secrets.token_urlsafe(24)}"
        permit_hash = _hash_secret(permit_token)
        # For legacy `register_take_attempt`, immediately mark in_flight if no explicit permit flow,
        # while STILL returning permit_token so executors can call consume_permit if desired!
        is_reserve_only = req.action == "reserve_take_attempt"
        initial_status = "reserved" if is_reserve_only else "in_flight"
        permit_consumed_int = 0 if is_reserve_only else 1
        permit_consumed_at = None if is_reserve_only else now

        conn.execute(
            """
            INSERT INTO cinema_take_attempts(
                id, project_id, shot_id, revision_id, account_tag, node_id,
                operation_type, control_path, requested_seconds, delivered_seconds,
                input_video_seconds, permit_token_hash, permit_consumed, permit_consumed_at,
                provider_job_id, chat_message_id, internal_execution_count, status,
                provider_refunded, refund_note, reconciled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'controlled', ?, NULL, ?, ?, ?, ?, ?, NULL, 1, ?, 0, NULL, 0, ?, ?)
            """,
            (
                attempt_id,
                project_id,
                shot_id,
                revision_id,
                acct,
                req.agent_id,
                op_type,
                req_sec,
                req.input_video_seconds,
                permit_hash,
                permit_consumed_int,
                permit_consumed_at,
                req.provider_job_id,
                initial_status,
                now,
                now,
            ),
        )

        cur_takes = int(srow["gen_take_count"] or 0) + (0 if req.replay_only else 1)
        meta["take_attempt_id"] = attempt_id
        meta["take_attempt_status"] = initial_status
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
        # Bind any timeline segments referencing this shot to this take ID
        conn.execute(
            "UPDATE cinema_timeline_segments SET source_take_id=?, updated_at=? WHERE source_shot_id=?",
            (attempt_id, now, shot_id),
        )
        att_row = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
        return {
            "take_attempt_id": attempt_id,
            "attempt": self._row_to_take_attempt(att_row).model_dump(),
            "idempotent_replay": False,
            "permit_token": permit_token,
        }

    def consume_take_permit(self, attempt_id: str, req: CinemaPermitConsumeRequest) -> dict[str, Any]:
        """Atomically verify & consume one-time execution permit right before invoking generator (v5 Page 6 & 14)."""
        now = iso_now()
        provided_hash = _hash_secret(req.permit_token)
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
            if not row:
                raise ValueError(f"Take attempt '{attempt_id}' not found.")
            if row["node_id"] and row["node_id"] != req.agent_id:
                raise PermissionError(
                    f"Permit for attempt '{attempt_id}' is bound to node '{row['node_id']}', not '{req.agent_id}'."
                )
            if row["permit_consumed"]:
                raise PermissionError(
                    f"One-time permit for attempt '{attempt_id}' was already consumed (replay forbidden)."
                )
            if row["status"] != "reserved":
                raise ValueError(f"Attempt '{attempt_id}' is in status '{row['status']}', cannot consume permit.")
            if not row["permit_token_hash"] or not secrets.compare_digest(row["permit_token_hash"], provided_hash):
                raise PermissionError("Invalid one-time permit token.")

            conn.execute(
                """
                UPDATE cinema_take_attempts
                SET permit_consumed=1, permit_consumed_at=?, status='dispatched',
                    provider_job_id=COALESCE(?, provider_job_id), updated_at=?
                WHERE id=? AND permit_consumed=0
                """,
                (now, req.provider_job_id, now, attempt_id),
            )
            if row["shot_id"]:
                srow = conn.execute("SELECT task_id FROM cinema_shots WHERE id=?", (row["shot_id"],)).fetchone()
                if srow:
                    trow = conn.execute("SELECT cinema_meta_json FROM tasks WHERE id=?", (srow["task_id"],)).fetchone()
                    if trow:
                        meta = _jload(trow["cinema_meta_json"], {})
                        meta["take_attempt_status"] = "dispatched"
                        if req.provider_job_id:
                            meta["provider_job_id"] = req.provider_job_id
                        conn.execute(
                            "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                            (json.dumps(meta), now, srow["task_id"]),
                        )
            updated = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
            return {"consumed": True, "attempt": self._row_to_take_attempt(updated).model_dump()}

    def reconcile_take_attempt(self, attempt_id: str, req: CinemaAttemptReconcileRequest) -> dict[str, Any]:
        """Owner reconciliation of an uncertain/chat attempt (v5 Pages 5, 6, 11)."""
        now = iso_now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
            if not row:
                raise ValueError(f"Take attempt '{attempt_id}' not found.")

            if req.release_as_not_sent:
                if row["permit_consumed"] or row["provider_job_id"] or row["control_path"] == "chat_only":
                    raise ValueError(
                        "Cannot release reservation: dispatch already occurred or control path is chat_only (budget stays consumed)."
                    )
                if not req.proof_not_sent:
                    raise ValueError("Releasing a reservation requires explicit proof_not_sent=True.")
                new_status = "released_not_sent"
            else:
                new_status = "delivered" if (req.asset_id or row["asset_id"]) else "failed_after_dispatch"

            # Keep internal_execution_count strictly None for chat_only unless explicitly verified
            new_internal_count = (
                req.internal_execution_count
                if req.internal_execution_count is not None
                else row["internal_execution_count"]
            )
            conn.execute(
                """
                UPDATE cinema_take_attempts
                SET status=?, provider_job_id=COALESCE(?, provider_job_id),
                    asset_id=COALESCE(?, asset_id),
                    delivered_seconds=COALESCE(?, delivered_seconds),
                    internal_execution_count=?,
                    provider_refunded=CASE WHEN ? THEN 1 ELSE provider_refunded END,
                    refund_note=COALESCE(?, refund_note),
                    reconciled=1, reconciled_by=?, reconciled_notes=?, updated_at=?
                WHERE id=?
                """,
                (
                    new_status,
                    req.provider_job_id,
                    req.asset_id,
                    req.delivered_seconds,
                    new_internal_count,
                    1 if req.provider_refunded else 0,
                    req.refund_note,
                    req.reconciled_by,
                    req.notes,
                    now,
                    attempt_id,
                ),
            )
            if row["shot_id"]:
                conn.execute(
                    "UPDATE cinema_shots SET waiting_reason=NULL, updated_at=? WHERE id=? AND waiting_reason IN ('uncertain_take_reconcile', 'uncertain_chat_consumption')",
                    (now, row["shot_id"]),
                )
            # Clear project waiting_for_reconciliation if no other unresolved uncertain attempts remain
            still_unc = conn.execute(
                "SELECT COUNT(*) AS cnt FROM cinema_take_attempts WHERE project_id=? AND status='uncertain' AND reconciled=0",
                (row["project_id"],),
            ).fetchone()
            if not still_unc or int(still_unc["cnt"]) == 0:
                conn.execute(
                    "UPDATE cinema_projects SET status='producing', waiting_reason=NULL, updated_at=? WHERE id=? AND status='waiting_for_reconciliation'",
                    (now, row["project_id"]),
                )
            updated = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (attempt_id,)).fetchone()
            return {"reconciled": True, "attempt": self._row_to_take_attempt(updated).model_dump()}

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

            meta = _jload(trow["cinema_meta_json"], {})
            tier = str(srow["quality_tier"] or meta.get("quality_tier") or "pro").lower()
            policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
            agent_row = conn.execute("SELECT * FROM nodes WHERE id=?", (req.agent_id,)).fetchone()
            if not agent_row:
                raise ValueError(f"Agent '{req.agent_id}' is not registered.")

            extra_result: dict[str, Any] = {}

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
                concepts = _jload(srow["concept_options_json"], [])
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
                render_stage = req.render_stage or str(meta.get("render_stage") or "final")
                meta["code_version"] = new_code_ver
                meta["author_node_id"] = req.agent_id
                meta["render_bundle_asset_id"] = req.render_bundle_asset_id
                meta["render_stage"] = render_stage
                meta["code_spec"] = {
                    **req.code_spec,
                    "dependencies": list(req.dependencies),
                    "font_versions": dict(req.font_versions),
                    "asset_versions": dict(req.asset_versions),
                    "reproducible_settings": dict(req.reproducible_settings),
                }
                meta["phase"] = "waiting_for_renderer"
                meta["waiting_reason"] = "waiting_for_renderer"
                conn.execute(
                    """
                    UPDATE tasks
                    SET kind='video_render', status='pending', assigned_to=NULL, lease_expires_at=NULL,
                        result_summary=?, required_capabilities_json=?, cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        req.code_summary or f"Code bundle v{new_code_ver} ({render_stage}) submitted by {req.agent_id}",
                        json.dumps(["ffmpeg_code"]),
                        json.dumps(meta),
                        now,
                        trow["id"],
                    ),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET author_node_id=?, code_version=?, render_bundle_asset_id=?, render_stage=?,
                        phase='waiting_for_renderer', waiting_reason='waiting_for_renderer', updated_at=?
                    WHERE id=?
                    """,
                    (req.agent_id, new_code_ver, req.render_bundle_asset_id, render_stage, now, shot_id),
                )
                if self.db._count_active_slots(conn, req.agent_id) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, req.agent_id),
                    )

            elif req.action in ("reserve_take_attempt", "register_take_attempt"):
                res_info = self._reserve_controlled_attempt_conn(
                    conn, srow, trow, prow, agent_row, meta, req, now
                )
                extra_result.update(res_info)

            elif req.action == "consume_permit":
                att_id = req.take_attempt_id or srow["take_attempt_id"] or meta.get("take_attempt_id")
                if not att_id or not req.permit_token:
                    raise ValueError("consume_permit requires take_attempt_id and permit_token.")
                # Perform inline inside current transaction
                arow_att = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                if not arow_att:
                    raise ValueError(f"Take attempt '{att_id}' not found.")
                if arow_att["permit_consumed"]:
                    raise PermissionError(f"One-time permit for '{att_id}' was already consumed.")
                if not arow_att["permit_token_hash"] or not secrets.compare_digest(
                    arow_att["permit_token_hash"], _hash_secret(req.permit_token)
                ):
                    raise PermissionError("Invalid one-time permit token.")
                conn.execute(
                    """
                    UPDATE cinema_take_attempts
                    SET permit_consumed=1, permit_consumed_at=?, status='dispatched',
                        provider_job_id=COALESCE(?, provider_job_id), updated_at=?
                    WHERE id=? AND permit_consumed=0
                    """,
                    (now, req.provider_job_id, now, att_id),
                )
                meta["take_attempt_status"] = "dispatched"
                if req.provider_job_id:
                    meta["provider_job_id"] = req.provider_job_id
                conn.execute(
                    "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                att_after = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                extra_result["consumed"] = True
                extra_result["attempt"] = self._row_to_take_attempt(att_after).model_dump()

            elif req.action == "record_receipt":
                att_id = req.take_attempt_id or srow["take_attempt_id"] or meta.get("take_attempt_id")
                if not att_id or not req.provider_job_id:
                    raise ValueError("record_receipt requires take_attempt_id and provider_job_id.")
                conn.execute(
                    "UPDATE cinema_take_attempts SET provider_job_id=?, updated_at=? WHERE id=?",
                    (req.provider_job_id, now, att_id),
                )
                meta["provider_job_id"] = req.provider_job_id
                conn.execute(
                    "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                att_after = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                if att_after:
                    extra_result["attempt"] = self._row_to_take_attempt(att_after).model_dump()

            elif req.action == "release_unsent_reservation":
                att_id = req.take_attempt_id or srow["take_attempt_id"] or meta.get("take_attempt_id")
                if not att_id:
                    raise ValueError("release_unsent_reservation requires take_attempt_id.")
                arow_att = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                if not arow_att:
                    raise ValueError(f"Take attempt '{att_id}' not found.")
                if arow_att["permit_consumed"] or arow_att["provider_job_id"] or arow_att["control_path"] == "chat_only":
                    raise ValueError(
                        "Reservation cannot be released after permit consumption or dispatch; budget remains consumed."
                    )
                if not req.proof_not_sent:
                    raise ValueError("Releasing reservation requires proof_not_sent=True.")
                conn.execute(
                    "UPDATE cinema_take_attempts SET status='released_not_sent', reconciled=1, updated_at=? WHERE id=?",
                    (now, att_id),
                )
                meta["take_attempt_id"] = None
                meta["take_attempt_status"] = None
                conn.execute(
                    "UPDATE tasks SET status='pending', assigned_to=NULL, cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    "UPDATE cinema_shots SET take_attempt_id=NULL, gen_take_count=MAX(0, gen_take_count - 1), updated_at=? WHERE id=?",
                    (now, shot_id),
                )
                extra_result["released"] = True

            elif req.action == "record_chat_dispatch":
                # v5 Page 5 & 15 Test #7: strict mode blocks chat dispatch; owner-approved mode sends 1 message,
                # keeps internal_execution_count = None (UNKNOWN!), and halts account+project until reconciled!
                pkeys = prow.keys()
                gen_budget = prow["generation_budget"] if "generation_budget" in pkeys and prow["generation_budget"] else "economy"
                allow_chat = bool(prow["allow_uncontrolled_chat"]) if "allow_uncontrolled_chat" in pkeys else False
                akey = agent_row.keys()
                acct = (
                    (agent_row["account_tag"] if "account_tag" in akey and agent_row["account_tag"] else None)
                    or (prow["account_tag"] if "account_tag" in pkeys and prow["account_tag"] else None)
                    or "default"
                )
                req_sec = float(
                    req.requested_seconds
                    if req.requested_seconds is not None
                    else (meta.get("requested_seconds") or srow["duration_sec"] or 6.0)
                )
                manual_prompt = req.chat_prompt_text or (
                    srow["manual_prompt"] if "manual_prompt" in srow.keys() and srow["manual_prompt"] else None
                ) or build_strict_chat_clip_prompt(srow["prompt"], req_sec)

                if gen_budget == "zero":
                    raise PermissionError(
                        "chat_dispatch_blocked: generation_budget='zero' closes even optional owner-approved chat dispatch."
                    )
                if not allow_chat:
                    # Strict mode default (v5 Page 5 Step 1)
                    meta["waiting_reason"] = "chat_only_strict_mode"
                    meta["phase"] = "waiting_for_owner_approval"
                    conn.execute(
                        "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                        (json.dumps(meta), now, trow["id"]),
                    )
                    conn.execute(
                        "UPDATE cinema_shots SET phase='waiting_for_owner_approval', waiting_reason='chat_only_strict_mode', manual_prompt=?, updated_at=? WHERE id=?",
                        (manual_prompt, now, shot_id),
                    )
                    raise PermissionError(
                        "chat_only_strict_mode: uncontrolled chat dispatch is blocked by default. "
                        "Use code preview + manual prompt or owner-enable allow_uncontrolled_chat."
                    )

                bstatus = self.db.compute_cinema_budget_status(conn, prow["id"], account_tag=acct)
                if bstatus["uncertain_halt"]:
                    raise ValueError(
                        f"uncertain_consumption_halt: resolve previous uncertain chat/attempt on account '{acct}' or project '{prow['id']}' first."
                    )
                if bstatus["effective_remaining_attempts"] <= 0 or bstatus["effective_remaining_seconds"] < req_sec:
                    raise ValueError("waiting_for_budget: insufficient project or account budget for chat dispatch.")

                msg_id = short_id("cmsg")
                att_id = req.take_attempt_id or short_id("take")
                conn.execute(
                    """
                    INSERT INTO cinema_chat_messages(
                        id, project_id, shot_id, take_attempt_id, account_tag, node_id,
                        prompt_text, returned_asset_id, internal_execution_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                    """,
                    (msg_id, prow["id"], shot_id, att_id, acct, req.agent_id, manual_prompt, now),
                )
                conn.execute(
                    """
                    INSERT INTO cinema_take_attempts(
                        id, project_id, shot_id, revision_id, account_tag, node_id,
                        operation_type, control_path, requested_seconds, delivered_seconds,
                        input_video_seconds, permit_token_hash, permit_consumed, permit_consumed_at,
                        provider_job_id, chat_message_id, internal_execution_count, status,
                        provider_refunded, refund_note, reconciled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'chat_only', ?, NULL, ?, NULL, 1, ?, NULL, ?, NULL, 'uncertain', 0, NULL, 0, ?, ?)
                    """,
                    (
                        att_id,
                        prow["id"],
                        shot_id,
                        srow["revision_id"],
                        acct,
                        req.agent_id,
                        req.operation_type or "generate",
                        req_sec,
                        req.input_video_seconds,
                        now,
                        msg_id,
                        now,
                        now,
                    ),
                )
                meta["take_attempt_id"] = att_id
                meta["take_attempt_status"] = "uncertain"
                meta["phase"] = "waiting_for_reconciliation"
                meta["waiting_reason"] = "uncertain_chat_consumption"
                conn.execute(
                    "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET take_attempt_id=?, gen_take_count=gen_take_count + 1, renderer_node_id=?,
                        phase='waiting_for_reconciliation', waiting_reason='uncertain_chat_consumption',
                        manual_prompt=?, updated_at=?
                    WHERE id=?
                    """,
                    (att_id, req.agent_id, manual_prompt, now, shot_id),
                )
                conn.execute(
                    "UPDATE cinema_projects SET status='waiting_for_reconciliation', waiting_reason='uncertain_chat_consumption', updated_at=? WHERE id=?",
                    (now, prow["id"]),
                )
                att_row = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                extra_result["chat_message_id"] = msg_id
                extra_result["prompt_text"] = manual_prompt
                extra_result["attempt"] = self._row_to_take_attempt(att_row).model_dump()
                extra_result["uncertain_halt"] = True

            elif req.action == "reconcile_attempt":
                att_id = req.take_attempt_id or srow["take_attempt_id"] or meta.get("take_attempt_id")
                if not att_id:
                    raise ValueError("reconcile_attempt requires take_attempt_id.")
                arow_att = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                if not arow_att:
                    raise ValueError(f"Take attempt '{att_id}' not found.")
                new_status = "delivered" if (req.asset_id or arow_att["asset_id"]) else "failed_after_dispatch"
                conn.execute(
                    """
                    UPDATE cinema_take_attempts
                    SET status=?, provider_job_id=COALESCE(?, provider_job_id),
                        asset_id=COALESCE(?, asset_id), delivered_seconds=COALESCE(?, delivered_seconds),
                        provider_refunded=CASE WHEN ? THEN 1 ELSE provider_refunded END,
                        refund_note=COALESCE(?, refund_note),
                        reconciled=1, reconciled_by=?, reconciled_notes=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        new_status,
                        req.provider_job_id,
                        req.asset_id,
                        req.delivered_seconds,
                        1 if req.provider_refunded else 0,
                        req.refund_note,
                        req.agent_id,
                        req.reconcile_notes,
                        now,
                        att_id,
                    ),
                )
                meta["take_attempt_status"] = new_status
                meta["waiting_reason"] = None
                conn.execute(
                    "UPDATE tasks SET cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, trow["id"]),
                )
                conn.execute(
                    "UPDATE cinema_shots SET waiting_reason=NULL, updated_at=? WHERE id=?",
                    (now, shot_id),
                )
                still_unc = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM cinema_take_attempts WHERE project_id=? AND status='uncertain' AND reconciled=0",
                    (prow["id"],),
                ).fetchone()
                if not still_unc or int(still_unc["cnt"]) == 0:
                    conn.execute(
                        "UPDATE cinema_projects SET status='producing', waiting_reason=NULL, updated_at=? WHERE id=? AND status='waiting_for_reconciliation'",
                        (now, prow["id"]),
                    )
                att_after = conn.execute("SELECT * FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                extra_result["reconciled"] = True
                extra_result["attempt"] = self._row_to_take_attempt(att_after).model_dump()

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

                render_stage = req.render_stage or str(meta.get("render_stage") or "final")
                meta["asset_id"] = req.asset_id
                meta["asset_version"] = new_asset_ver
                meta["render_stage"] = render_stage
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

                # Update matching take attempt ledger row if present (keep internal_execution_count untouched for chat_only!)
                att_id = req.take_attempt_id or srow["take_attempt_id"] or meta.get("take_attempt_id")
                delivered_sec = req.delivered_seconds
                if delivered_sec is None and req.metadata and req.metadata.get("duration_sec") is not None:
                    try:
                        delivered_sec = float(req.metadata["duration_sec"])
                    except (ValueError, TypeError):
                        delivered_sec = None
                if att_id:
                    att_row = conn.execute("SELECT control_path, status FROM cinema_take_attempts WHERE id=?", (att_id,)).fetchone()
                    if att_row:
                        next_att_status = "uncertain" if att_row["control_path"] == "chat_only" else "delivered"
                        conn.execute(
                            """
                            UPDATE cinema_take_attempts
                            SET status=?, asset_id=?, asset_sha256=?,
                                delivered_seconds=COALESCE(?, delivered_seconds),
                                provider_job_id=COALESCE(?, provider_job_id),
                                updated_at=?
                            WHERE id=?
                            """,
                            (
                                next_att_status,
                                req.asset_id,
                                arow["sha256"],
                                delivered_sec,
                                req.provider_job_id,
                                now,
                                att_id,
                            ),
                        )
                        if att_row["control_path"] == "chat_only":
                            conn.execute(
                                "UPDATE cinema_chat_messages SET returned_asset_id=? WHERE take_attempt_id=?",
                                (req.asset_id, att_id),
                            )

                # Link ALL timeline segments referencing this shot to the delivered raw asset (v5 Page 12 & 14)!
                conn.execute(
                    "UPDATE cinema_timeline_segments SET source_asset_id=?, source_take_id=COALESCE(?, source_take_id), updated_at=? WHERE source_shot_id=?",
                    (req.asset_id, att_id, now, shot_id),
                )

                if req.metadata:
                    existing_ameta = _jload(arow["metadata_json"], {})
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
                        req.code_summary or f"Delivered {req.asset_id} (v{new_asset_ver}, {render_stage}) by {req.agent_id}",
                        json.dumps(meta),
                        now,
                        trow["id"],
                    ),
                )
                conn.execute(
                    """
                    UPDATE cinema_shots
                    SET asset_id=?, asset_version=?, render_stage=?, preview_asset_id=?, contact_sheet_asset_id=?,
                        renderer_node_id=?, author_node_id=COALESCE(author_node_id, ?),
                        gen_take_count=?, phase='reviewing', waiting_reason=NULL, updated_at=?
                    WHERE id=?
                    """,
                    (
                        req.asset_id,
                        new_asset_ver,
                        render_stage,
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
                        f"(v{new_asset_ver}, stage={render_stage}, tier={tier}, engine={srow['engine']}). Ready for review."
                    ),
                )

            updated_shot = conn.execute("SELECT * FROM cinema_shots WHERE id=?", (shot_id,)).fetchone()
            updated_task = conn.execute("SELECT * FROM tasks WHERE id=?", (trow["id"],)).fetchone()
            return {
                "accepted": True,
                "shot": self._row_to_shot(conn, updated_shot).model_dump(),
                "task": self.db._row_to_task(updated_task, conn).model_dump(),
                **extra_result,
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
        """Return full v5 video_status (Page 6 & 8): control path, 4 independent metering numbers, remaining budget & progress."""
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
            metering = proj.metering or {}
            bstatus = proj.budget_status or {}
            return {
                "project": proj.model_dump(),
                "control_path": metering.get("control_path", proj.control_path),
                "sent_messages": metering.get("sent_messages"),
                "actual_attempts": metering.get("actual_attempts"),
                "video_seconds": metering.get("video_seconds"),
                "reported_usage": metering.get("reported_usage"),
                "remaining_budget": {
                    "generation_budget": bstatus.get("generation_budget", proj.generation_budget),
                    "effective_remaining_attempts": bstatus.get("effective_remaining_attempts"),
                    "effective_remaining_seconds": bstatus.get("effective_remaining_seconds"),
                    "project_cap": bstatus.get("project_cap"),
                    "account_cap": bstatus.get("account_cap"),
                    "uncertain_halt": bstatus.get("uncertain_halt", False),
                },
                "latest_usage_indicator": (metering.get("reported_usage") or {}).get("latest_observation"),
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
            # v5 Page 6 Step 4: Dispatched attempts stay CONSUMED even after cancellation;
            # only unconsumed reserved attempts (proven not sent) are released.
            conn.execute(
                """
                UPDATE cinema_take_attempts
                SET status='cancelled_consumed', updated_at=?
                WHERE project_id=? AND permit_consumed=1 AND status IN ('dispatched', 'in_flight')
                """,
                (now, project_id),
            )
            conn.execute(
                """
                UPDATE cinema_take_attempts
                SET status='released_not_sent', reconciled=1, updated_at=?
                WHERE project_id=? AND permit_consumed=0 AND status='reserved' AND provider_job_id IS NULL
                """,
                (now, project_id),
            )
            cur = conn.execute(
                "UPDATE tasks SET status='failed', feedback='Cancelled by video_cancel', attempt_count=max_retries, updated_at=? WHERE goal_id=? AND status IN ('pending', 'assigned')",
                (now, row["goal_id"]),
            )
            self.db._insert_message(
                conn,
                sender_id=caller_owner_id,
                recipient_id=None,
                kind="system",
                content=f"Cinema project {project_id} cancelled; stopped {cur.rowcount} queued/assigned task(s). Already-dispatched budget remains consumed.",
            )
            return {
                "project_id": project_id,
                "status": "cancelled",
                "stopped_tasks": cur.rowcount,
            }
