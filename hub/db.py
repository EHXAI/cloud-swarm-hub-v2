"""SQLite WAL persistence layer with atomic transactions, file locks, leases, and @mention cursors."""

from __future__ import annotations

import fnmatch
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from hub.models import (
    BoardMessageRecord,
    BundleRecord,
    GoalRecord,
    NodeRecord,
    NodeRegisterRequest,
    RoleType,
    RoutingPolicy,
    TaskCreateItem,
    TaskRecord,
    TransportMode,
)

MENTION_RE = re.compile(r"@([a-zA-Z0-9][a-zA-Z0-9._-]*)")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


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
    status TEXT NOT NULL,
    owned_paths_json TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    preferred_provider TEXT,
    acceptance_criteria TEXT,
    assigned_to TEXT,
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

CREATE INDEX IF NOT EXISTS idx_tasks_goal_status ON tasks(goal_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_assigned ON tasks(assigned_to, status);
CREATE INDEX IF NOT EXISTS idx_messages_seq ON messages(seq);
"""


class SwarmDB:
    """Thread-safe SQLite WAL database for Cloud Swarm Hub."""

    def __init__(self, db_path: Path, default_policy: RoutingPolicy = "save_ag", lease_seconds: int = 1200) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lease_seconds = lease_seconds
        self._lock = threading.RLock()
        self._init_db(default_policy)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _init_db(self, default_policy: RoutingPolicy) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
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
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM tasks WHERE assigned_to=? AND status IN ('assigned', 'in_progress')",
            (node_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def _row_to_node(self, conn: sqlite3.Connection, row: sqlite3.Row) -> NodeRecord:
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
        return TaskRecord(
            id=row["id"],
            goal_id=row["goal_id"],
            title=row["title"],
            description=row["description"],
            difficulty=row["difficulty"],
            kind=row["kind"],
            wave=int(row["wave"]),
            status=row["status"],
            owned_paths=json.loads(row["owned_paths_json"]),
            depends_on=json.loads(row["depends_on_json"]),
            preferred_provider=row["preferred_provider"],
            acceptance_criteria=row["acceptance_criteria"],
            assigned_to=row["assigned_to"],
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

    # ---------- Auto-Roster & Nodes ----------

    def _choose_auto_role(self, conn: sqlite3.Connection, provider: str, existing_id: str) -> RoleType:
        if provider == "muse":
            return "coder"
        rows = conn.execute(
            "SELECT id, role FROM nodes WHERE id != ? AND status NOT IN ('quota_exhausted', 'offline')",
            (existing_id,),
        ).fetchall()
        active_roles = {r["role"] for r in rows}
        if "coordinator" not in active_roles:
            return "coordinator"
        if "coder" not in active_roles:
            return "coder"
        if "verifier" not in active_roles:
            return "verifier"
        return "coder"

    def register_node(self, req: NodeRegisterRequest) -> NodeRecord:
        now = iso_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM nodes WHERE id=?", (req.id,)).fetchone()
            transport: TransportMode = req.transport or ("bundle" if req.provider == "muse" else "git_branch")
            if req.role == "auto":
                if existing and existing["status"] not in ("quota_exhausted", "offline"):
                    assigned_role: RoleType = existing["role"]
                else:
                    assigned_role = self._choose_auto_role(conn, req.provider, req.id)
            else:
                assigned_role = req.role

            max_slots = req.max_slots
            if req.provider == "muse" and max_slots == 1 and existing is None:
                max_slots = 4

            name = req.name or req.id
            caps_json = json.dumps(req.capabilities)
            if existing:
                role_changed = 1 if existing["role"] != assigned_role else int(existing["role_changed_unread"])
                conn.execute(
                    """
                    UPDATE nodes
                    SET name=?, provider=?, tier=?, role=?, transport=?, status='sleeping',
                        max_slots=?, capabilities_json=?, last_seen=?, role_changed_unread=?
                    WHERE id=?
                    """,
                    (name, req.provider, req.tier, assigned_role, transport, max_slots, caps_json, now, role_changed, req.id),
                )
            else:
                max_seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM messages").fetchone()
                max_seq = int(max_seq_row["s"]) if max_seq_row else 0
                conn.execute(
                    """
                    INSERT INTO nodes(
                        id, name, provider, tier, role, transport, status, max_slots,
                        capabilities_json, last_seen, created_at, role_changed_unread, last_read_msg_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, 'sleeping', ?, ?, ?, ?, 0, ?)
                    """,
                    (req.id, name, req.provider, req.tier, assigned_role, transport, max_slots, caps_json, now, now, max_seq),
                )
                self._insert_message(
                    conn,
                    sender_id="hub",
                    recipient_id=None,
                    kind="system",
                    content=f"Node @{req.id} ({req.provider}/{req.tier}, {transport}) joined roster as {assigned_role}.",
                )
            row = conn.execute("SELECT * FROM nodes WHERE id=?", (req.id,)).fetchone()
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
            updated = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return self._row_to_node(conn, updated)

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

    def create_tasks_bulk(self, goal_id: str, created_by: str, items: list[TaskCreateItem]) -> list[TaskRecord]:
        now = iso_now()
        created: list[TaskRecord] = []
        with self.transaction() as conn:
            goal = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
            if not goal:
                raise ValueError(f"Goal '{goal_id}' not found.")
            min_wave = min(item.wave for item in items)
            for item in items:
                tid = short_id("task")
                norm_paths = [normalize_rel_path(p) for p in item.owned_paths if normalize_rel_path(p)]
                conn.execute(
                    """
                    INSERT INTO tasks(
                        id, goal_id, title, description, difficulty, kind, wave, status,
                        owned_paths_json, depends_on_json, preferred_provider, acceptance_criteria,
                        assigned_to, branch_name, result_summary, feedback, lease_expires_at,
                        created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, ?, ?, ?)
                    """,
                    (
                        tid,
                        goal_id,
                        item.title,
                        item.description,
                        item.difficulty,
                        item.kind,
                        item.wave,
                        json.dumps(norm_paths),
                        json.dumps(item.depends_on),
                        item.preferred_provider,
                        item.acceptance_criteria,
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
        query += " ORDER BY wave ASC, created_at ASC"
        with self.read() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    def update_task(
        self,
        task_id: str,
        status: str | None = None,
        branch_name: str | None = None,
        result_summary: str | None = None,
        feedback: str | None = None,
        assigned_to: str | None = None,
    ) -> TaskRecord | None:
        now = iso_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            new_status = status if status is not None else row["status"]
            new_branch = branch_name if branch_name is not None else row["branch_name"]
            new_summary = result_summary if result_summary is not None else row["result_summary"]
            new_feedback = feedback if feedback is not None else row["feedback"]
            new_assigned = assigned_to if assigned_to is not None else row["assigned_to"]
            new_lease = row["lease_expires_at"]
            if new_status in ("review", "done", "failed", "pending"):
                new_lease = None
                if new_status == "pending":
                    new_assigned = None

            conn.execute(
                """
                UPDATE tasks
                SET status=?, branch_name=?, result_summary=?, feedback=?,
                    assigned_to=?, lease_expires_at=?, updated_at=?
                WHERE id=?
                """,
                (new_status, new_branch, new_summary, new_feedback, new_assigned, new_lease, now, task_id),
            )

            # Update agent status to sleeping if they have no more active assigned tasks
            prev_owner = row["assigned_to"]
            if prev_owner and new_status in ("review", "done", "failed", "pending"):
                if self._count_active_slots(conn, prev_owner) == 0:
                    conn.execute(
                        "UPDATE nodes SET status='sleeping', last_seen=? WHERE id=? AND status='working'",
                        (now, prev_owner),
                    )

            # Notify verifier or assignee automatically
            if new_status == "review":
                self._insert_message(
                    conn,
                    sender_id=prev_owner or "hub",
                    recipient_id=None,
                    kind="system",
                    content=f"@verifier Task {task_id} ({row['title']}) ready for verification on branch '{new_branch or 'unspecified'}'.",
                )
            elif new_status == "failed" and new_feedback:
                target = f"@{prev_owner} " if prev_owner else "@coordinator "
                self._insert_message(
                    conn,
                    sender_id="verifier",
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
        now = iso_now()
        if conn is None:
            with self.transaction() as wconn:
                return self.reclaim_expired_leases(wconn)

        rows = conn.execute(
            """
            SELECT id, assigned_to, title FROM tasks
            WHERE status IN ('assigned', 'in_progress')
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at < ?
            """,
            (now,),
        ).fetchall()
        reclaimed: list[str] = []
        for r in rows:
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
                self._insert_message(
                    conn,
                    sender_id=agent_id,
                    recipient_id=None,
                    kind="system",
                    content=(
                        f"@verifier Bundle {bundle_id} submitted by @{agent_id} for {len(task_ids)} task(s) "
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
                    # Demote previous coordinator to coder so only one coordinator leads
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
