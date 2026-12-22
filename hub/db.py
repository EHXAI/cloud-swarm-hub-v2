"""SQLite WAL persistence layer with atomic transactions, file locks, leases, delivery acks, and @mention cursors."""

from __future__ import annotations

import fnmatch
import json
import re
import sqlite3
import threading
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from hub.models import (
    BoardMessageRecord,
    BundleDetailRecord,
    BundleFile,
    BundleRecord,
    CINEMA_GENERATION_BUDGET_POLICIES,
    CINEMA_MAX_GENERATIVE_TAKES,
    CINEMA_MAX_SINGLE_CLIP_SECONDS,
    CINEMA_TASK_KINDS,
    CINEMA_TIER_POLICIES,
    CollaborationMode,
    ContextEntryRecord,
    GoalDomain,
    GoalRecord,
    NodeRecord,
    NodeRegisterRequest,
    NodeStatus,
    RoleType,
    RoutingPolicy,
    SwarmMetrics,
    SwarmSizingRecord,
    TaskCreateItem,
    TaskRecord,
    TaskVerificationRecord,
    TaskVerifyRequest,
    TierType,
    TransportMode,
    compute_default_verifier_score,
    compute_default_verify_targets,
)
from hub.quorum import (
    check_cinema_verifier_eligibility,
    compute_swarm_sizing,
    evaluate_cinema_rubric,
    evaluate_verification_round,
    is_cinema_task,
)

MENTION_RE = re.compile(r"@([a-zA-Z0-9][a-zA-Z0-9._-]*)")

PROVIDER_ID_PREFIX: dict[str, str] = {
    "antigravity": "ag",
    "muse": "muse",
    "claude": "claude",
    "gemini": "gemini",
    "gpt": "gpt",
    "custom": "agent",
}

TIER_RANK: dict[str, int] = {"high": 3, "medium": 2, "fast": 1}
PROVIDER_COORD_RANK: dict[str, int] = {
    "antigravity": 5,
    "gemini": 4,
    "claude": 4,
    "gpt": 3,
    "custom": 2,
    "muse": 1,
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def short_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def extract_mentions(text: str) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for match in MENTION_RE.findall(text):
        lower = match.lower()
        if lower not in seen:
            seen.add(lower)
            ordered.append(match)
    return ordered


def normalize_rel_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def path_matches_pattern(path: str, pattern: str) -> bool:
    p = normalize_rel_path(path)
    pat = normalize_rel_path(pattern)
    if not pat:
        return False
    if pat in {"*", "**", "."}:
        return True
    if any(ch in pat for ch in "*?[]"):
        if fnmatch.fnmatch(p, pat):
            return True
        if pat.endswith("/*") and p.startswith(pat[:-1]):
            return True
        if pat.endswith("/**") and p.startswith(pat[:-2]):
            return True
        return False
    return p == pat or p.startswith(pat + "/")


def paths_overlap(paths_a: list[str], paths_b: list[str]) -> bool:
    """Return True if two owned_paths sets conflict."""
    if not paths_a or not paths_b:
        return False
    for raw_a in paths_a:
        a = normalize_rel_path(raw_a)
        for raw_b in paths_b:
            b = normalize_rel_path(raw_b)
            if not a or not b:
                continue
            if path_matches_pattern(a, b) or path_matches_pattern(b, a):
                return True
            base_a = a.split("*")[0].rstrip("/")
            base_b = b.split("*")[0].rstrip("/")
            if base_a and base_b and (
                base_a == base_b
                or base_a.startswith(base_b + "/")
                or base_b.startswith(base_a + "/")
            ):
                return True
    return False


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    tier TEXT NOT NULL,
    role TEXT NOT NULL,
    transport TEXT NOT NULL,
    status TEXT NOT NULL,
    max_slots INTEGER NOT NULL,
    capabilities_json TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    model_name TEXT,
    verifier_score INTEGER NOT NULL DEFAULT 5,
    tasks_completed INTEGER NOT NULL DEFAULT 0,
    tasks_failed INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    unacked_delivery_id TEXT,
    last_seen TEXT NOT NULL,
    created_at TEXT NOT NULL,
    role_changed_unread INTEGER NOT NULL DEFAULT 0,
    last_read_msg_seq INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    repo_url TEXT,
    status TEXT NOT NULL,
    current_wave INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    kind TEXT NOT NULL,
    wave INTEGER NOT NULL,
    priority INTEGER NOT NULL DEFAULT 50,
    status TEXT NOT NULL,
    owned_paths_json TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    preferred_provider TEXT,
    required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria TEXT,
    test_command TEXT,
    context_files_json TEXT NOT NULL DEFAULT '[]',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    assigned_to TEXT,
    reviewer_id TEXT,
    review_lease_expires_at TEXT,
    required_verify_score INTEGER NOT NULL DEFAULT 2,
    current_verify_score INTEGER NOT NULL DEFAULT 0,
    min_verify_passes INTEGER NOT NULL DEFAULT 1,
    completed_verify_passes INTEGER NOT NULL DEFAULT 0,
    review_round INTEGER NOT NULL DEFAULT 1,
    coder_reject_cycles INTEGER NOT NULL DEFAULT 0,
    coordinator_interventions INTEGER NOT NULL DEFAULT 0,
    resolution_mode TEXT NOT NULL DEFAULT 'normal',
    vote_summary_json TEXT,
    branch_name TEXT,
    result_summary TEXT,
    feedback TEXT,
    lease_expires_at TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(id)
);

