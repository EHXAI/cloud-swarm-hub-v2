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
    ContextEntryRecord,
    GoalRecord,
    NodeRecord,
    NodeRegisterRequest,
    NodeStatus,
    RoleType,
    RoutingPolicy,
    SwarmMetrics,
    TaskCreateItem,
    TaskRecord,
    TransportMode,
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
    branch_name TEXT,
    result_summary TEXT,
    feedback TEXT,
    lease_expires_at TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(id)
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

CREATE INDEX IF NOT EXISTS idx_tasks_goal_status ON tasks(goal_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_assigned ON tasks(assigned_to, status);
CREATE INDEX IF NOT EXISTS idx_messages_seq ON messages(seq);
"""

NODE_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("tasks_completed", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks_failed", "INTEGER NOT NULL DEFAULT 0"),
    ("last_error", "TEXT"),
    ("unacked_delivery_id", "TEXT"),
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
                self._ensure_columns(conn, "tasks", TASK_MIGRATION_COLUMNS)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_reviewer ON tasks(reviewer_id, status)")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_deliveries_agent_acked ON deliveries(agent_id, acked, expires_at)"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES ('routing_policy', ?)",
                    (default_policy,),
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
        return len(active_ids)

    def _row_to_node(self, conn: sqlite3.Connection, row: sqlite3.Row) -> NodeRecord:
        keys = row.keys()
        tags_raw = row["tags_json"] if "tags_json" in keys and row["tags_json"] else "[]"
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
            tasks_completed=int(row["tasks_completed"]) if "tasks_completed" in keys else 0,
            tasks_failed=int(row["tasks_failed"]) if "tasks_failed" in keys else 0,
            last_error=row["last_error"] if "last_error" in keys else None,
            unacked_delivery_id=row["unacked_delivery_id"] if "unacked_delivery_id" in keys else None,
            last_seen=row["last_seen"],
            created_at=row["created_at"],
        )

    def _row_to_goal(self, row: sqlite3.Row) -> GoalRecord:
        return GoalRecord(
            id=row["id"],
            title=row["title"],
            description=row["description"],
            repo_url=row["repo_url"],
            status=row["status"],
            current_wave=int(row["current_wave"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_task(self, row: sqlite3.Row) -> TaskRecord:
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
            branch_name=row["branch_name"],
            result_summary=row["result_summary"],
            feedback=row["feedback"],
            lease_expires_at=row["lease_expires_at"],
            created_by=row["created_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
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
            "SELECT id FROM tasks WHERE assigned_to=? AND status IN ('assigned', 'in_progress')",
            (node_id,),
        ).fetchall()
        released_ids = [r["id"] for r in held]
        for tid in released_ids:
            conn.execute(
                "UPDATE tasks SET status='pending', assigned_to=NULL, lease_expires_at=NULL, updated_at=? WHERE id=?",
                (now, tid),
            )
        conn.execute(
            "UPDATE tasks SET reviewer_id=NULL, review_lease_expires_at=NULL, updated_at=? "
            "WHERE reviewer_id=? AND status='review'",
            (now, node_id),
        )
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
                """
                UPDATE tasks
                SET reviewer_id=NULL, review_lease_expires_at=NULL, updated_at=?
                WHERE id=? AND status='review' AND reviewer_id=?
                """,
                (now, rtid, agent_id),
            )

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
        if provider == "muse":
            return "coder"
        rows = conn.execute(
            "SELECT id, role FROM nodes WHERE id != ? AND status NOT IN ('quota_exhausted', 'offline')",
            (existing_id,),
        ).fetchall()
        coord_count = sum(1 for r in rows if r["role"] == "coordinator")
        if coord_count == 0:
            return "coordinator"
        coder_count = sum(1 for r in rows if r["role"] == "coder")
        if coder_count == 0:
            return "coder"
        verifier_count = sum(1 for r in rows if r["role"] == "verifier")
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
                        max_slots=?, capabilities_json=?, tags_json=?, last_error=NULL,
                        last_seen=?, role_changed_unread=?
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
                        capabilities_json, tags_json, last_seen, created_at,
                        role_changed_unread, last_read_msg_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, 'sleeping', ?, ?, ?, ?, ?, 0, ?)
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

    def create_goal(self, title: str, description: str, repo_url: str | None = None) -> GoalRecord:
        gid = short_id("goal")
        now = iso_now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO goals(id, title, description, repo_url, status, current_wave, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', 0, ?, ?)
                """,
                (gid, title, description, repo_url, now, now),
            )
            self._insert_message(
                conn,
                sender_id="user",
                recipient_id=None,
                kind="system",
                content=f"@coordinator New goal created ({gid}): {title}",
            )
            row = conn.execute("SELECT * FROM goals WHERE id=?", (gid,)).fetchone()
            return self._row_to_goal(row)

    def list_goals(self) -> list[GoalRecord]:
        with self.read() as conn:
            rows = conn.execute("SELECT * FROM goals ORDER BY created_at DESC").fetchall()
            return [self._row_to_goal(r) for r in rows]

    def get_active_goal(self, conn: sqlite3.Connection | None = None) -> GoalRecord | None:
        if conn is not None:
            row = conn.execute(
                "SELECT * FROM goals WHERE status='active' ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return self._row_to_goal(row) if row else None
        with self.read() as rconn:
            return self.get_active_goal(rconn)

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
            dep_graph: dict[str, list[str]] = {
                r["id"]: json.loads(r["depends_on_json"]) for r in existing_rows
            }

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
                conn.execute(
                    """
                    INSERT INTO tasks(
                        id, goal_id, title, description, difficulty, kind, wave, priority, status,
                        owned_paths_json, depends_on_json, preferred_provider, required_capabilities_json,
                        acceptance_criteria, test_command, context_files_json, attempt_count, max_retries,
                        assigned_to, reviewer_id, review_lease_expires_at,
                        branch_name, result_summary, feedback, lease_expires_at,
                        created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, ?)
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
                        created_by,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
                created.append(self._row_to_task(row))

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
            return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    def delete_task(self, task_id: str) -> bool:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return False
            prev_owner = row["assigned_to"]
            prev_reviewer = row["reviewer_id"]
            goal_id = row["goal_id"]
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
    ) -> TaskRecord | None:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            prev_status = row["status"]
            prev_owner = row["assigned_to"]
            prev_reviewer = row["reviewer_id"]
            new_status = status if status is not None else prev_status
            new_branch = branch_name if branch_name is not None else row["branch_name"]
            new_summary = result_summary if result_summary is not None else row["result_summary"]
            new_feedback = feedback if feedback is not None else row["feedback"]
            new_assigned = assigned_to if assigned_to is not None else prev_owner
            new_reviewer = reviewer_id if reviewer_id is not None else prev_reviewer
            new_lease = row["lease_expires_at"]
            new_review_lease = row["review_lease_expires_at"]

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
                    assigned_to=?, reviewer_id=?, lease_expires_at=?, review_lease_expires_at=?, updated_at=?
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
                    now,
                    task_id,
                ),
            )

            # Implicitly ack deliveries for the acting agent
            if new_status in ("in_progress", "review") and (new_assigned or prev_owner):
                self._mark_agent_deliveries_acked(conn, new_assigned or prev_owner)
            elif new_status in ("done", "failed") and (new_reviewer or prev_reviewer):
                self._mark_agent_deliveries_acked(conn, new_reviewer or prev_reviewer)

            # Track per-node completion/failure counters on status transitions
            stat_owner = new_assigned or prev_owner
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

            # Update agent status to sleeping if they have no more active assigned/review tasks
            for actor in {a for a in (prev_owner, prev_reviewer) if a}:
                if new_status in ("review", "done", "failed", "pending"):
                    if self._count_active_slots(conn, actor) == 0:
                        conn.execute(
                            "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                            (now, actor),
                        )

            # Notify verifier (or @coordinator fallback if 0 healthy verifiers) or assignee automatically
            if new_status == "review":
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
            elif new_status == "failed" and new_feedback:
                target = f"@{prev_owner} " if prev_owner else "@coordinator "
                self._insert_message(
                    conn,
                    sender_id=new_reviewer or "verifier",
                    recipient_id=prev_owner,
                    kind="feedback",
                    content=f"{target}Task {task_id} needs fixes: {new_feedback}",
                )
            elif new_status == "done":
                self._advance_goal_wave_if_ready(conn, row["goal_id"])

            updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(updated)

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

        # Also release expired review locks so another healthy verifier can pick them up
        rev_rows = conn.execute(
            """
            SELECT id, reviewer_id, review_lease_expires_at FROM tasks
            WHERE status='review'
              AND reviewer_id IS NOT NULL
              AND review_lease_expires_at IS NOT NULL
            """
        ).fetchall()
        for rr in rev_rows:
            if parse_iso(rr["review_lease_expires_at"]) < now_dt:
                conn.execute(
                    "UPDATE tasks SET reviewer_id=NULL, review_lease_expires_at=NULL, updated_at=? WHERE id=?",
                    (now, rr["id"]),
                )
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
            tasks = [self._row_to_task(r) for r in conn.execute("SELECT * FROM tasks").fetchall()]
            bundles_total_row = conn.execute("SELECT COUNT(*) AS cnt FROM bundles").fetchone()
            bundles_ok_row = conn.execute("SELECT COUNT(*) AS cnt FROM bundles WHERE syntax_ok=1").fetchone()
            ctx_row = conn.execute("SELECT COUNT(*) AS cnt FROM context_entries").fetchone()
            policy = self.get_routing_policy(conn)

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