CREATE TABLE IF NOT EXISTS task_verifications (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    review_round INTEGER NOT NULL,
    verifier_id TEXT NOT NULL,
    verifier_score INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'none',
    checklist_json TEXT NOT NULL DEFAULT '{}',
    notes TEXT,
    tests_passed INTEGER,
    syntax_ok INTEGER,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(task_id, review_round, verifier_id),
    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bundles (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    task_ids_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    branch_name TEXT,
    pushed INTEGER NOT NULL DEFAULT 0,
    syntax_ok INTEGER NOT NULL DEFAULT 1,
    syntax_errors_json TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    files_json TEXT NOT NULL,
    test_command TEXT,
    test_output TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE NOT NULL,
    sender_id TEXT NOT NULL,
    recipient_id TEXT,
    mentions_json TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS context_entries (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    prev_last_read_msg_seq INTEGER NOT NULL,
    role_changed_was_unread INTEGER NOT NULL DEFAULT 0,
    task_ids_json TEXT NOT NULL,
    review_task_ids_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    acked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS media_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'admin',
    shot_id TEXT,
    revision_id TEXT,
    take_attempt_id TEXT,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    sha256 TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    expected_size_bytes INTEGER,
    received_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'uploading',
    version INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_tickets (
    token TEXT PRIMARY KEY,
    ticket_type TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'admin',
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_projects (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'admin',
    idempotency_key TEXT,
    request_hash TEXT,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'generate',
    duration_sec REAL NOT NULL DEFAULT 15.0,
    aspect_ratio TEXT NOT NULL DEFAULT '9:16',
    fps INTEGER NOT NULL DEFAULT 24,
    quality_tier TEXT NOT NULL DEFAULT 'pro',
    engine_override TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    waiting_reason TEXT,
    current_revision_id TEXT,
    base_asset_id TEXT,
    final_asset_id TEXT,
    max_generative_takes INTEGER NOT NULL DEFAULT 3,
    reference_asset_ids_json TEXT NOT NULL DEFAULT '[]',
    edit_spec_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_revisions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    parent_revision_id TEXT,
    version_number INTEGER NOT NULL DEFAULT 1,
    mode TEXT NOT NULL DEFAULT 'generate',
    instruction TEXT NOT NULL,
    edit_spec_json TEXT,
    status TEXT NOT NULL DEFAULT 'planning',
    final_asset_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_shots (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    seq_index INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    start_sec REAL NOT NULL DEFAULT 0.0,
    end_sec REAL NOT NULL DEFAULT 6.0,
    duration_sec REAL NOT NULL DEFAULT 6.0,
    engine TEXT NOT NULL DEFAULT 'muse_cinema',
    quality_tier TEXT NOT NULL DEFAULT 'pro',
    phase TEXT NOT NULL DEFAULT 'planning',
    depends_on_shot_ids_json TEXT NOT NULL DEFAULT '[]',
    author_node_id TEXT,
    renderer_node_id TEXT,
    reviewer_node_id TEXT,
    code_version INTEGER NOT NULL DEFAULT 0,
    take_attempt_id TEXT,
    gen_take_count INTEGER NOT NULL DEFAULT 0,
    max_generative_takes INTEGER NOT NULL DEFAULT 3,
    code_fix_count INTEGER NOT NULL DEFAULT 0,
    max_code_fixes INTEGER NOT NULL DEFAULT 3,
    asset_id TEXT,
    asset_version INTEGER NOT NULL DEFAULT 0,
    preview_asset_id TEXT,
    contact_sheet_asset_id TEXT,
    render_bundle_asset_id TEXT,
    reference_asset_ids_json TEXT NOT NULL DEFAULT '[]',
    concept_options_json TEXT NOT NULL DEFAULT '[]',
    selected_concept_id TEXT,
    edit_window_json TEXT,
    waiting_reason TEXT,
    last_score REAL,
    last_rubric_json TEXT,
    last_fix_recipe_json TEXT,
    rejected_history_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_tokens (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    label TEXT NOT NULL,
    max_generation_budget TEXT NOT NULL DEFAULT 'economy',
    token_hash TEXT UNIQUE NOT NULL,
    token_preview TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_account_budgets (
    account_tag TEXT PRIMARY KEY,
    max_attempts INTEGER,
    window_seconds INTEGER NOT NULL DEFAULT 86400,
    max_requested_seconds REAL,
    chat_policy TEXT NOT NULL DEFAULT 'strict',
    updated_by TEXT NOT NULL DEFAULT 'owner',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_take_attempts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    shot_id TEXT,
    revision_id TEXT,
    account_tag TEXT NOT NULL DEFAULT 'default',
    node_id TEXT,
    operation_type TEXT NOT NULL DEFAULT 'generate',
    control_path TEXT NOT NULL DEFAULT 'controlled',
    requested_seconds REAL NOT NULL DEFAULT 0.0,
    delivered_seconds REAL,
    input_video_seconds REAL NOT NULL DEFAULT 0.0,
    permit_token_hash TEXT,
    permit_consumed INTEGER NOT NULL DEFAULT 0,
    permit_consumed_at TEXT,
    provider_job_id TEXT,
    chat_message_id TEXT,
    internal_execution_count INTEGER,
    status TEXT NOT NULL DEFAULT 'reserved',
    provider_refunded INTEGER NOT NULL DEFAULT 0,
    refund_note TEXT,
    reconciled INTEGER NOT NULL DEFAULT 0,
    reconciled_by TEXT,
    reconciled_notes TEXT,
    asset_id TEXT,
    asset_sha256 TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_timeline_segments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    seq_index INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    segment_type TEXT NOT NULL DEFAULT 'generative_cut',
    timeline_start_sec REAL NOT NULL DEFAULT 0.0,
    timeline_end_sec REAL NOT NULL DEFAULT 6.0,
    source_shot_id TEXT,
    source_take_id TEXT,
    source_asset_id TEXT,
    source_in_sec REAL NOT NULL DEFAULT 0.0,
    source_out_sec REAL NOT NULL DEFAULT 0.0,
    crop_transform_json TEXT,
    editable_layer_key TEXT,
    reused_from_archive INTEGER NOT NULL DEFAULT 0,
    audio_source TEXT NOT NULL DEFAULT 'original',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_editable_layers (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    layer_key TEXT NOT NULL,
    layer_type TEXT NOT NULL DEFAULT 'text',
    content_json TEXT NOT NULL DEFAULT '{}',
    code_asset_id TEXT,
    dependency_versions_json TEXT NOT NULL DEFAULT '{}',
    font_versions_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_chat_messages (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    shot_id TEXT,
    take_attempt_id TEXT,
    account_tag TEXT NOT NULL DEFAULT 'default',
    node_id TEXT,
    prompt_text TEXT NOT NULL,
    returned_asset_id TEXT,
    internal_execution_count INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cinema_usage_observations (
    id TEXT PRIMARY KEY,
    account_tag TEXT NOT NULL DEFAULT 'default',
    project_id TEXT,
    take_attempt_id TEXT,
    phase TEXT NOT NULL DEFAULT 'standalone',
    window_type TEXT NOT NULL DEFAULT 'unknown',
    indicator_value REAL,
    indicator_unit TEXT,
    concurrent_usage_detected INTEGER NOT NULL DEFAULT 0,
    counter_updated INTEGER,
    attributed_delta REAL,
    raw_output TEXT,
    observed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_goal_status ON tasks(goal_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_assigned ON tasks(assigned_to, status);
CREATE INDEX IF NOT EXISTS idx_messages_seq ON messages(seq);
CREATE INDEX IF NOT EXISTS idx_task_verifications_task_round ON task_verifications(task_id, review_round);
CREATE INDEX IF NOT EXISTS idx_task_verifications_verifier ON task_verifications(verifier_id, verdict);
CREATE INDEX IF NOT EXISTS idx_media_assets_project ON media_assets(project_id, status);
CREATE INDEX IF NOT EXISTS idx_media_assets_take ON media_assets(take_attempt_id);
CREATE INDEX IF NOT EXISTS idx_cinema_projects_owner ON cinema_projects(owner_id, status);
CREATE INDEX IF NOT EXISTS idx_cinema_projects_idem ON cinema_projects(owner_id, idempotency_key);
CREATE INDEX IF NOT EXISTS idx_cinema_shots_project ON cinema_shots(project_id, seq_index);
CREATE INDEX IF NOT EXISTS idx_cinema_shots_task ON cinema_shots(task_id);
CREATE INDEX IF NOT EXISTS idx_cinema_attempts_project ON cinema_take_attempts(project_id, status);
CREATE INDEX IF NOT EXISTS idx_cinema_attempts_account ON cinema_take_attempts(account_tag, created_at);
CREATE INDEX IF NOT EXISTS idx_cinema_timeline_project ON cinema_timeline_segments(project_id, seq_index);
CREATE INDEX IF NOT EXISTS idx_cinema_layers_project ON cinema_editable_layers(project_id, layer_key);
CREATE INDEX IF NOT EXISTS idx_cinema_chat_project ON cinema_chat_messages(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_cinema_usage_account ON cinema_usage_observations(account_tag, observed_at);
"""

NODE_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("tasks_completed", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks_failed", "INTEGER NOT NULL DEFAULT 0"),
    ("last_error", "TEXT"),
    ("unacked_delivery_id", "TEXT"),
    ("model_name", "TEXT"),
    ("verifier_score", "INTEGER NOT NULL DEFAULT 5"),
    ("account_tag", "TEXT NOT NULL DEFAULT 'default'"),
    ("video_slots", "INTEGER NOT NULL DEFAULT 1"),
    ("render_slots", "INTEGER NOT NULL DEFAULT 1"),
    ("video_quota_until", "TEXT"),
    ("execution_env", "TEXT NOT NULL DEFAULT 'cloud'"),
    ("video_control_mode", "TEXT NOT NULL DEFAULT 'controlled'"),
    ("chat_policy", "TEXT NOT NULL DEFAULT 'strict'"),
    ("probe_report_json", "TEXT"),
]

GOAL_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("domain", "TEXT NOT NULL DEFAULT 'code'"),
    ("owner_id", "TEXT NOT NULL DEFAULT 'admin'"),
    ("cinema_project_id", "TEXT"),
]

TASK_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("priority", "INTEGER NOT NULL DEFAULT 50"),
    ("required_capabilities_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("test_command", "TEXT"),
    ("context_files_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
    ("max_retries", "INTEGER NOT NULL DEFAULT 3"),
    ("reviewer_id", "TEXT"),
    ("review_lease_expires_at", "TEXT"),
    ("required_verify_score", "INTEGER NOT NULL DEFAULT 2"),
    ("current_verify_score", "INTEGER NOT NULL DEFAULT 0"),
    ("min_verify_passes", "INTEGER NOT NULL DEFAULT 1"),
    ("completed_verify_passes", "INTEGER NOT NULL DEFAULT 0"),
    ("review_round", "INTEGER NOT NULL DEFAULT 1"),
    ("coder_reject_cycles", "INTEGER NOT NULL DEFAULT 0"),
    ("coordinator_interventions", "INTEGER NOT NULL DEFAULT 0"),
    ("resolution_mode", "TEXT NOT NULL DEFAULT 'normal'"),
    ("vote_summary_json", "TEXT"),
    ("cinema_meta_json", "TEXT"),
]

VERIFICATION_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("asset_version", "INTEGER"),
    ("take_attempt_id", "TEXT"),
    ("quality_score", "REAL"),
    ("rubric_scores_json", "TEXT"),
    ("technical_ok", "INTEGER"),
    ("critical_defect", "INTEGER NOT NULL DEFAULT 0"),
    ("fix_recipe_json", "TEXT"),
]

CINEMA_PROJECT_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("generation_budget", "TEXT NOT NULL DEFAULT 'economy'"),
    ("account_tag", "TEXT NOT NULL DEFAULT 'default'"),
    ("allow_regeneration", "INTEGER NOT NULL DEFAULT 0"),
    ("allow_uncontrolled_chat", "INTEGER NOT NULL DEFAULT 0"),
    ("plan_summary_json", "TEXT"),
]

CINEMA_SHOT_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("render_stage", "TEXT NOT NULL DEFAULT 'final'"),
    ("operation_type", "TEXT NOT NULL DEFAULT 'generate'"),
    ("requested_seconds", "REAL NOT NULL DEFAULT 0.0"),
    ("reused_asset_id", "TEXT"),
    ("manual_prompt", "TEXT"),
]

CINEMA_TOKEN_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("max_generation_budget", "TEXT NOT NULL DEFAULT 'economy'"),
]


class SwarmDB:
    """Thread-safe SQLite WAL database for Cloud Swarm Hub."""

    def __init__(
        self,
        db_path: Path,
        default_policy: RoutingPolicy = "save_ag",
        lease_seconds: int = 1200,
        offline_after_seconds: int = 180,
        bundle_offline_after_seconds: int = 1800,
        ack_timeout_seconds: int = 120,
        verifier_ratio: int = 4,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lease_seconds = lease_seconds
        self.offline_after_seconds = offline_after_seconds
        self.bundle_offline_after_seconds = bundle_offline_after_seconds
        self.ack_timeout_seconds = ack_timeout_seconds
        self.verifier_ratio = max(1, verifier_ratio)
        self._lock = threading.RLock()
        self._init_db(default_policy)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _ensure_columns(
        self,
        conn: sqlite3.Connection,
        table: str,
        columns: list[tuple[str, str]],
    ) -> None:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col_name, col_def in columns:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    def _init_db(self, default_policy: RoutingPolicy) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
                self._ensure_columns(conn, "nodes", NODE_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "goals", GOAL_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "tasks", TASK_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "task_verifications", VERIFICATION_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "cinema_projects", CINEMA_PROJECT_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "cinema_shots", CINEMA_SHOT_MIGRATION_COLUMNS)
                self._ensure_columns(conn, "cinema_tokens", CINEMA_TOKEN_MIGRATION_COLUMNS)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_reviewer ON tasks(reviewer_id, status)")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_deliveries_agent_acked ON deliveries(agent_id, acked, expires_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_goals_domain_status ON goals(domain, status)"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES ('routing_policy', ?)",
                    (default_policy,),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES ('collaboration_mode', 'swarm')"
                )
            finally:
                conn.close()

    @contextmanager
    def transaction(self, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
            finally:
                conn.close()

    # ---------- Settings ----------

    def get_routing_policy(self, conn: sqlite3.Connection | None = None) -> RoutingPolicy:
        if conn is not None:
            row = conn.execute("SELECT value FROM settings WHERE key='routing_policy'").fetchone()
            val = row["value"] if row else "save_ag"
            return val  # type: ignore[return-value]
        with self.read() as rconn:
            return self.get_routing_policy(rconn)

    def set_routing_policy(self, policy: RoutingPolicy) -> RoutingPolicy:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES ('routing_policy', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (policy,),
            )
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"Routing policy switched to '{policy}'.",
            )
        return policy

    def get_collaboration_mode(
        self, conn: sqlite3.Connection | None = None
    ) -> CollaborationMode:
        if conn is not None:
            row = conn.execute(
                "SELECT value FROM settings WHERE key='collaboration_mode'"
            ).fetchone()
            val = row["value"] if row else "swarm"
            if val not in ("swarm", "teamwork", "high_precision"):
                val = "swarm"
            return val  # type: ignore[return-value]
        with self.read() as rconn:
            return self.get_collaboration_mode(rconn)

    def set_collaboration_mode(self, mode: CollaborationMode) -> CollaborationMode:
        if mode not in ("swarm", "teamwork", "high_precision"):
            raise ValueError(f"Invalid collaboration_mode '{mode}'.")
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES ('collaboration_mode', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (mode,),
            )
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"Collaboration mode switched to '{mode}'.",
            )
        return mode

    # ---------- Row Mappers ----------

    def _count_active_slots(self, conn: sqlite3.Connection, node_id: str) -> int:
        now_dt = utc_now()
        rows = conn.execute(
            """
            SELECT id, status, assigned_to, reviewer_id, review_lease_expires_at
            FROM tasks
            WHERE (assigned_to=? AND status IN ('assigned', 'in_progress'))
               OR (reviewer_id=? AND status='review')
            """,
            (node_id, node_id),
        ).fetchall()
        active_ids: set[str] = set()
        for r in rows:
            if r["assigned_to"] == node_id and r["status"] in ("assigned", "in_progress"):
                active_ids.add(r["id"])
            if r["reviewer_id"] == node_id and r["status"] == "review":
                exp = r["review_lease_expires_at"]
                if not exp or parse_iso(exp) >= now_dt:
                    active_ids.add(r["id"])
        try:
            vrows = conn.execute(
                """
                SELECT tv.task_id AS task_id, tv.lease_expires_at AS lease_expires_at
                FROM task_verifications tv
                JOIN tasks t ON t.id = tv.task_id
                WHERE tv.verifier_id=? AND tv.verdict='leased'
                  AND tv.review_round = t.review_round AND t.status='review'
                """,
                (node_id,),
            ).fetchall()
        except sqlite3.OperationalError:
            vrows = []
        for r in vrows:
            exp = r["lease_expires_at"]
            if not exp or parse_iso(exp) >= now_dt:
                active_ids.add(r["task_id"])
        return len(active_ids)

    def _count_active_video_slots(
        self,
        conn: sqlite3.Connection,
        node_id: str,
        account_tag: str | None = None,
    ) -> int:
        """Count active generative video tasks held by a node (or shared Muse account_tag)."""
        rows = conn.execute(
            """
            SELECT t.id, t.kind, t.assigned_to, t.cinema_meta_json, n.account_tag AS acct
            FROM tasks t
            LEFT JOIN nodes n ON n.id = t.assigned_to
            WHERE t.status IN ('assigned', 'in_progress')
              AND t.kind IN ('video_shot', 'video_edit')
            """
        ).fetchall()
        cnt = 0
        for r in rows:
            meta: dict[str, Any] = {}
            if r["cinema_meta_json"]:
                try:
                    parsed = json.loads(r["cinema_meta_json"])
                    if isinstance(parsed, dict):
                        meta = parsed
                except (ValueError, TypeError):
                    meta = {}
            engine = str(meta.get("engine") or "muse_cinema").lower()
            phase = str(meta.get("phase") or "").lower()
            is_generative = engine == "muse_cinema" or (
                engine == "hybrid" and phase in ("planning", "rendering", "generative")
            )
            if not is_generative:
                continue
            if account_tag is not None:
                if (r["acct"] or "default") == account_tag:
                    cnt += 1
            elif r["assigned_to"] == node_id:
                cnt += 1
        return cnt

    def _count_active_render_slots(self, conn: sqlite3.Connection, node_id: str) -> int:
        """Count active cloud render/assembly tasks currently held by a node."""
        rows = conn.execute(
            """
            SELECT id, kind, cinema_meta_json
            FROM tasks
            WHERE assigned_to=? AND status IN ('assigned', 'in_progress')
              AND kind IN ('video_render', 'video_assembly', 'video_code', 'video_edit')
            """,
            (node_id,),
        ).fetchall()
        cnt = 0
        for r in rows:
            meta: dict[str, Any] = {}
            if r["cinema_meta_json"]:
                try:
                    parsed = json.loads(r["cinema_meta_json"])
                    if isinstance(parsed, dict):
                        meta = parsed
                except (ValueError, TypeError):
                    meta = {}
            phase = str(meta.get("phase") or "").lower()
            if r["kind"] in ("video_render", "video_assembly") or phase == "rendering":
                cnt += 1
        return cnt

    def _row_to_node(self, conn: sqlite3.Connection, row: sqlite3.Row) -> NodeRecord:
        keys = row.keys()
        tags_raw = row["tags_json"] if "tags_json" in keys and row["tags_json"] else "[]"
        probe_report: dict[str, Any] | None = None
        if "probe_report_json" in keys and row["probe_report_json"]:
            try:
                parsed_probe = json.loads(row["probe_report_json"])
                probe_report = parsed_probe if isinstance(parsed_probe, dict) else None
            except (ValueError, TypeError):
                probe_report = None
        acct = row["account_tag"] if "account_tag" in keys and row["account_tag"] else "default"
        return NodeRecord(
            id=row["id"],
            name=row["name"],
            provider=row["provider"],
            tier=row["tier"],
            role=row["role"],
            transport=row["transport"],
            status=row["status"],
            max_slots=int(row["max_slots"]),
            active_slots=self._count_active_slots(conn, row["id"]),
            capabilities=json.loads(row["capabilities_json"]),
            tags=json.loads(tags_raw),
            model_name=row["model_name"] if "model_name" in keys else None,
            verifier_score=int(row["verifier_score"]) if "verifier_score" in keys and row["verifier_score"] is not None else 5,
            account_tag=acct,
            video_slots=int(row["video_slots"]) if "video_slots" in keys and row["video_slots"] is not None else 1,
            render_slots=int(row["render_slots"]) if "render_slots" in keys and row["render_slots"] is not None else 1,
            active_video_slots=self._count_active_video_slots(conn, row["id"], account_tag=acct if row["provider"] == "muse" else None),
            active_render_slots=self._count_active_render_slots(conn, row["id"]),
            video_quota_until=row["video_quota_until"] if "video_quota_until" in keys else None,
            execution_env=row["execution_env"] if "execution_env" in keys and row["execution_env"] else "cloud",
            video_control_mode=(
                row["video_control_mode"]
                if "video_control_mode" in keys and row["video_control_mode"]
                else "controlled"
            ),
            chat_policy=(
                row["chat_policy"]
                if "chat_policy" in keys and row["chat_policy"]
                else "strict"
            ),
            probe_report=probe_report,
            tasks_completed=int(row["tasks_completed"]) if "tasks_completed" in keys else 0,
            tasks_failed=int(row["tasks_failed"]) if "tasks_failed" in keys else 0,
            last_error=row["last_error"] if "last_error" in keys else None,
            unacked_delivery_id=row["unacked_delivery_id"] if "unacked_delivery_id" in keys else None,
            last_seen=row["last_seen"],
            created_at=row["created_at"],
        )

    def _row_to_goal(self, row: sqlite3.Row) -> GoalRecord:
        keys = row.keys()
        return GoalRecord(
            id=row["id"],
            title=row["title"],
            description=row["description"],
            repo_url=row["repo_url"],
            domain=row["domain"] if "domain" in keys and row["domain"] else "code",
            owner_id=row["owner_id"] if "owner_id" in keys and row["owner_id"] else "admin",
            cinema_project_id=row["cinema_project_id"] if "cinema_project_id" in keys else None,
            status=row["status"],
            current_wave=int(row["current_wave"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_task(self, row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> TaskRecord:
        keys = row.keys()
        req_caps_raw = (
            row["required_capabilities_json"]
            if "required_capabilities_json" in keys and row["required_capabilities_json"]
            else "[]"
        )
        ctx_files_raw = (
            row["context_files_json"]
            if "context_files_json" in keys and row["context_files_json"]
            else "[]"
        )
        vote_summary: dict[str, Any] | None = None
        if "vote_summary_json" in keys and row["vote_summary_json"]:
            try:
                parsed = json.loads(row["vote_summary_json"])
                vote_summary = parsed if isinstance(parsed, dict) else None
            except (ValueError, TypeError):
                vote_summary = None
        cinema_meta: dict[str, Any] | None = None
        if "cinema_meta_json" in keys and row["cinema_meta_json"]:
            try:
                parsed_cm = json.loads(row["cinema_meta_json"])
                cinema_meta = parsed_cm if isinstance(parsed_cm, dict) else None
            except (ValueError, TypeError):
                cinema_meta = None
        verifications: list[TaskVerificationRecord] = []
        if conn is not None:
            verifications = self._list_task_verifications_conn(conn, row["id"])
        return TaskRecord(
            id=row["id"],
            goal_id=row["goal_id"],
            title=row["title"],
            description=row["description"],
            difficulty=row["difficulty"],
            kind=row["kind"],
            wave=int(row["wave"]),
            priority=int(row["priority"]) if "priority" in keys else 50,
            status=row["status"],
            owned_paths=json.loads(row["owned_paths_json"]),
            depends_on=json.loads(row["depends_on_json"]),
            preferred_provider=row["preferred_provider"],
            required_capabilities=json.loads(req_caps_raw),
            acceptance_criteria=row["acceptance_criteria"],
            test_command=row["test_command"] if "test_command" in keys else None,
            context_files=json.loads(ctx_files_raw),
            attempt_count=int(row["attempt_count"]) if "attempt_count" in keys else 0,
            max_retries=int(row["max_retries"]) if "max_retries" in keys else 3,
            assigned_to=row["assigned_to"],
            reviewer_id=row["reviewer_id"] if "reviewer_id" in keys else None,
            review_lease_expires_at=row["review_lease_expires_at"] if "review_lease_expires_at" in keys else None,
            required_verify_score=int(row["required_verify_score"]) if "required_verify_score" in keys and row["required_verify_score"] is not None else 2,
            current_verify_score=int(row["current_verify_score"]) if "current_verify_score" in keys and row["current_verify_score"] is not None else 0,
            min_verify_passes=int(row["min_verify_passes"]) if "min_verify_passes" in keys and row["min_verify_passes"] is not None else 1,
            completed_verify_passes=int(row["completed_verify_passes"]) if "completed_verify_passes" in keys and row["completed_verify_passes"] is not None else 0,
            review_round=int(row["review_round"]) if "review_round" in keys and row["review_round"] is not None else 1,
            coder_reject_cycles=int(row["coder_reject_cycles"]) if "coder_reject_cycles" in keys and row["coder_reject_cycles"] is not None else 0,
            coordinator_interventions=int(row["coordinator_interventions"]) if "coordinator_interventions" in keys and row["coordinator_interventions"] is not None else 0,
            resolution_mode=row["resolution_mode"] if "resolution_mode" in keys and row["resolution_mode"] else "normal",
            vote_summary=vote_summary,
            verifications=verifications,
            branch_name=row["branch_name"],
            result_summary=row["result_summary"],
            feedback=row["feedback"],
            lease_expires_at=row["lease_expires_at"],
            cinema_meta=cinema_meta,
            created_by=row["created_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_verification(self, row: sqlite3.Row) -> TaskVerificationRecord:
        keys = row.keys()
        checklist: dict[str, Any] = {}
        if "checklist_json" in keys and row["checklist_json"]:
            try:
                parsed = json.loads(row["checklist_json"])
                checklist = parsed if isinstance(parsed, dict) else {}
            except (ValueError, TypeError):
                checklist = {}
        rubric_scores: dict[str, int | None] | None = None
        if "rubric_scores_json" in keys and row["rubric_scores_json"]:
            try:
                parsed_r = json.loads(row["rubric_scores_json"])
                rubric_scores = parsed_r if isinstance(parsed_r, dict) else None
            except (ValueError, TypeError):
                rubric_scores = None
        fix_recipe: dict[str, Any] | None = None
        if "fix_recipe_json" in keys and row["fix_recipe_json"]:
            try:
                parsed_f = json.loads(row["fix_recipe_json"])
                fix_recipe = parsed_f if isinstance(parsed_f, dict) else None
            except (ValueError, TypeError):
                fix_recipe = None
        return TaskVerificationRecord(
            id=row["id"],
            task_id=row["task_id"],
            review_round=int(row["review_round"]),
            verifier_id=row["verifier_id"],
            verifier_score=int(row["verifier_score"]),
            verdict=row["verdict"],
            severity=row["severity"] if "severity" in keys and row["severity"] else "none",
            checklist=checklist,
            notes=row["notes"] if "notes" in keys else None,
            tests_passed=(bool(row["tests_passed"]) if "tests_passed" in keys and row["tests_passed"] is not None else None),
            syntax_ok=(bool(row["syntax_ok"]) if "syntax_ok" in keys and row["syntax_ok"] is not None else None),
            asset_version=int(row["asset_version"]) if "asset_version" in keys and row["asset_version"] is not None else None,
            take_attempt_id=row["take_attempt_id"] if "take_attempt_id" in keys else None,
            quality_score=float(row["quality_score"]) if "quality_score" in keys and row["quality_score"] is not None else None,
            rubric_scores=rubric_scores,
            technical_ok=(bool(row["technical_ok"]) if "technical_ok" in keys and row["technical_ok"] is not None else None),
            critical_defect=bool(row["critical_defect"]) if "critical_defect" in keys and row["critical_defect"] is not None else False,
            fix_recipe=fix_recipe,
            lease_expires_at=row["lease_expires_at"] if "lease_expires_at" in keys else None,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _list_task_verifications_conn(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        review_round: int | None = None,
    ) -> list[TaskVerificationRecord]:
        try:
            if review_round is None:
                rows = conn.execute(
                    "SELECT * FROM task_verifications WHERE task_id=? ORDER BY review_round ASC, created_at ASC",
                    (task_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM task_verifications WHERE task_id=? AND review_round=? ORDER BY created_at ASC",
                    (task_id, review_round),
                ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [self._row_to_verification(r) for r in rows]

    def list_task_verifications(
        self,
        task_id: str,
        review_round: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> list[TaskVerificationRecord]:
        if conn is not None:
            return self._list_task_verifications_conn(conn, task_id, review_round)
        with self.read() as rconn:
            return self._list_task_verifications_conn(rconn, task_id, review_round)

    def _refresh_task_reviewer(
        self, conn: sqlite3.Connection, task_id: str, now: str
    ) -> None:
        """Point legacy tasks.reviewer_id at a remaining leased verifier, or clear it."""
        row = conn.execute(
            "SELECT status, review_round FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
        if not row:
            return
        nxt = None
        try:
            nxt = conn.execute(
                """
                SELECT verifier_id, lease_expires_at FROM task_verifications
                WHERE task_id=? AND review_round=? AND verdict='leased'
                ORDER BY created_at ASC LIMIT 1
                """,
                (task_id, int(row["review_round"])),
            ).fetchone()
        except sqlite3.OperationalError:
            nxt = None
        if nxt and row["status"] == "review":
            conn.execute(
                "UPDATE tasks SET reviewer_id=?, review_lease_expires_at=?, updated_at=? WHERE id=?",
                (nxt["verifier_id"], nxt["lease_expires_at"], now, task_id),
            )
        else:
            conn.execute(
                "UPDATE tasks SET reviewer_id=NULL, review_lease_expires_at=NULL, updated_at=? WHERE id=?",
                (now, task_id),
            )

    def _row_to_bundle(self, row: sqlite3.Row) -> BundleRecord:
        return BundleRecord(
            id=row["id"],
            agent_id=row["agent_id"],
            task_ids=json.loads(row["task_ids_json"]),
            summary=row["summary"],
            branch_name=row["branch_name"],
            pushed=bool(row["pushed"]),
            syntax_ok=bool(row["syntax_ok"]),
            syntax_errors=json.loads(row["syntax_errors_json"]),
            file_count=int(row["file_count"]),
            test_command=row["test_command"],
            test_output=row["test_output"],
            created_at=row["created_at"],
        )

    def _row_to_bundle_detail(self, row: sqlite3.Row) -> BundleDetailRecord:
        base = self._row_to_bundle(row)
        files_raw = json.loads(row["files_json"]) if row["files_json"] else []
        files = [BundleFile(**item) for item in files_raw]
        return BundleDetailRecord(**base.model_dump(), files=files)

    def _row_to_message(self, row: sqlite3.Row) -> BoardMessageRecord:
        return BoardMessageRecord(
            id=row["id"],
            sender_id=row["sender_id"],
            recipient_id=row["recipient_id"],
            mentions=json.loads(row["mentions_json"]),
            kind=row["kind"],
            content=row["content"],
            created_at=row["created_at"],
        )

    def _row_to_context(self, row: sqlite3.Row) -> ContextEntryRecord:
        return ContextEntryRecord(
            key=row["key"],
            value=row["value"],
            updated_by=row["updated_by"],
            updated_at=row["updated_at"],
        )

    # ---------- Shared Lease / Failover / Ack Helpers ----------

    def _release_node_leases(self, conn: sqlite3.Connection, node_id: str, now: str) -> list[str]:
        held = conn.execute(
            "SELECT id, kind, cinema_meta_json FROM tasks WHERE assigned_to=? AND status IN ('assigned', 'in_progress')",
            (node_id,),
        ).fetchall()
        released_ids: list[str] = []
        for r in held:
            tid = r["id"]
            meta: dict[str, Any] = {}
            if r["cinema_meta_json"]:
                try:
                    parsed = json.loads(r["cinema_meta_json"])
                    if isinstance(parsed, dict):
                        meta = parsed
                except (ValueError, TypeError):
                    meta = {}
            # Cinema v5 Page 6 & 11: releasing a node must NEVER auto-dispatch a duplicate
            # generative take or release its reservation when outcome is uncertain.
            if meta.get("take_attempt_id") and meta.get("take_attempt_status") in ("reserved", "dispatched", "in_flight"):
                meta["take_attempt_status"] = "uncertain"
                meta["waiting_reason"] = "uncertain_take_reconcile"
                conn.execute(
                    "UPDATE tasks SET lease_expires_at=NULL, cinema_meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(meta), now, tid),
                )
                conn.execute(
                    """
                    UPDATE cinema_take_attempts
                    SET status='uncertain', updated_at=?
                    WHERE id=? AND status IN ('reserved', 'dispatched', 'in_flight')
                    """,
                    (now, meta["take_attempt_id"]),
                )
                shot_id = meta.get("shot_id")
                if shot_id:
                    conn.execute(
                        "UPDATE cinema_shots SET phase='waiting_for_reconciliation', waiting_reason='uncertain_take_reconcile', updated_at=? WHERE id=?",
                        (now, shot_id),
                    )
                continue
            conn.execute(
                "UPDATE tasks SET status='pending', assigned_to=NULL, lease_expires_at=NULL, updated_at=? WHERE id=?",
                (now, tid),
            )
            released_ids.append(tid)
        review_ids = [
            r["task_id"]
            for r in conn.execute(
                "SELECT DISTINCT task_id FROM task_verifications WHERE verifier_id=? AND verdict='leased'",
                (node_id,),
            ).fetchall()
        ]
        conn.execute(
            "DELETE FROM task_verifications WHERE verifier_id=? AND verdict='leased'",
            (node_id,),
        )
        legacy_ids = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM tasks WHERE reviewer_id=? AND status='review'",
                (node_id,),
            ).fetchall()
        ]
        for tid in dict.fromkeys([*review_ids, *legacy_ids]):
            self._refresh_task_reviewer(conn, tid, now)
        return released_ids

    def _promote_backup_coordinator(
        self,
        conn: sqlite3.Connection,
        departed_id: str,
        reason: str,
        released_count: int = 0,
    ) -> str | None:
        other_coords = conn.execute(
            "SELECT id FROM nodes WHERE id != ? AND role='coordinator' AND status NOT IN ('quota_exhausted', 'offline')",
            (departed_id,),
        ).fetchall()
        if other_coords:
            return other_coords[0]["id"]

        candidates = conn.execute(
            "SELECT * FROM nodes WHERE id != ? AND status NOT IN ('quota_exhausted', 'offline', 'draining')",
            (departed_id,),
        ).fetchall()
        if not candidates:
            candidates = conn.execute(
                "SELECT * FROM nodes WHERE id != ? AND status NOT IN ('quota_exhausted', 'offline')",
                (departed_id,),
            ).fetchall()

        if not candidates:
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"ALERT: Coordinator @{departed_id} reported {reason} and no healthy backup node is online.",
            )
            return None

        ranked = sorted(
            candidates,
            key=lambda r: (
                0 if r["status"] == "draining" else 1,
                PROVIDER_COORD_RANK.get(r["provider"], 1),
                TIER_RANK.get(r["tier"], 1),
                1 if r["role"] == "coder" else 0,
            ),
            reverse=True,
        )
        winner = ranked[0]
        promoted_id = str(winner["id"])
        conn.execute(
            "UPDATE nodes SET role='coordinator', role_changed_unread=1 WHERE id=?",
            (promoted_id,),
        )
        self._insert_message(
            conn,
            sender_id="hub",
            recipient_id=promoted_id,
            kind="handoff",
            content=(
                f"AUTO-FAILOVER: @{departed_id} reported {reason}. "
                f"@{promoted_id} has been promoted to Coordinator. "
                f"Released {released_count} task(s). Resume from current wave and board state."
            ),
        )
        return promoted_id

    def _mark_agent_deliveries_acked(self, conn: sqlite3.Connection, agent_id: str) -> None:
        conn.execute(
            "UPDATE deliveries SET acked=1 WHERE agent_id=? AND acked=0",
            (agent_id,),
        )
        conn.execute(
            "UPDATE nodes SET unacked_delivery_id=NULL WHERE id=?",
            (agent_id,),
        )

    def _rollback_delivery_row(self, conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> None:
        deliv_id = row["id"]
        agent_id = row["agent_id"]
        prev_seq = int(row["prev_last_read_msg_seq"])
        role_was_unread = int(row["role_changed_was_unread"])
        task_ids: list[str] = json.loads(row["task_ids_json"])
        review_ids: list[str] = json.loads(row["review_task_ids_json"])

        node_row = conn.execute("SELECT * FROM nodes WHERE id=?", (agent_id,)).fetchone()
        if node_row:
            new_seq = min(int(node_row["last_read_msg_seq"]), prev_seq)
            new_role_unread = 1 if role_was_unread else int(node_row["role_changed_unread"])
            clear_unacked = None if node_row["unacked_delivery_id"] == deliv_id else node_row["unacked_delivery_id"]
            conn.execute(
                "UPDATE nodes SET last_read_msg_seq=?, role_changed_unread=?, unacked_delivery_id=? WHERE id=?",
                (new_seq, new_role_unread, clear_unacked, agent_id),
            )

        for tid in task_ids:
            conn.execute(
                """
                UPDATE tasks
                SET status='pending', assigned_to=NULL, lease_expires_at=NULL,
                    attempt_count=MAX(0, attempt_count - 1), updated_at=?
                WHERE id=? AND status='assigned' AND assigned_to=?
                """,
                (now, tid, agent_id),
            )

        for rtid in review_ids:
            conn.execute(
                "DELETE FROM task_verifications WHERE task_id=? AND verifier_id=? AND verdict='leased'",
                (rtid, agent_id),
            )
            self._refresh_task_reviewer(conn, rtid, now)

        conn.execute("UPDATE deliveries SET acked=-1 WHERE id=?", (deliv_id,))
        if node_row and node_row["status"] == "working" and self._count_active_slots(conn, agent_id) == 0:
            conn.execute(
                "UPDATE nodes SET status='sleeping' WHERE id=? AND status='working'",
                (agent_id,),
            )

    def _rollback_agent_unacked_deliveries(self, conn: sqlite3.Connection, agent_id: str, now: str) -> list[str]:
        rows = conn.execute(
            "SELECT * FROM deliveries WHERE agent_id=? AND acked=0",
            (agent_id,),
        ).fetchall()
        rolled: list[str] = []
        for r in rows:
            self._rollback_delivery_row(conn, r, now)
            rolled.append(r["id"])
        return rolled

    def _healthy_verifier_count(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM nodes WHERE role='verifier' AND status NOT IN ('quota_exhausted', 'offline', 'draining')"
        ).fetchone()
        return int(row["cnt"]) if row else 0

    # ---------- Auto-Roster & Nodes ----------

    def _allocate_auto_id(self, conn: sqlite3.Connection, provider: str) -> str:
        prefix = PROVIDER_ID_PREFIX.get(provider, "agent")
        existing_ids = {r["id"] for r in conn.execute("SELECT id FROM nodes").fetchall()}
        idx = 1
        while f"{prefix}-{idx}" in existing_ids:
            idx += 1
        return f"{prefix}-{idx}"

    def _choose_auto_role(self, conn: sqlite3.Connection, provider: str, existing_id: str) -> RoleType:
        rows = conn.execute(
            "SELECT id, role FROM nodes WHERE id != ? AND status NOT IN ('quota_exhausted', 'offline')",
            (existing_id,),
        ).fetchall()
        coord_count = sum(1 for r in rows if r["role"] == "coordinator")
        if coord_count == 0 and provider != "muse":
            return "coordinator"
        coder_count = sum(1 for r in rows if r["role"] == "coder")
        if coder_count == 0:
            return "coder"
        verifier_count = sum(1 for r in rows if r["role"] == "verifier")
        if self.get_collaboration_mode(conn) == "high_precision":
            needed_verifiers = max(2, (coder_count + 1) // 2)
        else:
            needed_verifiers = max(1, coder_count // self.verifier_ratio)
        if verifier_count < needed_verifiers:
            return "verifier"
        return "coder"

    def register_node(self, req: NodeRegisterRequest) -> NodeRecord:
        now = iso_now()
        with self.transaction() as conn:
            self.reclaim_unacked_deliveries(conn)
            node_id = self._allocate_auto_id(conn, req.provider) if req.id.lower() == "auto" else req.id

            existing = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            transport: TransportMode = req.transport or ("bundle" if req.provider == "muse" else "git_branch")
            if req.role == "auto":
                if existing and existing["status"] not in ("quota_exhausted", "offline"):
                    assigned_role: RoleType = existing["role"]
                else:
                    assigned_role = self._choose_auto_role(conn, req.provider, node_id)
            else:
                assigned_role = req.role

            max_slots = req.max_slots
            if req.provider == "muse" and max_slots == 1 and existing is None:
                max_slots = 4

            name = req.name or node_id
            caps_json = json.dumps(req.capabilities)
            tags_json = json.dumps(req.tags)
            account_tag = (req.account_tag or "default").strip() or "default"
            video_slots = int(req.video_slots)
            render_slots = int(req.render_slots)
            execution_env = req.execution_env or "cloud"
            video_control_mode = req.video_control_mode or "controlled"
            chat_policy = req.chat_policy or "strict"
            existing_model = existing["model_name"] if existing and "model_name" in existing.keys() else None
            model_name = req.model_name if req.model_name is not None else existing_model
            if req.verifier_score is not None:
                verifier_score = int(req.verifier_score)
            elif existing and req.model_name is None and "verifier_score" in existing.keys() and existing["verifier_score"] is not None:
                verifier_score = int(existing["verifier_score"])
            else:
                verifier_score = compute_default_verifier_score(req.provider, req.tier, model_name)
            if existing:
                if existing["status"] in ("offline", "quota_exhausted"):
                    self._rollback_agent_unacked_deliveries(conn, node_id, now)
                    existing = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
                    assert existing is not None
                role_changed = 1 if existing["role"] != assigned_role else int(existing["role_changed_unread"])
                conn.execute(
                    """
                    UPDATE nodes
                    SET name=?, provider=?, tier=?, role=?, transport=?, status='sleeping',
                        max_slots=?, capabilities_json=?, tags_json=?, model_name=?, verifier_score=?,
                        account_tag=?, video_slots=?, render_slots=?, execution_env=?,
                        video_control_mode=?, chat_policy=?,
                        last_error=NULL, last_seen=?, role_changed_unread=?
                    WHERE id=?
                    """,
                    (
                        name,
                        req.provider,
                        req.tier,
                        assigned_role,
                        transport,
                        max_slots,
                        caps_json,
                        tags_json,
                        model_name,
                        verifier_score,
                        account_tag,
                        video_slots,
                        render_slots,
                        execution_env,
                        video_control_mode,
                        chat_policy,
                        now,
                        role_changed,
                        node_id,
                    ),
                )
            else:
                max_seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM messages").fetchone()
                max_seq = int(max_seq_row["s"]) if max_seq_row else 0
                conn.execute(
                    """
                    INSERT INTO nodes(
                        id, name, provider, tier, role, transport, status, max_slots,
                        capabilities_json, tags_json, model_name, verifier_score,
                        account_tag, video_slots, render_slots, execution_env,
                        video_control_mode, chat_policy,
                        last_seen, created_at, role_changed_unread, last_read_msg_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, 'sleeping', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        node_id,
                        name,
                        req.provider,
                        req.tier,
                        assigned_role,
                        transport,
                        max_slots,
                        caps_json,
                        tags_json,
                        model_name,
                        verifier_score,
                        account_tag,
                        video_slots,
                        render_slots,
                        execution_env,
                        video_control_mode,
                        chat_policy,
                        now,
                        now,
                        max_seq,
                    ),
                )
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=None,
                    kind="system",
                    content=f"Node @{node_id} ({req.provider}/{req.tier}, {transport}) joined roster as {assigned_role}.",
                )
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, row)

    def get_node(self, node_id: str) -> NodeRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, row) if row else None

    def list_nodes(self, conn: sqlite3.Connection | None = None) -> list[NodeRecord]:
        if conn is not None:
            rows = conn.execute("SELECT * FROM nodes ORDER BY created_at ASC").fetchall()
            return [self._row_to_node(conn, r) for r in rows]
        with self.read() as rconn:
            return self.list_nodes(rconn)

    def update_node(
        self,
        node_id: str,
        model_name: str | None = None,
        verifier_score: int | None = None,
        role: RoleType | None = None,
        tier: TierType | None = None,
        max_slots: int | None = None,
        capabilities: list[str] | None = None,
        account_tag: str | None = None,
        video_slots: int | None = None,
        render_slots: int | None = None,
        execution_env: str | None = None,
        video_control_mode: str | None = None,
        chat_policy: str | None = None,
    ) -> NodeRecord | None:
        if verifier_score is not None and not (1 <= int(verifier_score) <= 20):
            raise ValueError("verifier_score must be between 1 and 20.")
        if max_slots is not None and not (1 <= int(max_slots) <= 20):
            raise ValueError("max_slots must be between 1 and 20.")
        if role is not None and role not in ("coordinator", "coder", "verifier"):
            raise ValueError(f"Invalid role '{role}'.")
        if tier is not None and tier not in ("high", "medium", "fast"):
            raise ValueError(f"Invalid tier '{tier}'.")
        if execution_env is not None and execution_env not in ("cloud", "local", "unknown"):
            raise ValueError(f"Invalid execution_env '{execution_env}'.")
        if video_control_mode is not None and video_control_mode not in ("controlled", "chat_only", "none"):
            raise ValueError(f"Invalid video_control_mode '{video_control_mode}'.")
        if chat_policy is not None and chat_policy not in ("strict", "owner_approved_chat"):
            raise ValueError(f"Invalid chat_policy '{chat_policy}'.")
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                return None
            keys = row.keys()
            new_model = model_name if model_name is not None else row["model_name"]
            new_tier = tier if tier is not None else row["tier"]
            if verifier_score is not None:
                new_score = int(verifier_score)
            elif model_name is not None and model_name != row["model_name"]:
                new_score = compute_default_verifier_score(row["provider"], new_tier, new_model)
            elif tier is not None and tier != row["tier"] and row["provider"] in ("claude", "gemini", "gpt", "custom"):
                new_score = compute_default_verifier_score(row["provider"], new_tier, new_model)
            else:
                new_score = int(row["verifier_score"]) if row["verifier_score"] is not None else 5
            new_role = role if role is not None else row["role"]
            new_max = int(max_slots) if max_slots is not None else int(row["max_slots"])
            new_caps = json.dumps(capabilities) if capabilities is not None else row["capabilities_json"]
            new_acct = account_tag if account_tag is not None else (row["account_tag"] or "default")
            new_vslots = int(video_slots) if video_slots is not None else int(row["video_slots"] if row["video_slots"] is not None else 1)
            new_rslots = int(render_slots) if render_slots is not None else int(row["render_slots"] if row["render_slots"] is not None else 1)
            new_env = execution_env if execution_env is not None else (row["execution_env"] or "cloud")
            new_ctrl = (
                video_control_mode
                if video_control_mode is not None
                else (row["video_control_mode"] if "video_control_mode" in keys and row["video_control_mode"] else "controlled")
            )
            new_chat_pol = (
                chat_policy
                if chat_policy is not None
                else (row["chat_policy"] if "chat_policy" in keys and row["chat_policy"] else "strict")
            )
            role_changed = 1 if new_role != row["role"] else int(row["role_changed_unread"])
            if new_role == "coordinator" and row["role"] != "coordinator":
                conn.execute(
                    "UPDATE nodes SET role='coder', role_changed_unread=1 WHERE role='coordinator' AND id != ?",
                    (node_id,),
                )
            conn.execute(
                """
                UPDATE nodes
                SET model_name=?, verifier_score=?, role=?, tier=?, max_slots=?,
                    capabilities_json=?, account_tag=?, video_slots=?, render_slots=?,
                    execution_env=?, video_control_mode=?, chat_policy=?,
                    role_changed_unread=?, last_seen=?
                WHERE id=?
                """,
                (
                    new_model,
                    new_score,
                    new_role,
                    new_tier,
                    new_max,
                    new_caps,
                    new_acct,
                    new_vslots,
                    new_rslots,
                    new_env,
                    new_ctrl,
                    new_chat_pol,
                    role_changed,
                    now,
                    node_id,
                ),
            )
            if new_role != row["role"]:
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=node_id,
                    kind="handoff",
                    content=f"Role updated: @{node_id} changed from {row['role']} to {new_role}.",
                )
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, updated)

    def set_video_cooldown(
        self,
        node_id: str,
        reason: str = "video_rate_limit",
        cooldown_minutes: int = 60,
        clear: bool = False,
    ) -> dict[str, Any]:
        """Pause ONLY generative video_gen for this node's account_tag until cooldown expires.

        Coding tasks and render_slots remain active so the node stays productive (v5 Page 6 & 9).
        """
        now_dt = utc_now()
        now = now_dt.isoformat()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                raise ValueError(f"Node '{node_id}' not found.")
            acct = row["account_tag"] or "default"
            until_iso = None if (clear or cooldown_minutes <= 0) else (now_dt + timedelta(minutes=cooldown_minutes)).isoformat()
            if row["provider"] == "muse":
                conn.execute(
                    "UPDATE nodes SET video_quota_until=?, last_error=?, last_seen=? WHERE provider='muse' AND account_tag=?",
                    (until_iso, None if clear else reason, now, acct),
                )
            else:
                conn.execute(
                    "UPDATE nodes SET video_quota_until=?, last_error=?, last_seen=? WHERE id=?",
                    (until_iso, None if clear else reason, now, node_id),
                )
            released_ids: list[str] = []
            if until_iso is not None:
                # Release ONLY generative video tasks that have not yet registered an unknown in-flight take
                held = conn.execute(
                    "SELECT id, cinema_meta_json FROM tasks WHERE assigned_to=? AND status IN ('assigned', 'in_progress') AND kind IN ('video_shot', 'video_edit')",
                    (node_id,),
                ).fetchall()
                for hr in held:
                    meta: dict[str, Any] = {}
                    if hr["cinema_meta_json"]:
                        try:
                            parsed = json.loads(hr["cinema_meta_json"])
                            if isinstance(parsed, dict):
                                meta = parsed
                        except (ValueError, TypeError):
                            meta = {}
                    engine = str(meta.get("engine") or "muse_cinema").lower()
                    if engine == "muse_cinema" and not meta.get("take_attempt_id"):
                        conn.execute(
                            "UPDATE tasks SET status='pending', assigned_to=NULL, lease_expires_at=NULL, updated_at=? WHERE id=?",
                            (now, hr["id"]),
                        )
                        released_ids.append(hr["id"])
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=(
                    f"Node @{node_id} (account '{acct}') video_gen cooldown cleared."
                    if until_iso is None
                    else f"Node @{node_id} (account '{acct}') paused video_gen until {until_iso} ({reason}); coding & render slots remain active."
                ),
            )
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return {
                "node": self._row_to_node(conn, updated).model_dump(),
                "account_tag": acct,
                "video_quota_until": until_iso,
                "released_video_tasks": released_ids,
            }

    def record_node_probe(self, node_id: str, probe: dict[str, Any]) -> NodeRecord:
        """Store verified capability probe report (v5 Page 9) and merge verified capabilities into node."""
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                raise ValueError(f"Node '{node_id}' not found.")
            caps = list(json.loads(row["capabilities_json"] or "[]"))
            cap_set = {c.strip().lower() for c in caps if c.strip()}
            if probe.get("ffmpeg_ok") and probe.get("mp4_transfer_ok"):
                for auto_cap in ("ffmpeg_code", "render"):
                    if auto_cap not in cap_set:
                        caps.append(auto_cap)
                        cap_set.add(auto_cap)
            if probe.get("persian_font_ok") and "persian_font" not in cap_set:
                caps.append("persian_font")
                cap_set.add("persian_font")
            if probe.get("audio_sample_ok") and "audio_render" not in cap_set:
                caps.append("audio_render")
                cap_set.add("audio_render")
            if probe.get("browser_ok") and "browser" not in cap_set:
                caps.append("browser")
                cap_set.add("browser")
            if probe.get("webgl_ok") and "webgl" not in cap_set:
                caps.append("webgl")
                cap_set.add("webgl")
            for extra in probe.get("add_capabilities") or []:
                ex = str(extra).strip()
                if ex and ex.lower() not in cap_set:
                    caps.append(ex)
                    cap_set.add(ex.lower())
            report = {**probe, "probed_at": now}
            conn.execute(
                "UPDATE nodes SET capabilities_json=?, probe_report_json=?, last_seen=? WHERE id=?",
                (json.dumps(caps), json.dumps(report), now, node_id),
            )
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, updated)

    def delete_node(self, node_id: str) -> bool:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                return False
            was_role = row["role"]
            released = self._release_node_leases(conn, node_id, now)
            conn.execute("DELETE FROM deliveries WHERE agent_id=?", (node_id,))
            conn.execute("DELETE FROM nodes WHERE id=?", (node_id,))
            if was_role == "coordinator":
                self._promote_backup_coordinator(conn, node_id, reason="deregistered", released_count=len(released))
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"Node @{node_id} ({was_role}) deregistered; released {len(released)} task(s).",
            )
            return True

    def set_node_status(
        self,
        node_id: str,
        status: NodeStatus,
        last_error: str | None = None,
    ) -> NodeRecord | None:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                return None
            was_role = row["role"]
            conn.execute(
                "UPDATE nodes SET status=?, last_error=?, last_seen=? WHERE id=?",
                (status, last_error, now, node_id),
            )
            if status in ("offline", "quota_exhausted"):
                self._rollback_agent_unacked_deliveries(conn, node_id, now)
                conn.execute("UPDATE nodes SET unacked_delivery_id=NULL WHERE id=?", (node_id,))
                released = self._release_node_leases(conn, node_id, now)
                if was_role == "coordinator":
                    self._promote_backup_coordinator(
                        conn,
                        node_id,
                        reason=last_error or status,
                        released_count=len(released),
                    )
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, updated)

    def reclaim_stale_nodes(
        self,
        conn: sqlite3.Connection | None = None,
        exclude_node_id: str | None = None,
    ) -> list[str]:
        if conn is None:
            with self.transaction() as wconn:
                return self.reclaim_stale_nodes(wconn, exclude_node_id=exclude_node_id)

        now_dt = utc_now()
        now = now_dt.isoformat()
        rows = conn.execute(
            "SELECT * FROM nodes WHERE status NOT IN ('offline', 'quota_exhausted')"
        ).fetchall()
        marked_offline: list[str] = []
        stale_coordinators: list[tuple[str, int]] = []
        for r in rows:
            nid = r["id"]
            if exclude_node_id and nid == exclude_node_id:
                continue
            timeout = self.bundle_offline_after_seconds if r["transport"] == "bundle" else self.offline_after_seconds
            if timeout <= 0:
                continue
            elapsed = (now_dt - parse_iso(r["last_seen"])).total_seconds()
            if elapsed > timeout:
                self._rollback_agent_unacked_deliveries(conn, nid, now)
                released = self._release_node_leases(conn, nid, now)
                conn.execute(
                    "UPDATE nodes SET status='offline', unacked_delivery_id=NULL WHERE id=?",
                    (nid,),
                )
                marked_offline.append(nid)
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=None,
                    kind="system",
                    content=(
                        f"Node @{nid} ({r['role']}) marked offline after heartbeat timeout; "
                        f"released {len(released)} task(s)."
                    ),
                )
                if r["role"] == "coordinator":
                    stale_coordinators.append((nid, len(released)))

        for coord_id, released_cnt in stale_coordinators:
            self._promote_backup_coordinator(
                conn,
                coord_id,
                reason="offline_timeout",
                released_count=released_cnt,
            )
        return marked_offline

    def heartbeat(self, node_id: str, status: str | None = None, extend_lease: bool = True) -> NodeRecord | None:
        now = iso_now()
        new_lease = (utc_now() + timedelta(seconds=self.lease_seconds)).isoformat()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            if not row:
                return None
            effective_status = status if status is not None else row["status"]
            if effective_status == "offline":
                effective_status = "sleeping"
            self._mark_agent_deliveries_acked(conn, node_id)
            conn.execute(
                "UPDATE nodes SET last_seen=?, status=? WHERE id=?",
                (now, effective_status, node_id),
            )
            if extend_lease:
                conn.execute(
                    "UPDATE tasks SET lease_expires_at=?, updated_at=? "
                    "WHERE assigned_to=? AND status IN ('assigned', 'in_progress')",
                    (new_lease, now, node_id),
                )
                conn.execute(
                    "UPDATE tasks SET review_lease_expires_at=?, updated_at=? "
                    "WHERE reviewer_id=? AND status='review'",
                    (new_lease, now, node_id),
                )
                conn.execute(
                    "UPDATE task_verifications SET lease_expires_at=?, updated_at=? "
                    "WHERE verifier_id=? AND verdict='leased'",
                    (new_lease, now, node_id),
                )
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, updated)

    # ---------- Delivery Acks ----------

    def ack_delivery(self, agent_id: str, delivery_id: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE deliveries SET acked=1 WHERE id=? AND agent_id=? AND acked=0",
                (delivery_id, agent_id),
            )
            if cur.rowcount == 0:
                return False
            conn.execute(
                "UPDATE nodes SET unacked_delivery_id=NULL WHERE id=? AND unacked_delivery_id=?",
                (agent_id, delivery_id),
            )
            return True

    def reclaim_unacked_deliveries(self, conn: sqlite3.Connection | None = None) -> list[str]:
        if conn is None:
            with self.transaction() as wconn:
                return self.reclaim_unacked_deliveries(wconn)

        now_dt = utc_now()
        now = now_dt.isoformat()
        rows = conn.execute("SELECT * FROM deliveries WHERE acked=0").fetchall()
        reclaimed: list[str] = []
        for r in rows:
            if parse_iso(r["expires_at"]) < now_dt:
                self._rollback_delivery_row(conn, r, now)
                reclaimed.append(r["id"])
        return reclaimed

    # ---------- Goals ----------

    def create_goal(
        self,
        title: str,
        description: str,
        repo_url: str | None = None,
        domain: GoalDomain = "code",
        owner_id: str = "admin",
        cinema_project_id: str | None = None,
    ) -> GoalRecord:
        gid = short_id("goal")
        now = iso_now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO goals(
                    id, title, description, repo_url, domain, owner_id, cinema_project_id,
                    status, current_wave, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', 0, ?, ?)
                """,
                (gid, title, description, repo_url, domain, owner_id, cinema_project_id, now, now),
            )
            prefix = "Cinema goal" if domain == "cinema" else "New goal"
            self._insert_message(
                conn,
                sender_id="user" if owner_id == "admin" else owner_id,
                recipient_id=None,
                kind="system",
                content=f"@coordinator {prefix} created ({gid}): {title}",
            )
            row = conn.execute("SELECT * FROM goals WHERE id=?", (gid,)).fetchone()
            return self._row_to_goal(row)

    def list_goals(self, domain: GoalDomain | None = None) -> list[GoalRecord]:
        with self.read() as conn:
            if domain:
                rows = conn.execute(
                    "SELECT * FROM goals WHERE domain=? ORDER BY created_at DESC",
                    (domain,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM goals ORDER BY created_at DESC").fetchall()
            return [self._row_to_goal(r) for r in rows]

    def get_active_goal(
        self,
        conn: sqlite3.Connection | None = None,
        domain: GoalDomain | None = None,
    ) -> GoalRecord | None:
        if conn is not None:
            if domain:
                row = conn.execute(
                    "SELECT * FROM goals WHERE status='active' AND domain=? ORDER BY created_at DESC LIMIT 1",
                    (domain,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM goals WHERE status='active' ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
            return self._row_to_goal(row) if row else None
        with self.read() as rconn:
            return self.get_active_goal(rconn, domain=domain)

    def get_active_goals(
        self,
        conn: sqlite3.Connection | None = None,
        domain: GoalDomain | None = None,
    ) -> list[GoalRecord]:
        if conn is not None:
            if domain:
                rows = conn.execute(
                    "SELECT * FROM goals WHERE status='active' AND domain=? ORDER BY created_at DESC",
                    (domain,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM goals WHERE status='active' ORDER BY created_at DESC"
                ).fetchall()
            return [self._row_to_goal(r) for r in rows]
        with self.read() as rconn:
            return self.get_active_goals(rconn, domain=domain)

    def update_goal_status(self, goal_id: str, status: str) -> GoalRecord | None:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE goals SET status=?, updated_at=? WHERE id=?",
                (status, now, goal_id),
            )
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"Goal {goal_id} status changed to '{status}'.",
            )
            updated = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
            return self._row_to_goal(updated)

    # ---------- Tasks ----------

    def create_tasks_bulk(
        self,
        goal_id: str,
        created_by: str,
        items: list[TaskCreateItem],
        allow_same_wave_overlap: bool = True,
    ) -> list[TaskRecord]:
        if not items:
            raise ValueError("Task batch must not be empty.")
        now = iso_now()
        created: list[TaskRecord] = []
        with self.transaction() as conn:
            goal = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
            if not goal:
                raise ValueError(f"Goal '{goal_id}' not found.")

            self._mark_agent_deliveries_acked(conn, created_by)

            generated_ids: list[str] = []
            key_to_id: dict[str, str] = {}
            norm_paths_list: list[list[str]] = []
            for item in items:
                tid = short_id("task")
                generated_ids.append(tid)
                if item.key:
                    if item.key in key_to_id:
                        raise ValueError(f"Duplicate task key '{item.key}' in batch.")
                    key_to_id[item.key] = tid
                norm_paths_list.append([normalize_rel_path(p) for p in item.owned_paths if normalize_rel_path(p)])

            existing_rows = conn.execute(
                "SELECT id, goal_id, wave, status, owned_paths_json, depends_on_json FROM tasks"
            ).fetchall()
            known_ids: set[str] = {r["id"] for r in existing_rows} | set(generated_ids)
            wave_by_id: dict[str, int] = {r["id"]: int(r["wave"]) for r in existing_rows}
            for idx, item in enumerate(items):
                wave_by_id[generated_ids[idx]] = int(item.wave)
            dep_graph: dict[str, list[str]] = {
                r["id"]: json.loads(r["depends_on_json"]) for r in existing_rows
            }

            collab_mode = self.get_collaboration_mode(conn)
            resolved_deps_list: list[list[str]] = []
            for idx, item in enumerate(items):
                tid = generated_ids[idx]
                resolved_deps: list[str] = []
                for dep in item.depends_on:
                    target_dep = key_to_id.get(dep, dep)
                    if target_dep == tid:
                        raise ValueError(f"Task '{item.title}' cannot depend on itself.")
                    if target_dep not in known_ids:
                        raise ValueError(f"Unknown dependency '{dep}' in task '{item.title}'.")
                    if (
                        collab_mode in ("teamwork", "high_precision")
                        and wave_by_id.get(target_dep, item.wave) > item.wave
                    ):
                        raise ValueError(
                            f"Wave deadlock forbidden in {collab_mode} mode: task '{item.title}' (wave {item.wave}) "
                            f"cannot depend on later-wave task '{target_dep}' (wave {wave_by_id[target_dep]})."
                        )
                    if target_dep not in resolved_deps:
                        resolved_deps.append(target_dep)
                resolved_deps_list.append(resolved_deps)
                dep_graph[tid] = resolved_deps

            # Cycle detection (0 = unvisited, 1 = visiting, 2 = visited)
            state: dict[str, int] = {}

            def _dfs(node: str) -> None:
                st = state.get(node, 0)
                if st == 1:
                    raise ValueError(f"Dependency cycle detected involving task '{node}'.")
                if st == 2:
                    return
                state[node] = 1
                for dep_id in dep_graph.get(node, []):
                    _dfs(dep_id)
                state[node] = 2

            for tid in generated_ids:
                _dfs(tid)

            if not allow_same_wave_overlap:
                for i in range(len(items)):
                    for j in range(i + 1, len(items)):
                        if items[i].wave == items[j].wave and paths_overlap(norm_paths_list[i], norm_paths_list[j]):
                            raise ValueError(
                                f"Same-wave owned_paths overlap in wave {items[i].wave} "
                                f"between '{items[i].title}' and '{items[j].title}'."
                            )
                existing_goal_active = [
                    r for r in existing_rows if r["goal_id"] == goal_id and r["status"] != "done"
                ]
                for i, item in enumerate(items):
                    for ex in existing_goal_active:
                        if int(ex["wave"]) == item.wave:
                            ex_paths = json.loads(ex["owned_paths_json"])
                            if paths_overlap(norm_paths_list[i], ex_paths):
                                raise ValueError(
                                    f"Same-wave owned_paths overlap in wave {item.wave} "
                                    f"between '{item.title}' and existing task '{ex['id']}'."
                                )

            min_wave = min(item.wave for item in items)
            for idx, item in enumerate(items):
                tid = generated_ids[idx]
                norm_paths = norm_paths_list[idx]
                resolved_deps = resolved_deps_list[idx]
                default_score, default_passes = compute_default_verify_targets(
                    collab_mode, item.difficulty, item.kind
                )
                req_score = item.required_verify_score if item.required_verify_score is not None else default_score
                min_passes = item.min_verify_passes if item.min_verify_passes is not None else default_passes
                cinema_meta_json = json.dumps(item.cinema_meta) if item.cinema_meta is not None else None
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
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, NULL, NULL, ?, 0, ?, 0, 1, 0, 0, 'normal', NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        goal_id,
                        item.title,
                        item.description,
                        item.difficulty,
                        item.kind,
                        item.wave,
                        item.priority,
                        json.dumps(norm_paths),
                        json.dumps(resolved_deps),
                        item.preferred_provider,
                        json.dumps(item.required_capabilities),
                        item.acceptance_criteria,
                        item.test_command,
                        json.dumps(item.context_files),
                        item.max_retries,
                        req_score,
                        min_passes,
                        cinema_meta_json,
                        created_by,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
                created.append(self._row_to_task(row, conn))

            if int(goal["current_wave"]) == 0 and min_wave > 0:
                conn.execute(
                    "UPDATE goals SET current_wave=?, updated_at=? WHERE id=?",
                    (min_wave, now, goal_id),
                )
            self._insert_message(
                conn,
                sender_id=created_by,
                recipient_id=None,
                kind="system",
                content=f"Queued {len(created)} tasks for goal {goal_id} (waves: {sorted({t.wave for t in created})}).",
            )
        return created

    def list_tasks(self, goal_id: str | None = None, status: str | None = None) -> list[TaskRecord]:
        query = "SELECT * FROM tasks WHERE 1=1"
        params: list[Any] = []
        if goal_id:
            query += " AND goal_id=?"
            params.append(goal_id)
        if status:
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY wave ASC, priority DESC, created_at ASC"
        with self.read() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_task(r, conn) for r in rows]

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(row, conn) if row else None

    def delete_task(self, task_id: str) -> bool:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return False
            prev_owner = row["assigned_to"]
            prev_reviewer = row["reviewer_id"]
            goal_id = row["goal_id"]
            conn.execute("DELETE FROM task_verifications WHERE task_id=?", (task_id,))
            conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            for actor in {a for a in (prev_owner, prev_reviewer) if a}:
                if self._count_active_slots(conn, actor) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, actor),
                    )
            self._advance_goal_wave_if_ready(conn, goal_id)
            return True

    def update_task(
        self,
        task_id: str,
        status: str | None = None,
        branch_name: str | None = None,
        result_summary: str | None = None,
        feedback: str | None = None,
        assigned_to: str | None = None,
        reviewer_id: str | None = None,
        acceptance_criteria: str | None = None,
        required_verify_score: int | None = None,
        min_verify_passes: int | None = None,
        resolution_mode: str | None = None,
        tie_break_verdict: str | None = None,
        coordinator_id: str | None = None,
        cinema_meta: dict[str, Any] | None = None,
    ) -> TaskRecord | None:
        if required_verify_score is not None and not (1 <= int(required_verify_score) <= 20):
            raise ValueError("required_verify_score must be between 1 and 20.")
        if min_verify_passes is not None and not (1 <= int(min_verify_passes) <= 10):
            raise ValueError("min_verify_passes must be between 1 and 10.")
        if resolution_mode is not None and resolution_mode not in (
            "normal",
            "weighted_vote",
            "coordinator_override",
        ):
            raise ValueError(f"Invalid resolution_mode '{resolution_mode}'.")
        if tie_break_verdict is not None and tie_break_verdict not in ("done", "failed"):
            raise ValueError(f"Invalid tie_break_verdict '{tie_break_verdict}'.")
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            prev_status = row["status"]
            prev_owner = row["assigned_to"]
            prev_reviewer = row["reviewer_id"]
            mode = self.get_collaboration_mode(conn)
            vote_summary: dict[str, Any] = {}
            if row["vote_summary_json"]:
                try:
                    parsed = json.loads(row["vote_summary_json"])
                    if isinstance(parsed, dict):
                        vote_summary = parsed
                except (ValueError, TypeError):
                    vote_summary = {}
            previous_coder = vote_summary.get("previous_coder") or prev_owner

            existing_cinema_meta: dict[str, Any] | None = None
            if "cinema_meta_json" in row.keys() and row["cinema_meta_json"]:
                try:
                    parsed_cm = json.loads(row["cinema_meta_json"])
                    if isinstance(parsed_cm, dict):
                        existing_cinema_meta = parsed_cm
                except (ValueError, TypeError):
                    existing_cinema_meta = None
            merged_cinema_meta = (
                {**(existing_cinema_meta or {}), **cinema_meta}
                if cinema_meta is not None
                else existing_cinema_meta
            )

            new_status = status if status is not None else prev_status
            if tie_break_verdict is not None:
                new_status = tie_break_verdict
            new_branch = branch_name if branch_name is not None else row["branch_name"]
            new_summary = result_summary if result_summary is not None else row["result_summary"]
            new_feedback = feedback if feedback is not None else row["feedback"]
            new_assigned = assigned_to if assigned_to is not None else prev_owner
            new_reviewer = reviewer_id if reviewer_id is not None else prev_reviewer
            new_criteria = (
                acceptance_criteria if acceptance_criteria is not None else row["acceptance_criteria"]
            )
            new_req_score = (
                int(required_verify_score)
                if required_verify_score is not None
                else int(row["required_verify_score"])
            )
            new_min_passes = (
                int(min_verify_passes)
                if min_verify_passes is not None
                else int(row["min_verify_passes"])
            )
            new_resolution = resolution_mode if resolution_mode is not None else row["resolution_mode"]
            new_lease = row["lease_expires_at"]
            new_review_lease = row["review_lease_expires_at"]
            new_current_score = int(row["current_verify_score"])
            new_completed_passes = int(row["completed_verify_passes"])
            new_attempt_count = int(row["attempt_count"])

            # TEAMWORK handoff gate: entering review requires a result summary.
            if (
                mode == "teamwork"
                and new_status == "review"
                and prev_status != "review"
                and not (new_summary and str(new_summary).strip())
            ):
                raise ValueError(
                    "TEAMWORK mode requires a handoff result_summary when transitioning to review."
                )

            # Forbid coder self-approval in teamwork / high_precision
            # (a coordinator tie-break is the explicit exception).
            if (
                mode in ("teamwork", "high_precision")
                and new_status == "done"
                and prev_status != "done"
                and tie_break_verdict is None
                and new_reviewer
                and prev_owner
                and new_reviewer == prev_owner
            ):
                raise ValueError(
                    "Coder self-approval is forbidden in teamwork/high_precision mode."
                )

            # Cinema v3 direct-transition eligibility guard (PDF v3 Page 8).
            if (
                new_status == "done"
                and prev_status != "done"
                and (row["kind"] in CINEMA_TASK_KINDS or existing_cinema_meta)
                and new_reviewer
                and tie_break_verdict is None
            ):
                rev_row = conn.execute("SELECT * FROM nodes WHERE id=?", (new_reviewer,)).fetchone()
                if rev_row:
                    task_snap = self._row_to_task(row, conn)
                    ok, reason = check_cinema_verifier_eligibility(
                        task_snap, self._row_to_node(conn, rev_row)
                    )
                    if not ok:
                        raise ValueError(reason)

            reopening_escalated = (
                prev_status == "failed"
                and new_status == "pending"
                and bool(vote_summary.get("awaiting_coordinator_intervention"))
            )
            if reopening_escalated:
                vote_summary["awaiting_coordinator_intervention"] = False
                vote_summary["coordinator_reopened_by"] = coordinator_id or "coordinator"
                new_current_score = 0
                new_completed_passes = 0

            if tie_break_verdict is not None:
                vote_summary["awaiting_tie_break"] = False
                vote_summary["final_decision"] = f"{tie_break_verdict}_coordinator_tie_break"
                vote_summary["tie_break_by"] = coordinator_id or "coordinator"
                new_resolution = "coordinator_override"

            if new_status == "review" and prev_status != "review":
                # Fresh verification round accounting (round number itself is
                # advanced by the reject/escalation path in submit_task_verification).
                new_current_score = 0
                new_completed_passes = 0
                new_reviewer = reviewer_id
                new_review_lease = None

            if new_status in ("review", "done", "failed", "pending"):
                new_lease = None
                if new_status == "pending":
                    new_assigned = None
                    new_reviewer = None
                    new_review_lease = None
                elif new_status in ("done", "failed"):
                    new_review_lease = None

            conn.execute(
                """
                UPDATE tasks
                SET status=?, branch_name=?, result_summary=?, feedback=?,
                    assigned_to=?, reviewer_id=?, lease_expires_at=?, review_lease_expires_at=?,
                    acceptance_criteria=?, required_verify_score=?, min_verify_passes=?,
                    resolution_mode=?, current_verify_score=?, completed_verify_passes=?,
                    attempt_count=?, vote_summary_json=?, cinema_meta_json=?, updated_at=?
                WHERE id=?
                """,
                (
                    new_status,
                    new_branch,
                    new_summary,
                    new_feedback,
                    new_assigned,
                    new_reviewer,
                    new_lease,
                    new_review_lease,
                    new_criteria,
                    new_req_score,
                    new_min_passes,
                    new_resolution,
                    new_current_score,
                    new_completed_passes,
                    new_attempt_count,
                    json.dumps(vote_summary) if vote_summary else None,
                    json.dumps(merged_cinema_meta) if merged_cinema_meta is not None else None,
                    now,
                    task_id,
                ),
            )

            if new_status == "review" and prev_status != "review":
                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND verdict='leased'",
                    (task_id,),
                )
            if new_status in ("done", "failed", "pending") and prev_status == "review":
                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND review_round=? AND verdict='leased'",
                    (task_id, int(row["review_round"])),
                )

            # Implicitly ack deliveries for the acting agent
            if new_status in ("in_progress", "review") and (new_assigned or prev_owner):
                self._mark_agent_deliveries_acked(conn, new_assigned or prev_owner)
            elif new_status in ("done", "failed") and (new_reviewer or prev_reviewer):
                self._mark_agent_deliveries_acked(conn, new_reviewer or prev_reviewer)

            # Track per-node completion/failure counters on status transitions
            stat_owner = new_assigned or prev_owner or previous_coder
            if stat_owner:
                if new_status == "done" and prev_status != "done":
                    conn.execute(
                        "UPDATE nodes SET tasks_completed = tasks_completed + 1 WHERE id=?",
                        (stat_owner,),
                    )
                elif new_status == "failed" and prev_status != "failed":
                    conn.execute(
                        "UPDATE nodes SET tasks_failed = tasks_failed + 1 WHERE id=?",
                        (stat_owner,),
                    )

            for actor in {a for a in (prev_owner, prev_reviewer) if a}:
                if new_status in ("review", "done", "failed", "pending"):
                    if self._count_active_slots(conn, actor) == 0:
                        conn.execute(
                            "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                            (now, actor),
                        )

            if tie_break_verdict is not None:
                target = f"@{previous_coder} " if previous_coder else ""
                self._insert_message(
                    conn,
                    sender_id=coordinator_id or "coordinator",
                    recipient_id=previous_coder,
                    kind="handoff",
                    content=(
                        f"@coordinator {target}Tie-break resolved for task {task_id} "
                        f"({row['title']}): {tie_break_verdict} (coordinator_override)."
                    ),
                )
                if new_status == "done":
                    self._advance_goal_wave_if_ready(conn, row["goal_id"])
            elif new_status == "review" and prev_status != "review":
                if self._healthy_verifier_count(conn) > 0:
                    mention_target = "@verifier"
                else:
                    mention_target = "@coordinator @verifier"
                self._insert_message(
                    conn,
                    sender_id=prev_owner or "hub",
                    recipient_id=None,
                    kind="system",
                    content=f"{mention_target} Task {task_id} ({row['title']}) ready for verification on branch '{new_branch or 'unspecified'}'.",
                )
            elif new_status == "failed" and new_feedback and prev_status != "failed":
                target = f"@{prev_owner} " if prev_owner else "@coordinator "
                self._insert_message(
                    conn,
                    sender_id=new_reviewer or "verifier",
                    recipient_id=prev_owner,
                    kind="feedback",
                    content=f"{target}Task {task_id} needs fixes: {new_feedback}",
                )
            elif new_status == "done" and prev_status != "done":
                self._advance_goal_wave_if_ready(conn, row["goal_id"])
            elif reopening_escalated:
                self._insert_message(
                    conn,
                    sender_id=coordinator_id or "coordinator",
                    recipient_id=previous_coder,
                    kind="handoff",
                    content=(
                        f"@{previous_coder} Task {task_id} ({row['title']}) re-opened by "
                        f"Coordinator after escalation; please fix and resubmit."
                        if previous_coder
                        else f"Task {task_id} ({row['title']}) re-opened by Coordinator after escalation."
                    ),
                )

            updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(updated, conn)


    # ---------- Weighted Verification Quorum ----------

    def get_swarm_sizing(
        self, conn: sqlite3.Connection | None = None
    ) -> SwarmSizingRecord:
        if conn is not None:
            mode = self.get_collaboration_mode(conn)
            nodes = self.list_nodes(conn)
            tasks = [
                self._row_to_task(r, conn)
                for r in conn.execute("SELECT * FROM tasks").fetchall()
            ]
            return compute_swarm_sizing(mode, nodes, tasks)
        with self.read() as rconn:
            return self.get_swarm_sizing(rconn)

    def compute_cinema_budget_status(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        account_tag: str | None = None,
        now_dt: datetime | None = None,
    ) -> dict[str, Any]:
        """Compute atomic project cap, account rolling-window cap, uncertain_halt, and effective cap (v5 Pages 4-6)."""
        now_dt = now_dt or utc_now()
        prow = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
        if not prow:
            raise ValueError(f"Cinema project '{project_id}' not found.")
        pkeys = prow.keys()
        budget_tier = (
            str(prow["generation_budget"]).lower()
            if "generation_budget" in pkeys and prow["generation_budget"]
            else "economy"
        )
        policy = CINEMA_GENERATION_BUDGET_POLICIES.get(budget_tier, CINEMA_GENERATION_BUDGET_POLICIES["economy"])
        acct = (
            account_tag
            or (prow["account_tag"] if "account_tag" in pkeys and prow["account_tag"] else "default")
            or "default"
        )
        allow_regen = bool(prow["allow_regeneration"]) if "allow_regeneration" in pkeys else False
        allow_chat = bool(prow["allow_uncontrolled_chat"]) if "allow_uncontrolled_chat" in pkeys else False

        proj_rows = conn.execute(
            "SELECT * FROM cinema_take_attempts WHERE project_id=? AND status != 'released_not_sent'",
            (project_id,),
        ).fetchall()
        proj_used_attempts = len(proj_rows)
        proj_used_seconds = round(sum(float(r["requested_seconds"] or 0.0) for r in proj_rows), 2)
        proj_used_regens = sum(1 for r in proj_rows if r["operation_type"] == "regenerate")

        proj_max_attempts = int(policy["max_attempts"])
        proj_max_seconds = float(policy["max_requested_seconds"])
        proj_max_regens = int(policy["max_regenerations"])

        proj_rem_attempts = max(0, proj_max_attempts - proj_used_attempts)
        proj_rem_seconds = round(max(0.0, proj_max_seconds - proj_used_seconds), 2)
        proj_rem_regens = max(0, proj_max_regens - proj_used_regens)

        acct_row = conn.execute(
            "SELECT * FROM cinema_account_budgets WHERE account_tag=?",
            (acct,),
        ).fetchone()
        window_seconds = int(acct_row["window_seconds"]) if acct_row else 86400
        acct_max_attempts = (
            int(acct_row["max_attempts"])
            if acct_row and acct_row["max_attempts"] is not None
            else None
        )
        acct_max_seconds = (
            float(acct_row["max_requested_seconds"])
            if acct_row and acct_row["max_requested_seconds"] is not None
            else None
        )
        acct_chat_policy = (
            str(acct_row["chat_policy"])
            if acct_row and acct_row["chat_policy"]
            else "strict"
        )
        cutoff_iso = (now_dt - timedelta(seconds=window_seconds)).isoformat()
        acct_rows = conn.execute(
            """
            SELECT * FROM cinema_take_attempts
            WHERE account_tag=? AND status != 'released_not_sent' AND created_at >= ?
            """,
            (acct, cutoff_iso),
        ).fetchall()
        acct_used_attempts = len(acct_rows)
        acct_used_seconds = round(sum(float(r["requested_seconds"] or 0.0) for r in acct_rows), 2)
        acct_rem_attempts = (
            None if acct_max_attempts is None else max(0, acct_max_attempts - acct_used_attempts)
        )
        acct_rem_seconds = (
            None
            if acct_max_seconds is None
            else round(max(0.0, acct_max_seconds - acct_used_seconds), 2)
        )

        # Page 5 & 6: any unresolved uncertain attempt halts new dispatches on BOTH project and account!
        uncertain_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM cinema_take_attempts
            WHERE (project_id=? OR account_tag=?) AND status='uncertain' AND reconciled=0
            """,
            (project_id, acct),
        ).fetchone()
        uncertain_halt = bool(uncertain_row and int(uncertain_row["cnt"]) > 0)

        if budget_tier == "zero" or uncertain_halt:
            eff_attempts = 0
            eff_seconds = 0.0
        else:
            eff_attempts = (
                proj_rem_attempts
                if acct_rem_attempts is None
                else min(proj_rem_attempts, acct_rem_attempts)
            )
            eff_seconds = (
                proj_rem_seconds
                if acct_rem_seconds is None
                else round(min(proj_rem_seconds, acct_rem_seconds), 2)
            )

        return {
            "generation_budget": budget_tier,
            "allow_regeneration": allow_regen,
            "allow_uncontrolled_chat": allow_chat,
            "max_single_clip_seconds": CINEMA_MAX_SINGLE_CLIP_SECONDS,
            "project_cap": {
                "max_attempts": proj_max_attempts,
                "used_attempts": proj_used_attempts,
                "remaining_attempts": proj_rem_attempts,
                "max_requested_seconds": proj_max_seconds,
                "used_requested_seconds": proj_used_seconds,
                "remaining_requested_seconds": proj_rem_seconds,
                "max_regenerations": proj_max_regens,
                "used_regenerations": proj_used_regens,
                "remaining_regenerations": proj_rem_regens,
                "regen_approved": allow_regen,
            },
            "account_cap": {
                "account_tag": acct,
                "window_seconds": window_seconds,
                "max_attempts": acct_max_attempts,
                "used_attempts_in_window": acct_used_attempts,
                "remaining_attempts": acct_rem_attempts,
                "max_requested_seconds": acct_max_seconds,
                "used_requested_seconds_in_window": acct_used_seconds,
                "remaining_requested_seconds": acct_rem_seconds,
                "chat_policy": acct_chat_policy,
                "uncertain_halt": uncertain_halt,
            },
            "effective_remaining_attempts": eff_attempts,
            "effective_remaining_seconds": eff_seconds,
            "uncertain_halt": uncertain_halt,
        }

    def compute_cinema_metering(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        account_tag: str | None = None,
    ) -> dict[str, Any]:
        """Compute the 4 independent metering numbers (v5 Page 6 & 8). Unknown is ALWAYS None, never 0."""
        prow = conn.execute("SELECT * FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
        if not prow:
            raise ValueError(f"Cinema project '{project_id}' not found.")
        pkeys = prow.keys()
        acct = (
            account_tag
            or (prow["account_tag"] if "account_tag" in pkeys and prow["account_tag"] else "default")
            or "default"
        )

        # 1. Sent messages to Muse chat
        chat_rows = conn.execute(
            "SELECT id, internal_execution_count FROM cinema_chat_messages WHERE project_id=? ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()
        sent_msg_ids = [r["id"] for r in chat_rows]

        # 2. Actual attempts (controlled vs receipted vs unknown — NEVER guess from MP4 count)
        attempt_rows = conn.execute(
            "SELECT * FROM cinema_take_attempts WHERE project_id=? ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()
        active_attempts = [r for r in attempt_rows if r["status"] != "released_not_sent"]
        controlled_dispatches = sum(1 for r in active_attempts if r["control_path"] == "controlled")
        receipted_jobs = sum(1 for r in active_attempts if r["provider_job_id"])
        unknown_count_items = sum(
            1 for r in active_attempts if r["internal_execution_count"] is None
        )
        total_actual_attempts: int | None
        if unknown_count_items > 0:
            total_actual_attempts = None  # Unknown MUST stay None, distinct from 0!
        else:
            total_actual_attempts = sum(int(r["internal_execution_count"] or 0) for r in active_attempts)

        # 3. Video seconds (requested, delivered, input, edited — all separate!)
        requested_output_seconds = round(
            sum(float(r["requested_seconds"] or 0.0) for r in active_attempts), 2
        )
        known_delivered_list = [
            float(r["delivered_seconds"])
            for r in active_attempts
            if r["delivered_seconds"] is not None
        ]
        unknown_delivered = any(
            r["delivered_seconds"] is None and r["status"] in ("delivered", "uncertain")
            for r in active_attempts
        )
        delivered_output_seconds: float | None = (
            None if unknown_delivered else round(sum(known_delivered_list), 2)
        )
        input_video_seconds = round(
            sum(float(r["input_video_seconds"] or 0.0) for r in active_attempts), 2
        )
        seg_rows = conn.execute(
            "SELECT timeline_start_sec, timeline_end_sec FROM cinema_timeline_segments WHERE project_id=?",
            (project_id,),
        ).fetchall()
        if seg_rows:
            edited_timeline_seconds = round(
                sum(max(0.0, float(s["timeline_end_sec"]) - float(s["timeline_start_sec"])) for s in seg_rows),
                2,
            )
        else:
            shot_rows = conn.execute(
                "SELECT duration_sec FROM cinema_shots WHERE project_id=?",
                (project_id,),
            ).fetchall()
            edited_timeline_seconds = round(
                sum(max(0.0, float(s["duration_sec"] or 0.0)) for s in shot_rows), 2
            )

        # 4. Reported account usage observations (attributed_delta stays None if concurrent/stale!)
        obs_rows = conn.execute(
            """
            SELECT * FROM cinema_usage_observations
            WHERE project_id=? OR (project_id IS NULL AND account_tag=?)
            ORDER BY observed_at DESC
            """,
            (project_id, acct),
        ).fetchall()
        latest_obs: dict[str, Any] | None = None
        attributed_delta: float | None = None
        if obs_rows:
            top = obs_rows[0]
            latest_obs = {
                "id": top["id"],
                "account_tag": top["account_tag"],
                "phase": top["phase"],
                "window_type": top["window_type"],
                "indicator_value": float(top["indicator_value"]) if top["indicator_value"] is not None else None,
                "indicator_unit": top["indicator_unit"],
                "concurrent_usage_detected": bool(top["concurrent_usage_detected"]),
                "counter_updated": None if top["counter_updated"] is None else bool(top["counter_updated"]),
                "attributed_delta": float(top["attributed_delta"]) if top["attributed_delta"] is not None else None,
                "observed_at": top["observed_at"],
            }
            attributed_delta = latest_obs["attributed_delta"]

        # Determine active control path across project's attempts/nodes
        control_paths = {r["control_path"] for r in active_attempts}
        if "chat_only" in control_paths and "controlled" not in control_paths:
            control_path = "chat_only"
        elif "controlled" in control_paths:
            control_path = "controlled"
        else:
            node_modes = [
                r["video_control_mode"]
                for r in conn.execute(
                    "SELECT video_control_mode FROM nodes WHERE provider='muse' AND status NOT IN ('offline','quota_exhausted')"
                ).fetchall()
                if "video_control_mode" in r.keys() and r["video_control_mode"]
            ]
            if "controlled" in node_modes:
                control_path = "controlled"
            elif "chat_only" in node_modes:
                control_path = "chat_only"
            else:
                control_path = "none"

        return {
            "control_path": control_path,
            "sent_messages": {
                "count": len(sent_msg_ids),
                "message_ids": sent_msg_ids,
            },
            "actual_attempts": {
                "controlled_dispatches": controlled_dispatches,
                "receipted_jobs": receipted_jobs,
                "unknown_count_items": unknown_count_items,
                "total_actual_attempts": total_actual_attempts,
            },
            "video_seconds": {
                "requested_output_seconds": requested_output_seconds,
                "delivered_output_seconds": delivered_output_seconds,
                "known_delivered_seconds": round(sum(known_delivered_list), 2),
                "input_video_seconds": input_video_seconds,
                "edited_timeline_seconds": edited_timeline_seconds,
            },
            "reported_usage": {
                "latest_observation": latest_obs,
                "attributed_delta": attributed_delta,
                "observations_count": len(obs_rows),
            },
        }

    def _submit_cinema_task_verification(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        verifier_row: sqlite3.Row,
        req: TaskVerifyRequest,
        now: str,
    ) -> dict[str, Any]:
        """Cinema Architecture v5 verification: version lock, 5-axis rubric, preview->final, project/account budgets & conditional regen."""
        task_id = row["id"]
        task_before = self._row_to_task(row, conn)
        verifier_node = self._row_to_node(conn, verifier_row)
        meta = dict(task_before.cinema_meta or {})

        # 1. Strict Cinema verifier eligibility (enforced even in swarm mode — v5 Pages 7, 11, 14)
        ok, elig_reason = check_cinema_verifier_eligibility(task_before, verifier_node)
        if not ok:
            raise ValueError(elig_reason)

        # 2. Asset version & take attempt lock (v5 Pages 11 & 15)
        current_ver = int(meta.get("asset_version") or 0)
        if req.asset_version is not None and current_ver > 0 and int(req.asset_version) != current_ver:
            raise ValueError(
                f"Stale verification rejected: verdict targets asset_version={req.asset_version}, "
                f"but current asset_version is {current_ver}."
            )
        if (
            req.take_attempt_id is not None
            and meta.get("take_attempt_id")
            and req.take_attempt_id != meta.get("take_attempt_id")
        ):
            raise ValueError(
                f"Stale verification rejected: take_attempt_id '{req.take_attempt_id}' "
                f"does not match current '{meta.get('take_attempt_id')}'."
            )

        # 3. 5-axis rubric evaluation with N/A denominator normalization
        rubric_eval = evaluate_cinema_rubric(
            rubric_scores=req.rubric_scores,
            technical_ok=req.technical_ok,
            critical_defect=req.critical_defect,
            verdict=req.verdict,
        )

        review_round = int(row["review_round"])
        verifier_score = int(verifier_row["verifier_score"]) if verifier_row["verifier_score"] is not None else 5
        effective_verdict = "approve" if rubric_eval["approved"] else "reject"
        if rubric_eval["approved"] and req.verdict == "approve_with_nits":
            effective_verdict = "approve_with_nits"
        severity = req.severity or (
            "blocker" if not rubric_eval["approved"] else ("nit" if effective_verdict == "approve_with_nits" else "none")
        )
        existing = conn.execute(
            "SELECT * FROM task_verifications WHERE task_id=? AND review_round=? AND verifier_id=?",
            (task_id, review_round, req.verifier_id),
        ).fetchone()
        if existing:
            verif_id = existing["id"]
            conn.execute(
                """
                UPDATE task_verifications
                SET verifier_score=?, verdict=?, severity=?, checklist_json=?, notes=?,
                    tests_passed=?, syntax_ok=?, asset_version=?, take_attempt_id=?,
                    quality_score=?, rubric_scores_json=?, technical_ok=?, critical_defect=?,
                    fix_recipe_json=?, lease_expires_at=NULL, updated_at=?
                WHERE id=?
                """,
                (
                    verifier_score,
                    effective_verdict,
                    severity,
                    json.dumps(req.checklist or {}),
                    req.notes,
                    1 if req.technical_ok is not False else 0,
                    1 if req.technical_ok is not False else 0,
                    current_ver or req.asset_version,
                    meta.get("take_attempt_id") or req.take_attempt_id,
                    rubric_eval["quality_score"],
                    json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                    None if req.technical_ok is None else (1 if req.technical_ok else 0),
                    1 if req.critical_defect else 0,
                    json.dumps(req.fix_recipe) if req.fix_recipe else None,
                    now,
                    verif_id,
                ),
            )
        else:
            verif_id = short_id("verif")
            conn.execute(
                """
                INSERT INTO task_verifications(
                    id, task_id, review_round, verifier_id, verifier_score, verdict,
                    severity, checklist_json, notes, tests_passed, syntax_ok,
                    asset_version, take_attempt_id, quality_score, rubric_scores_json,
                    technical_ok, critical_defect, fix_recipe_json, lease_expires_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    verif_id,
                    task_id,
                    review_round,
                    req.verifier_id,
                    verifier_score,
                    effective_verdict,
                    severity,
                    json.dumps(req.checklist or {}),
                    req.notes,
                    1 if req.technical_ok is not False else 0,
                    1 if req.technical_ok is not False else 0,
                    current_ver or req.asset_version,
                    meta.get("take_attempt_id") or req.take_attempt_id,
                    rubric_eval["quality_score"],
                    json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                    None if req.technical_ok is None else (1 if req.technical_ok else 0),
                    1 if req.critical_defect else 0,
                    json.dumps(req.fix_recipe) if req.fix_recipe else None,
                    now,
                    now,
                ),
            )
        self._mark_agent_deliveries_acked(conn, req.verifier_id)

        shot_id = meta.get("shot_id")
        project_id = meta.get("project_id")
        revision_id = meta.get("revision_id")
        engine = str(meta.get("engine") or "muse_cinema").lower()
        tier = str(meta.get("quality_tier") or "pro").lower()
        policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
        prev_owner = row["assigned_to"] or meta.get("author_node_id")
        meta["last_score"] = rubric_eval["quality_score"]
        meta["last_rubric"] = rubric_eval["active_axes"]
        meta["reviewer_node_id"] = req.verifier_id

        wake_targets: list[str] = []
        outcome = "done"

        if rubric_eval["approved"]:
            # v5 Page 10: If preview render of a code-driven shot was approved, render THAT SAME code_version at final quality!
            render_stage = str(meta.get("render_stage") or "final").lower()
            review_stage = str(meta.get("review_stage") or "final").lower()
            if render_stage == "preview" and row["kind"] in ("video_code", "video_render"):
                outcome = "preview_approved_queue_final"
                meta["render_stage"] = "final"
                meta["phase"] = "waiting_for_renderer"
                meta["waiting_reason"] = "waiting_for_renderer"
                conn.execute(
                    """
                    UPDATE tasks
                    SET kind='video_render', status='pending', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=0, completed_verify_passes=0,
                        review_round=?, required_capabilities_json=?, cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (review_round + 1, json.dumps(["ffmpeg_code"]), json.dumps(meta), now, task_id),
                )
                if shot_id:
                    conn.execute(
                        """
                        UPDATE cinema_shots
                        SET render_stage='final', phase='waiting_for_renderer',
                            waiting_reason='waiting_for_renderer', reviewer_node_id=?,
                            last_score=?, last_rubric_json=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            req.verifier_id,
                            rubric_eval["quality_score"],
                            json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                            now,
                            shot_id,
                        ),
                    )
                wake_targets = ["coder", "coordinator"]
            elif engine == "hybrid" and review_stage == "code_layer":
                # v5 Page 11: Hybrid code layer approved by tier reviewer -> advance to final composite Gemini review
                outcome = "code_layer_approved_awaiting_final"
                meta["review_stage"] = "final"
                meta["phase"] = "reviewing"
                meta["waiting_reason"] = None
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='review', reviewer_id=NULL, review_lease_expires_at=NULL,
                        current_verify_score=0, completed_verify_passes=0,
                        review_round=?, cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (review_round + 1, json.dumps(meta), now, task_id),
                )
                if shot_id:
                    conn.execute(
                        "UPDATE cinema_shots SET reviewer_node_id=?, last_score=?, last_rubric_json=?, updated_at=? WHERE id=?",
                        (
                            req.verifier_id,
                            rubric_eval["quality_score"],
                            json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                            now,
                            shot_id,
                        ),
                    )
                wake_targets = ["verifier", "coordinator"]
            else:
                meta["phase"] = "done"
                meta["waiting_reason"] = None
                meta["take_attempt_status"] = "completed"
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='done', current_verify_score=?, completed_verify_passes=completed_verify_passes + 1,
                        reviewer_id=?, lease_expires_at=NULL, review_lease_expires_at=NULL,
                        cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (verifier_score, req.verifier_id, json.dumps(meta), now, task_id),
                )
                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND review_round=? AND verdict='leased'",
                    (task_id, review_round),
                )
                if prev_owner:
                    conn.execute("UPDATE nodes SET tasks_completed = tasks_completed + 1 WHERE id=?", (prev_owner,))
                if shot_id:
                    conn.execute(
                        """
                        UPDATE cinema_shots
                        SET phase='done', reviewer_node_id=?, last_score=?, last_rubric_json=?,
                            waiting_reason=NULL, updated_at=?
                        WHERE id=?
                        """,
                        (
                            req.verifier_id,
                            rubric_eval["quality_score"],
                            json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                            now,
                            shot_id,
                        ),
                    )
                # If assembly or final cut was approved — or all shots in a no-assembly revision are now done — finalize revision + project!
                if project_id:
                    proj_row = conn.execute("SELECT status FROM cinema_projects WHERE id=?", (project_id,)).fetchone()
                    if proj_row and proj_row["status"] != "cancelled":
                        is_final = row["kind"] == "video_assembly" or bool(meta.get("is_final_cut"))
                        if not is_final and revision_id:
                            rem_shots = conn.execute(
                                "SELECT COUNT(*) AS cnt FROM cinema_shots WHERE project_id=? AND revision_id=? AND phase != 'done'",
                                (project_id, revision_id),
                            ).fetchone()
                            if rem_shots and int(rem_shots["cnt"]) == 0:
                                is_final = True
                        if is_final and meta.get("asset_id"):
                            final_aid = meta["asset_id"]
                            conn.execute(
                                "UPDATE cinema_projects SET status='done', waiting_reason=NULL, final_asset_id=?, updated_at=? WHERE id=?",
                                (final_aid, now, project_id),
                            )
                            if revision_id:
                                conn.execute(
                                    "UPDATE cinema_revisions SET status='done', final_asset_id=?, updated_at=? WHERE id=?",
                                    (final_aid, now, revision_id),
                                )
                            conn.execute(
                                "UPDATE goals SET status='completed', updated_at=? WHERE id=?",
                                (now, row["goal_id"]),
                            )
                self._advance_goal_wave_if_ready(conn, row["goal_id"])
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=None,
                    kind="handoff",
                    content=(
                        f"@coordinator Cinema task {task_id} ({row['title']}) approved "
                        f"(v{current_ver}, Q={rubric_eval['quality_score'] or 'pass'})."
                    ),
                )
                wake_targets = ["coordinator", "coder"]
        else:
            # Rejected: archive rejected take for comparison, keep dispatched attempt CONSUMED (v5 Page 6 Step 4!)
            if meta.get("take_attempt_id"):
                conn.execute(
                    """
                    UPDATE cinema_take_attempts
                    SET status='rejected_consumed', updated_at=?
                    WHERE id=? AND status IN ('dispatched', 'in_flight', 'delivered')
                    """,
                    (now, meta["take_attempt_id"]),
                )

            rejected_history = list(meta.get("rejected_history") or [])
            rejected_history.append(
                {
                    "asset_id": meta.get("asset_id"),
                    "asset_version": current_ver,
                    "take_attempt_id": meta.get("take_attempt_id"),
                    "review_round": review_round,
                    "verifier_id": req.verifier_id,
                    "quality_score": rubric_eval["quality_score"],
                    "rubric": rubric_eval["active_axes"],
                    "reasons": rubric_eval["reasons"],
                    "notes": req.notes,
                    "fix_recipe": req.fix_recipe,
                    "at": now,
                }
            )
            meta["rejected_history"] = rejected_history
            meta["last_fix_recipe"] = req.fix_recipe

            fix_recipe = dict(req.fix_recipe or {})
            is_code_task = (
                row["kind"] in ("video_code", "video_render")
                or engine == "motion_code"
                or str(meta.get("review_stage") or "").lower() == "code_layer"
            )
            repair_tier = str(
                fix_recipe.get("repair_tier") or ("code_fix" if is_code_task else "reshoot")
            ).lower()
            max_code_fixes = int(meta.get("max_code_fixes") or policy["max_code_fixes"])
            max_gen_takes = int(meta.get("max_generative_takes") or CINEMA_MAX_GENERATIVE_TAKES)
            code_fix_count = int(meta.get("code_fix_count") or 0)
            gen_take_count = int(meta.get("gen_take_count") or (1 if not is_code_task else 0))
            local_edit_count = int(meta.get("local_edit_count") or 0)

            needs_review_reason: str | None = None
            next_phase = "authoring" if is_code_task else "planning"
            next_kind = row["kind"]
            next_req_caps: list[str] | None = None

            if req.replay_only:
                # Re-transfer / replay of identical file NEVER increments fix or generative counters
                next_phase = "waiting_for_renderer" if is_code_task else "rendering"
                outcome = "replay"
            elif repair_tier == "code_fix" or is_code_task:
                if code_fix_count >= max_code_fixes:
                    needs_review_reason = f"code_fix_budget_exhausted:{code_fix_count}/{max_code_fixes}"
                else:
                    code_fix_count += 1
                    meta["code_fix_count"] = code_fix_count
                    next_kind = "video_code"
                    next_phase = "authoring"
                    next_req_caps = ["ffmpeg_code"] if tier == "standard" else []
                    outcome = "retry_code_fix"
            elif repair_tier == "local_edit":
                if local_edit_count >= 3:
                    needs_review_reason = f"local_edit_budget_exhausted:{local_edit_count}/3"
                else:
                    local_edit_count += 1
                    meta["local_edit_count"] = local_edit_count
                    meta["engine"] = "ffmpeg_master"
                    next_kind = "video_render"
                    next_phase = "waiting_for_renderer"
                    next_req_caps = ["ffmpeg_code"]
                    outcome = "retry_local_edit"
            elif repair_tier == "engine_pivot" and str(fix_recipe.get("new_engine") or "").lower() == "motion_code":
                meta["engine"] = "motion_code"
                next_kind = "video_code"
                next_phase = "authoring"
                next_req_caps = ["ffmpeg_code"] if tier == "standard" else []
                outcome = "retry_engine_pivot"
            else:
                # v5 Pages 4 & 11: Conditional regeneration governed by WHOLE-PROJECT + ACCOUNT budget & owner prior approval!
                if project_id:
                    bstatus = self.compute_cinema_budget_status(conn, project_id)
                    btier = bstatus["generation_budget"]
                    pcap = bstatus["project_cap"]
                    req_sec = float(meta.get("requested_seconds") or meta.get("duration_sec") or 6.0)
                    if btier in ("zero", "economy") or pcap["max_regenerations"] <= 0:
                        needs_review_reason = f"regeneration_forbidden_in_budget:{btier}"
                    elif not bstatus["allow_regeneration"]:
                        needs_review_reason = "regeneration_requires_owner_approval"
                    elif pcap["remaining_regenerations"] <= 0:
                        needs_review_reason = f"regeneration_cap_exhausted:{pcap['used_regenerations']}/{pcap['max_regenerations']}"
                    elif bstatus["uncertain_halt"]:
                        needs_review_reason = "uncertain_consumption_halt"
                    elif bstatus["effective_remaining_attempts"] <= 0 or bstatus["effective_remaining_seconds"] < req_sec:
                        needs_review_reason = "waiting_for_budget"
                    else:
                        if repair_tier == "engine_pivot" and fix_recipe.get("new_engine"):
                            meta["engine"] = str(fix_recipe["new_engine"]).lower()
                        meta["take_attempt_id"] = None
                        meta["take_attempt_status"] = None
                        meta["operation_type"] = "regenerate"
                        next_phase = "rendering"
                        outcome = f"retry_{repair_tier}"
                else:
                    if gen_take_count >= max_gen_takes:
                        needs_review_reason = f"generative_take_budget_exhausted:{gen_take_count}/{max_gen_takes}"
                    else:
                        meta["take_attempt_id"] = None
                        meta["take_attempt_status"] = None
                        meta["operation_type"] = "regenerate"
                        next_phase = "rendering"
                        outcome = f"retry_{repair_tier}"

            feedback_text = req.notes or "; ".join(rubric_eval["reasons"]) or "Cinema review rejected."

            if needs_review_reason:
                # Deterministic stop -> needs_review (NEVER auto-upgrade tier or auto-publish!)
                outcome = "needs_review"
                meta["phase"] = "needs_review"
                meta["waiting_reason"] = needs_review_reason
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='failed', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        attempt_count=max_retries, feedback=?, cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (f"[needs_review:{needs_review_reason}] {feedback_text}", json.dumps(meta), now, task_id),
                )
                if shot_id:
                    conn.execute(
                        """
                        UPDATE cinema_shots
                        SET phase='needs_review', waiting_reason=?, code_fix_count=?, gen_take_count=?,
                            last_score=?, last_rubric_json=?, last_fix_recipe_json=?,
                            rejected_history_json=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            needs_review_reason,
                            code_fix_count,
                            gen_take_count,
                            rubric_eval["quality_score"],
                            json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                            json.dumps(fix_recipe) if fix_recipe else None,
                            json.dumps(rejected_history),
                            now,
                            shot_id,
                        ),
                    )
                if project_id:
                    conn.execute(
                        "UPDATE cinema_projects SET status='needs_review', waiting_reason=?, updated_at=? WHERE id=? AND status!='cancelled'",
                        (needs_review_reason, now, project_id),
                    )
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=None,
                    kind="feedback",
                    content=f"@coordinator Cinema task {task_id} ({row['title']}) stopped at needs_review ({needs_review_reason}). Best rejected take kept for comparison.",
                )
                wake_targets = ["coordinator"]
            else:
                meta["phase"] = next_phase
                meta["waiting_reason"] = None
                req_caps_json = (
                    json.dumps(next_req_caps)
                    if next_req_caps is not None
                    else row["required_capabilities_json"]
                )
                conn.execute(
                    """
                    UPDATE tasks
                    SET kind=?, status='pending', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=0, completed_verify_passes=0,
                        review_round=?, coder_reject_cycles=coder_reject_cycles + 1,
                        attempt_count=0, required_capabilities_json=?, feedback=?,
                        cinema_meta_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (next_kind, review_round + 1, req_caps_json, feedback_text, json.dumps(meta), now, task_id),
                )
                if shot_id:
                    conn.execute(
                        """
                        UPDATE cinema_shots
                        SET engine=?, operation_type=?, phase=?, waiting_reason=NULL, code_fix_count=?, gen_take_count=?,
                            take_attempt_id=?, last_score=?, last_rubric_json=?, last_fix_recipe_json=?,
                            rejected_history_json=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            meta.get("engine", engine),
                            meta.get("operation_type", "generate"),
                            next_phase,
                            code_fix_count,
                            gen_take_count,
                            meta.get("take_attempt_id"),
                            rubric_eval["quality_score"],
                            json.dumps(rubric_eval["active_axes"]) if rubric_eval["active_axes"] else None,
                            json.dumps(fix_recipe) if fix_recipe else None,
                            json.dumps(rejected_history),
                            now,
                            shot_id,
                        ),
                    )
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=prev_owner,
                    kind="feedback",
                    content=(
                        f"Cinema task {task_id} ({row['title']}) rejected (v{current_ver}, Q={rubric_eval['quality_score']}); "
                        f"routed to {outcome} (code_fix={code_fix_count}/{max_code_fixes}, takes={gen_take_count}/{max_gen_takes})."
                    ),
                )
                wake_targets = ["coder", "coordinator"]

        for actor in {a for a in (prev_owner, req.verifier_id) if a}:
            if self._count_active_slots(conn, actor) == 0:
                conn.execute(
                    "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                    (now, actor),
                )

        updated_row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        verif_row = conn.execute("SELECT * FROM task_verifications WHERE id=?", (verif_id,)).fetchone()
        return {
            "task": self._row_to_task(updated_row, conn),
            "verification": self._row_to_verification(verif_row),
            "evaluation": {
                "ready": True,
                "outcome": outcome,
                "cinema_rubric": rubric_eval,
                "code_fix_count": int(meta.get("code_fix_count") or 0),
                "gen_take_count": int(meta.get("gen_take_count") or 0),
                "asset_version": current_ver,
            },
            "wake_targets": wake_targets,
        }

    def submit_task_verification(
        self, task_id: str, req: TaskVerifyRequest
    ) -> dict[str, Any]:
        from dataclasses import asdict

        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                raise ValueError(f"Task '{task_id}' not found.")
            if row["status"] != "review":
                raise ValueError(
                    f"Task '{task_id}' is not in review (status='{row['status']}')."
                )
            verifier_row = conn.execute(
                "SELECT * FROM nodes WHERE id=?", (req.verifier_id,)
            ).fetchone()
            if not verifier_row:
                raise ValueError(f"Verifier '{req.verifier_id}' is not registered.")

            # Route Cinema tasks to the dedicated Cinema Studio v3 verification engine
            if row["kind"] in CINEMA_TASK_KINDS or ("cinema_meta_json" in row.keys() and row["cinema_meta_json"]):
                return self._submit_cinema_task_verification(conn, row, verifier_row, req, now)

            mode = self.get_collaboration_mode(conn)
            prev_owner = row["assigned_to"]
            if (
                mode in ("teamwork", "high_precision")
                and prev_owner
                and req.verifier_id == prev_owner
            ):
                raise ValueError(
                    "Coder self-approval is forbidden in teamwork/high_precision mode."
                )

            review_round = int(row["review_round"])
            existing = conn.execute(
                "SELECT * FROM task_verifications WHERE task_id=? AND review_round=? AND verifier_id=?",
                (task_id, review_round, req.verifier_id),
            ).fetchone()
            verifier_score = (
                int(existing["verifier_score"])
                if existing and existing["verdict"] == "leased"
                else int(verifier_row["verifier_score"])
                if verifier_row["verifier_score"] is not None
                else compute_default_verifier_score(
                    verifier_row["provider"], verifier_row["tier"], verifier_row["model_name"]
                )
            )
            severity = req.severity or (
                "blocker"
                if req.verdict == "reject"
                else "nit"
                if req.verdict == "approve_with_nits"
                else "none"
            )
            if existing:
                conn.execute(
                    """
                    UPDATE task_verifications
                    SET verifier_score=?, verdict=?, severity=?, checklist_json=?, notes=?,
                        tests_passed=?, syntax_ok=?, lease_expires_at=NULL, updated_at=?
                    WHERE id=?
                    """,
                    (
                        verifier_score,
                        req.verdict,
                        severity,
                        json.dumps(req.checklist or {}),
                        req.notes,
                        1 if req.tests_passed else 0,
                        1 if req.syntax_ok else 0,
                        now,
                        existing["id"],
                    ),
                )
                verif_id = existing["id"]
            else:
                verif_id = short_id("verif")
                conn.execute(
                    """
                    INSERT INTO task_verifications(
                        id, task_id, review_round, verifier_id, verifier_score, verdict,
                        severity, checklist_json, notes, tests_passed, syntax_ok,
                        lease_expires_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        verif_id,
                        task_id,
                        review_round,
                        req.verifier_id,
                        verifier_score,
                        req.verdict,
                        severity,
                        json.dumps(req.checklist or {}),
                        req.notes,
                        1 if req.tests_passed else 0,
                        1 if req.syntax_ok else 0,
                        now,
                        now,
                    ),
                )
            self._mark_agent_deliveries_acked(conn, req.verifier_id)

            task_before = self._row_to_task(
                conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone(), conn
            )
            round_verifs = self._list_task_verifications_conn(conn, task_id, review_round)
            evaluation = evaluate_verification_round(task_before, round_verifs)

            old_summary: dict[str, Any] = {}
            if row["vote_summary_json"]:
                try:
                    parsed = json.loads(row["vote_summary_json"])
                    if isinstance(parsed, dict):
                        old_summary = parsed
                except (ValueError, TypeError):
                    old_summary = {}
            vote_summary = {**old_summary, **evaluation.vote_summary}
            if prev_owner:
                vote_summary["previous_coder"] = prev_owner
            feedback = evaluation.consolidated_feedback
            wake_targets: list[str] = []

            if evaluation.outcome == "waiting":
                conn.execute(
                    """
                    UPDATE tasks
                    SET current_verify_score=?, completed_verify_passes=?,
                        vote_summary_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        evaluation.approve_weight,
                        evaluation.approved_passes,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                if evaluation.pending_leases == 0:
                    # Quorum not yet covered and nobody leased: wake more verifiers.
                    wake_targets = ["verifier"]
            elif evaluation.outcome in ("done", "weighted_vote_done"):
                resolution = "weighted_vote" if evaluation.outcome == "weighted_vote_done" else "normal"
                vote_summary["awaiting_coordinator_intervention"] = False
                vote_summary["awaiting_tie_break"] = False
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='done', current_verify_score=?, completed_verify_passes=?,
                        resolution_mode=?, vote_summary_json=?, lease_expires_at=NULL,
                        review_lease_expires_at=NULL, updated_at=?
                    WHERE id=?
                    """,
                    (
                        evaluation.approve_weight,
                        evaluation.approved_passes,
                        resolution,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND review_round=? AND verdict='leased'",
                    (task_id, review_round),
                )
                if prev_owner:
                    conn.execute(
                        "UPDATE nodes SET tasks_completed = tasks_completed + 1 WHERE id=?",
                        (prev_owner,),
                    )
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=None,
                    kind="handoff",
                    content=(
                        f"@coordinator Task {task_id} ({row['title']}) verified done "
                        f"(quorum {evaluation.approve_weight}/{int(row['required_verify_score'])} pts, "
                        f"{evaluation.approved_passes} pass(es), round {review_round}"
                        f"{', weighted vote' if resolution == 'weighted_vote' else ''}). "
                        f"Ready to merge/advance wave."
                    ),
                )
                self._advance_goal_wave_if_ready(conn, row["goal_id"])
                wake_targets = ["coordinator", "coder"]
            elif evaluation.outcome == "retry_coder":
                vote_summary["awaiting_coordinator_intervention"] = False
                vote_summary["awaiting_tie_break"] = False
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='pending', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=0, completed_verify_passes=0,
                        review_round=?, coder_reject_cycles=?, feedback=?,
                        vote_summary_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        review_round + 1,
                        int(row["coder_reject_cycles"]) + 1,
                        feedback,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                target = f"@{prev_owner} " if prev_owner else ""
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=prev_owner,
                    kind="feedback",
                    content=(
                        f"{target}Task {task_id} ({row['title']}) needs fixes "
                        f"(reject cycle {int(row['coder_reject_cycles']) + 1}/3, round {review_round}). "
                        f"Consolidated verifier feedback:\n{feedback or 'Verification rejected.'}"
                    ),
                )
                wake_targets = [prev_owner] if prev_owner else ["coder"]
            elif evaluation.outcome == "escalate_coordinator":
                vote_summary["awaiting_coordinator_intervention"] = True
                vote_summary["awaiting_tie_break"] = False
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='failed', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=?, completed_verify_passes=?,
                        review_round=?, coordinator_interventions=?, feedback=?,
                        vote_summary_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        evaluation.approve_weight,
                        evaluation.approved_passes,
                        review_round + 1,
                        int(row["coordinator_interventions"]) + 1,
                        feedback,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=None,
                    kind="feedback",
                    content=(
                        f"@coordinator Escalation for task {task_id} ({row['title']}): "
                        f"3 coder reject cycles exhausted, coordinator intervention "
                        f"{int(row['coordinator_interventions']) + 1}/2 requested. "
                        f"Previous coder: @{prev_owner}. Consolidated feedback:\n"
                        f"{feedback or 'Verification rejected.'}"
                    ),
                )
                wake_targets = ["coordinator"]
            elif evaluation.outcome == "tie_break_coordinator":
                vote_summary["awaiting_tie_break"] = True
                vote_summary["awaiting_coordinator_intervention"] = False
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='failed', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=?, completed_verify_passes=?,
                        feedback=?, vote_summary_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        evaluation.approve_weight,
                        evaluation.approved_passes,
                        feedback,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=None,
                    kind="feedback",
                    content=(
                        f"@coordinator Exact weighted-vote tie for task {task_id} "
                        f"({row['title']}): approve {evaluation.approve_weight} vs "
                        f"reject {evaluation.reject_weight}. Single binding tie-break "
                        f"required (done or failed, no further review rounds)."
                    ),
                )
                wake_targets = ["coordinator"]
            elif evaluation.outcome == "weighted_vote_failed":
                vote_summary["awaiting_coordinator_intervention"] = False
                vote_summary["awaiting_tie_break"] = False
                conn.execute(
                    """
                    UPDATE tasks
                    SET status='failed', assigned_to=NULL, reviewer_id=NULL,
                        lease_expires_at=NULL, review_lease_expires_at=NULL,
                        current_verify_score=?, completed_verify_passes=?,
                        attempt_count=?, resolution_mode='weighted_vote',
                        feedback=?, vote_summary_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        evaluation.approve_weight,
                        evaluation.approved_passes,
                        int(row["max_retries"]),
                        feedback,
                        json.dumps(vote_summary),
                        now,
                        task_id,
                    ),
                )
                if prev_owner:
                    conn.execute(
                        "UPDATE nodes SET tasks_failed = tasks_failed + 1 WHERE id=?",
                        (prev_owner,),
                    )
                reason = (
                    "Hard Objective Gate failed (syntax/tests)"
                    if evaluation.hard_gate_failed
                    else f"final weighted vote rejected ({evaluation.approve_weight} vs {evaluation.reject_weight})"
                )
                target = f"@{prev_owner} " if prev_owner else ""
                self._insert_message(
                    conn,
                    sender_id=req.verifier_id,
                    recipient_id=prev_owner,
                    kind="feedback",
                    content=(
                        f"@coordinator {target}Task {task_id} ({row['title']}) terminally "
                        f"failed: {reason}. No further review rounds."
                    ),
                )
                wake_targets = ["coordinator"] + ([prev_owner] if prev_owner else [])
            else:  # pragma: no cover - defensive
                wake_targets = []

            # Sleeping status for actors with no remaining active slots
            for actor in {a for a in (prev_owner, req.verifier_id) if a}:
                if self._count_active_slots(conn, actor) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, actor),
                    )

            updated_row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            task_after = self._row_to_task(updated_row, conn)
            verif_row = conn.execute(
                "SELECT * FROM task_verifications WHERE id=?", (verif_id,)
            ).fetchone()
            return {
                "task": task_after,
                "verification": self._row_to_verification(verif_row),
                "evaluation": asdict(evaluation),
                "wake_targets": wake_targets,
            }

    def resolve_tie_break(
        self,
        task_id: str,
        verdict: str,
        coordinator_id: str,
        notes: str | None = None,
    ) -> TaskRecord | None:
        if verdict not in ("done", "failed"):
            raise ValueError(f"Invalid tie-break verdict '{verdict}'.")
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            vote_summary: dict[str, Any] = {}
            if row["vote_summary_json"]:
                try:
                    parsed = json.loads(row["vote_summary_json"])
                    if isinstance(parsed, dict):
                        vote_summary = parsed
                except (ValueError, TypeError):
                    vote_summary = {}
            if not vote_summary.get("awaiting_tie_break"):
                raise ValueError(f"Task '{task_id}' is not awaiting a coordinator tie-break.")
            previous_coder = vote_summary.get("previous_coder") or row["assigned_to"]
            vote_summary["awaiting_tie_break"] = False
            vote_summary["final_decision"] = f"{verdict}_coordinator_tie_break"
            vote_summary["tie_break_by"] = coordinator_id
            if notes:
                vote_summary["tie_break_notes"] = notes
            conn.execute(
                """
                UPDATE tasks
                SET status=?, resolution_mode='coordinator_override',
                    assigned_to=NULL, reviewer_id=NULL, lease_expires_at=NULL,
                    review_lease_expires_at=NULL, feedback=COALESCE(?, feedback),
                    vote_summary_json=?, updated_at=?
                WHERE id=?
                """,
                (verdict, notes, json.dumps(vote_summary), now, task_id),
            )
            if previous_coder:
                if verdict == "done":
                    conn.execute(
                        "UPDATE nodes SET tasks_completed = tasks_completed + 1 WHERE id=?",
                        (previous_coder,),
                    )
                else:
                    conn.execute(
                        "UPDATE nodes SET tasks_failed = tasks_failed + 1 WHERE id=?",
                        (previous_coder,),
                    )
            target = f"@{previous_coder} " if previous_coder else ""
            self._insert_message(
                conn,
                sender_id=coordinator_id,
                recipient_id=previous_coder,
                kind="handoff",
                content=(
                    f"@coordinator {target}Tie-break resolved for task {task_id} "
                    f"({row['title']}): {verdict} (coordinator_override)."
                    + (f" Notes: {notes}" if notes else "")
                ),
            )
            if verdict == "done":
                self._advance_goal_wave_if_ready(conn, row["goal_id"])
            updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(updated, conn)


    def _advance_goal_wave_if_ready(self, conn: sqlite3.Connection, goal_id: str) -> None:
        now = iso_now()
        goal = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
        if not goal or goal["status"] != "active":
            return
        rows = conn.execute("SELECT wave, status FROM tasks WHERE goal_id=?", (goal_id,)).fetchall()
        if not rows:
            return
        incomplete_waves = sorted({int(r["wave"]) for r in rows if r["status"] != "done"})
        if not incomplete_waves:
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"@coordinator All queued tasks for goal {goal_id} are done. Plan next wave or complete the goal.",
            )
            return
        next_wave = incomplete_waves[0]
        if next_wave != int(goal["current_wave"]):
            conn.execute(
                "UPDATE goals SET current_wave=?, updated_at=? WHERE id=?",
                (next_wave, now, goal_id),
            )
            self._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=f"Goal {goal_id} advanced to Wave {next_wave}.",
            )

    # ---------- Leases ----------

    def reclaim_expired_leases(self, conn: sqlite3.Connection | None = None) -> list[str]:
        now_dt = utc_now()
        now = now_dt.isoformat()
        if conn is None:
            with self.transaction() as wconn:
                return self.reclaim_expired_leases(wconn)

        rows = conn.execute(
            """
            SELECT id, assigned_to, title, lease_expires_at FROM tasks
            WHERE status IN ('assigned', 'in_progress')
              AND lease_expires_at IS NOT NULL
            """
        ).fetchall()
        reclaimed: list[str] = []
        for r in rows:
            if parse_iso(r["lease_expires_at"]) < now_dt:
                tid = r["id"]
                owner = r["assigned_to"]
                conn.execute(
                    "UPDATE tasks SET status='pending', assigned_to=NULL, lease_expires_at=NULL, updated_at=? WHERE id=?",
                    (now, tid),
                )
                reclaimed.append(tid)
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=None,
                    kind="system",
                    content=f"Lease expired for task {tid} ({r['title']}) previously held by @{owner}; returned to pending queue.",
                )

        # Release expired parallel verification leases (straggler protection)
        expired_verifs = conn.execute(
            """
            SELECT tv.id AS vid, tv.task_id AS task_id
            FROM task_verifications tv
            JOIN tasks t ON t.id = tv.task_id
            WHERE tv.verdict='leased' AND tv.review_round = t.review_round
              AND tv.lease_expires_at IS NOT NULL
            """
        ).fetchall()
        touched_review: set[str] = set()
        for ev in expired_verifs:
            lease_row = conn.execute(
                "SELECT lease_expires_at FROM task_verifications WHERE id=?", (ev["vid"],)
            ).fetchone()
            if lease_row and lease_row["lease_expires_at"] and parse_iso(lease_row["lease_expires_at"]) < now_dt:
                conn.execute("DELETE FROM task_verifications WHERE id=?", (ev["vid"],))
                touched_review.add(ev["task_id"])

        # Also release expired legacy review locks so another verifier can pick them up;
        # expiring the legacy lock also expires that reviewer's leased verification row.
        rev_rows = conn.execute(
            """
            SELECT id, reviewer_id, review_lease_expires_at, review_round FROM tasks
            WHERE status='review'
              AND reviewer_id IS NOT NULL
              AND review_lease_expires_at IS NOT NULL
            """
        ).fetchall()
        for rr in rev_rows:
            if parse_iso(rr["review_lease_expires_at"]) < now_dt:
                conn.execute(
                    "DELETE FROM task_verifications WHERE task_id=? AND review_round=? AND verifier_id=? AND verdict='leased'",
                    (rr["id"], int(rr["review_round"]), rr["reviewer_id"]),
                )
                touched_review.add(rr["id"])
        for tid in touched_review:
            self._refresh_task_reviewer(conn, tid, now)
        return reclaimed

    # ---------- Bundles ----------

    def record_bundle(
        self,
        bundle_id: str,
        agent_id: str,
        task_ids: list[str],
        summary: str,
        branch_name: str | None,
        pushed: bool,
        syntax_ok: bool,
        syntax_errors: list[str],
        files_payload: list[dict[str, Any]],
        test_command: str | None,
        test_output: str | None,
        board_message: str | None,
    ) -> BundleRecord:
        now = iso_now()
        with self.transaction() as conn:
            self._mark_agent_deliveries_acked(conn, agent_id)
            conn.execute(
                """
                INSERT INTO bundles(
                    id, agent_id, task_ids_json, summary, branch_name, pushed,
                    syntax_ok, syntax_errors_json, file_count, files_json,
                    test_command, test_output, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bundle_id,
                    agent_id,
                    json.dumps(task_ids),
                    summary,
                    branch_name,
                    1 if pushed else 0,
                    1 if syntax_ok else 0,
                    json.dumps(syntax_errors),
                    len(files_payload),
                    json.dumps(files_payload),
                    test_command,
                    test_output,
                    now,
                ),
            )

            next_status = "review" if syntax_ok else "failed"
            feedback = None if syntax_ok else f"Syntax check failed: {'; '.join(syntax_errors)}"
            for tid in task_ids:
                if syntax_ok:
                    conn.execute(
                        "DELETE FROM task_verifications WHERE task_id=? AND verdict='leased'",
                        (tid,),
                    )
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status=?, branch_name=?, result_summary=?, feedback=?,
                            lease_expires_at=NULL, reviewer_id=NULL, review_lease_expires_at=NULL,
                            current_verify_score=0, completed_verify_passes=0, updated_at=?
                        WHERE id=?
                        """,
                        (next_status, branch_name, summary, feedback, now, tid),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status=?, branch_name=?, result_summary=?, feedback=?,
                            lease_expires_at=NULL, updated_at=?
                        WHERE id=?
                        """,
                        (next_status, branch_name, summary, feedback, now, tid),
                    )

            if not syntax_ok:
                conn.execute(
                    "UPDATE nodes SET tasks_failed = tasks_failed + ? WHERE id=?",
                    (len(task_ids), agent_id),
                )

            if self._count_active_slots(conn, agent_id) == 0:
                conn.execute(
                    "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=?",
                    (now, agent_id),
                )

            if board_message:
                self._insert_message(
                    conn,
                    sender_id=agent_id,
                    recipient_id=None,
                    kind="chat",
                    content=board_message,
                )

            if syntax_ok:
                mention_target = "@verifier" if self._healthy_verifier_count(conn) > 0 else "@coordinator @verifier"
                self._insert_message(
                    conn,
                    sender_id=agent_id,
                    recipient_id=None,
                    kind="system",
                    content=(
                        f"{mention_target} Bundle {bundle_id} submitted by @{agent_id} for {len(task_ids)} task(s) "
                        f"({len(files_payload)} files) on branch '{branch_name or 'bundle-only'}': {summary}"
                    ),
                )
            else:
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=agent_id,
                    kind="feedback",
                    content=f"@{agent_id} Bundle {bundle_id} rejected by syntax check: {'; '.join(syntax_errors)}",
                )

            row = conn.execute("SELECT * FROM bundles WHERE id=?", (bundle_id,)).fetchone()
            return self._row_to_bundle(row)

    def list_bundles(self, limit: int = 50) -> list[BundleRecord]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM bundles ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_bundle(r) for r in rows]

    def get_bundle_detail(self, bundle_id: str) -> BundleDetailRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM bundles WHERE id=?", (bundle_id,)).fetchone()
            return self._row_to_bundle_detail(row) if row else None

    # ---------- Shared Blackboard Context ----------

    def set_context(self, key: str, value: str, updated_by: str = "coordinator") -> ContextEntryRecord:
        now = iso_now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO context_entries(key, value, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_by=excluded.updated_by,
                    updated_at=excluded.updated_at
                """,
                (key, value, updated_by, now),
            )
            row = conn.execute("SELECT * FROM context_entries WHERE key=?", (key,)).fetchone()
            return self._row_to_context(row)

    def get_context(self, key: str) -> ContextEntryRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM context_entries WHERE key=?", (key,)).fetchone()
            return self._row_to_context(row) if row else None

    def list_context(self, conn: sqlite3.Connection | None = None) -> list[ContextEntryRecord]:
        if conn is not None:
            rows = conn.execute("SELECT * FROM context_entries ORDER BY key ASC").fetchall()
            return [self._row_to_context(r) for r in rows]
        with self.read() as rconn:
            return self.list_context(rconn)

    def delete_context(self, key: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM context_entries WHERE key=?", (key,))
            return cur.rowcount > 0

    # ---------- Metrics ----------

    def get_metrics(self, repo_configured: bool) -> SwarmMetrics:
        with self.read() as conn:
            nodes = self.list_nodes(conn)
            tasks = [self._row_to_task(r, conn) for r in conn.execute("SELECT * FROM tasks").fetchall()]
            bundles_total_row = conn.execute("SELECT COUNT(*) AS cnt FROM bundles").fetchone()
            bundles_ok_row = conn.execute("SELECT COUNT(*) AS cnt FROM bundles WHERE syntax_ok=1").fetchone()
            ctx_row = conn.execute("SELECT COUNT(*) AS cnt FROM context_entries").fetchone()
            cinema_proj_row = conn.execute("SELECT COUNT(*) AS cnt FROM cinema_projects").fetchone()
            cinema_wait_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM cinema_shots WHERE phase='waiting_for_renderer' OR waiting_reason='waiting_for_renderer'"
            ).fetchone()
            policy = self.get_routing_policy(conn)
            sizing = self.get_swarm_sizing(conn)

            status_counts = Counter(n.status for n in nodes)
            role_counts = Counter(n.role for n in nodes)
            provider_counts = Counter(n.provider for n in nodes)
            task_status_counts = Counter(t.status for t in tasks)

            working_nodes = status_counts.get("working", 0)
            sleeping_nodes = status_counts.get("sleeping", 0)
            draining_nodes = status_counts.get("draining", 0)
            offline_nodes = status_counts.get("offline", 0)
            exhausted_nodes = status_counts.get("quota_exhausted", 0)
            online_nodes = working_nodes + sleeping_nodes + draining_nodes

            return SwarmMetrics(
                total_nodes=len(nodes),
                online_nodes=online_nodes,
                working_nodes=working_nodes,
                sleeping_nodes=sleeping_nodes,
                draining_nodes=draining_nodes,
                offline_nodes=offline_nodes,
                exhausted_nodes=exhausted_nodes,
                by_role=dict(role_counts),
                by_provider=dict(provider_counts),
                tasks_total=len(tasks),
                tasks_by_status=dict(task_status_counts),
                bundles_total=int(bundles_total_row["cnt"]) if bundles_total_row else 0,
                bundles_syntax_ok=int(bundles_ok_row["cnt"]) if bundles_ok_row else 0,
                context_entries=int(ctx_row["cnt"]) if ctx_row else 0,
                repo_configured=repo_configured,
                routing_policy=policy,
                collaboration_mode=sizing.collaboration_mode,
                online_verifier_pool_score=sizing.online_verifier_pool_score,
                pending_verify_demand=sizing.pending_verify_demand,
                cinema_projects_total=int(cinema_proj_row["cnt"]) if cinema_proj_row else 0,
                cinema_shots_waiting_renderer=int(cinema_wait_row["cnt"]) if cinema_wait_row else 0,
            )

    # ---------- Messages & Board ----------

    def _insert_message(
        self,
        conn: sqlite3.Connection,
        sender_id: str,
        recipient_id: str | None,
        kind: str,
        content: str,
    ) -> BoardMessageRecord:
        mid = short_id("msg")
        now = iso_now()
        mentions = extract_mentions(content)
        if recipient_id and recipient_id not in mentions:
            mentions.append(recipient_id)
        conn.execute(
            """
            INSERT INTO messages(id, sender_id, recipient_id, mentions_json, kind, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, sender_id, recipient_id, json.dumps(mentions), kind, content, now),
        )
        row = conn.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
        return self._row_to_message(row)

    def post_message(
        self,
        sender_id: str,
        content: str,
        recipient_id: str | None = None,
        kind: str = "chat",
    ) -> BoardMessageRecord:
        with self.transaction() as conn:
            self._mark_agent_deliveries_acked(conn, sender_id)
            return self._insert_message(conn, sender_id, recipient_id, kind, content)

    def list_messages(self, limit: int = 100) -> list[BoardMessageRecord]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY seq DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_message(r) for r in reversed(rows)]

    def get_unread_targeted_messages(
        self,
        conn: sqlite3.Connection,
        node_row: sqlite3.Row,
        mark_read: bool = False,
    ) -> list[BoardMessageRecord]:
        node_id = node_row["id"]
        role = node_row["role"]
        last_seq = int(node_row["last_read_msg_seq"])
        rows = conn.execute(
            "SELECT * FROM messages WHERE seq > ? ORDER BY seq ASC",
            (last_seq,),
        ).fetchall()
        matched: list[BoardMessageRecord] = []
        max_seq = last_seq
        for r in rows:
            max_seq = max(max_seq, int(r["seq"]))
            if r["sender_id"] == node_id:
                continue
            mentions = [m.lower() for m in json.loads(r["mentions_json"])]
            recipient = (r["recipient_id"] or "").lower()
            if (
                node_id.lower() in mentions
                or role.lower() in mentions
                or "all" in mentions
                or recipient == node_id.lower()
                or recipient == role.lower()
            ):
                matched.append(self._row_to_message(r))
        if mark_read and max_seq > last_seq:
            conn.execute(
                "UPDATE nodes SET last_read_msg_seq=? WHERE id=?",
                (max_seq, node_id),
            )
        return matched

    # ---------- Role Swap ----------

    def swap_roles(
        self,
        node_a: str,
        node_b: str | None = None,
        new_role: RoleType | None = None,
    ) -> list[NodeRecord]:
        now = iso_now()
        with self.transaction() as conn:
            row_a = conn.execute("SELECT * FROM nodes WHERE id=?", (node_a,)).fetchone()
            if not row_a:
                raise ValueError(f"Node '{node_a}' not found.")

            if node_b:
                row_b = conn.execute("SELECT * FROM nodes WHERE id=?", (node_b,)).fetchone()
                if not row_b:
                    raise ValueError(f"Node '{node_b}' not found.")
                role_a = row_a["role"]
                role_b = row_b["role"]
                conn.execute(
                    "UPDATE nodes SET role=?, role_changed_unread=1, last_seen=? WHERE id=?",
                    (role_b, now, node_a),
                )
                conn.execute(
                    "UPDATE nodes SET role=?, role_changed_unread=1, last_seen=? WHERE id=?",
                    (role_a, now, node_b),
                )
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=None,
                    kind="handoff",
                    content=f"Role swap: @{node_a} is now {role_b}; @{node_b} is now {role_a}.",
                )
            elif new_role:
                old_role = row_a["role"]
                if new_role == "coordinator":
                    prev_coords = conn.execute(
                        "SELECT id FROM nodes WHERE role='coordinator' AND id != ?",
                        (node_a,),
                    ).fetchall()
                    for pc in prev_coords:
                        conn.execute(
                            "UPDATE nodes SET role='coder', role_changed_unread=1 WHERE id=?",
                            (pc["id"],),
                        )
                conn.execute(
                    "UPDATE nodes SET role=?, role_changed_unread=1, last_seen=? WHERE id=?",
                    (new_role, now, node_a),
                )
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=node_a,
                    kind="handoff",
                    content=f"Role updated: @{node_a} changed from {old_role} to {new_role}.",
                )
            else:
                raise ValueError("Provide either 'node_b' or 'new_role'.")
            return self.list_nodes(conn)
