"""Smart coding router, file-lock scheduler, multi-verifier review locking, and Coordinator auto-failover logic."""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from typing import TYPE_CHECKING

from hub.db import (
    PROVIDER_COORD_RANK,
    TIER_RANK,
    SwarmDB,
    iso_now,
    parse_iso,
    paths_overlap,
    short_id,
    utc_now,
)
from hub.models import (
    OBSESSIVE_AUDIT_CHECKLIST,
    NextWorkResponse,
    NodeRecord,
    RoutingPolicy,
    SwarmSizingRecord,
    TaskRecord,
    TaskVerificationRecord,
)
from hub.quorum import build_mode_directive, redact_blind_verifications, select_parallel_verifiers

if TYPE_CHECKING:
    from hub.git_sync import GitSyncManager

DIFFICULTY_SCORE = {"high": 3, "medium": 2, "low": 1}


def _has_healthy_provider(nodes: list[NodeRecord], provider: str, role: str = "coder") -> bool:
    return any(
        n.provider == provider and n.role == role and n.status not in ("quota_exhausted", "offline", "draining")
        for n in nodes
    )


def _task_matches_policy(
    task: TaskRecord,
    node: NodeRecord,
    policy: RoutingPolicy,
    all_nodes: list[NodeRecord],
) -> tuple[bool, int]:
    """Return (eligible, priority_score) for assigning `task` to `node`."""
    if task.required_capabilities:
        node_caps = {c.strip().lower() for c in node.capabilities if c.strip()}
        req_caps = {c.strip().lower() for c in task.required_capabilities if c.strip()}
        if not req_caps.issubset(node_caps):
            return (False, 0)

    if task.preferred_provider and task.preferred_provider != node.provider:
        # Allow fallback only if no healthy coder of the preferred provider exists
        if _has_healthy_provider(all_nodes, task.preferred_provider, role="coder"):
            return (False, 0)

    has_muse_coder = _has_healthy_provider(all_nodes, "muse", role="coder")
    has_high_non_muse = any(
        n.provider != "muse"
        and n.role == "coder"
        and n.tier == "high"
        and n.status not in ("quota_exhausted", "offline", "draining")
        for n in all_nodes
    )

    base_score = DIFFICULTY_SCORE.get(task.difficulty, 2) * 10
    if task.preferred_provider == node.provider:
        base_score += 50

    if policy == "save_ag":
        # Muse takes the heavy bulk of coding (low, medium, AND feature/test/bugfix/refactor high tasks)
        # while Antigravity coders stay reserved for architecture or explicitly preferred high tasks.
        if node.provider == "muse":
            if task.kind == "architecture" and has_high_non_muse:
                return (False, 0)
            return (True, base_score + 20)
        # Non-Muse coders (Antigravity/Gemini/Claude)
        if not has_muse_coder:
            return (True, base_score)
        if task.kind == "architecture" or task.preferred_provider == node.provider:
            return (True, base_score + 30)
        if task.difficulty == "high":
            return (True, base_score + 10)
        return (False, 0)

    if policy == "balanced":
        if node.provider == "muse":
            if task.difficulty == "high" and task.kind == "architecture" and has_high_non_muse:
                return (False, 0)
            bonus = 25 if task.difficulty in ("low", "medium") else 5
            return (True, base_score + bonus)
        if task.difficulty == "low" and has_muse_coder:
            return (False, 0)
        bonus = 25 if task.difficulty == "high" else 10
        return (True, base_score + bonus)

    # all_hands: every healthy coder grabs the highest-priority non-overlapping coding task
    return (True, base_score)


def _deps_satisfied(task: TaskRecord, all_tasks_by_id: dict[str, TaskRecord]) -> bool:
    for dep_id in task.depends_on:
        dep = all_tasks_by_id.get(dep_id)
        if not dep or dep.status != "done":
            return False
    return True


def _locked_paths_for_other_agents(conn: sqlite3.Connection, agent_id: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT owned_paths_json FROM tasks
        WHERE status IN ('assigned', 'in_progress', 'review')
          AND (assigned_to IS NULL OR assigned_to != ?)
        """,
        (agent_id,),
    ).fetchall()
    locked: list[str] = []
    for r in rows:
        locked.extend(json.loads(r["owned_paths_json"]))
    return locked


def _to_task(db: SwarmDB, row: sqlite3.Row, conn: sqlite3.Connection) -> TaskRecord:
    """Hydrate a task row, passing conn so verifications/vote_summary are populated."""
    try:
        return db._row_to_task(row, conn)
    except TypeError:
        return db._row_to_task(row)  # type: ignore[call-arg]


def _collaboration_mode(db: SwarmDB, conn: sqlite3.Connection) -> str:
    getter = getattr(db, "get_collaboration_mode", None)
    if getter is None:
        return "swarm"
    try:
        return getter(conn)
    except TypeError:
        return getter()


def _swarm_sizing(
    db: SwarmDB,
    conn: sqlite3.Connection,
    mode: str,
    nodes: list[NodeRecord],
    tasks: list[TaskRecord],
) -> SwarmSizingRecord:
    getter = getattr(db, "get_swarm_sizing", None)
    if getter is not None:
        try:
            return getter(conn)
        except TypeError:
            return getter()
    from hub.quorum import compute_swarm_sizing

    return compute_swarm_sizing(mode, nodes, tasks)  # type: ignore[arg-type]


def _vote_flag(task: TaskRecord, key: str) -> bool:
    return bool(task.vote_summary and task.vote_summary.get(key))


def _current_round_verifications(
    db: SwarmDB, conn: sqlite3.Connection, task: TaskRecord, now_dt
) -> list[TaskVerificationRecord]:
    """Current-round verifications, dropping expired 'leased' rows (reclaim normally deletes them)."""
    rows = [v for v in task.verifications if v.review_round == task.review_round]
    if not rows:
        lister = getattr(db, "list_task_verifications", None)
        if lister is not None:
            try:
                rows = lister(task.id, task.review_round, conn)
            except TypeError:
                try:
                    rows = lister(task.id, task.review_round)
                except Exception:
                    rows = []
            except Exception:
                rows = []
    return [
        v
        for v in rows
        if not (
            v.verdict == "leased"
            and v.lease_expires_at
            and parse_iso(v.lease_expires_at) < now_dt
        )
    ]


def _has_verifications_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_verifications'"
    ).fetchone()
    return row is not None


def claim_next_work(
    db: SwarmDB,
    agent_id: str,
    mode: str = "auto",
    include_workspace: bool = False,
    git_sync: GitSyncManager | None = None,
    claim: bool = True,
) -> NextWorkResponse:
    """Atomically evaluate and optionally claim actionable work/messages for `agent_id`."""
    now_dt = utc_now()
    now = now_dt.isoformat()
    lease_until = (now_dt + timedelta(seconds=db.lease_seconds)).isoformat()

    with db.transaction() as conn:
        db.reclaim_unacked_deliveries(conn)
        db.reclaim_expired_leases(conn)
        db.reclaim_stale_nodes(conn, exclude_node_id=agent_id)

        node_row = conn.execute("SELECT * FROM nodes WHERE id=?", (agent_id,)).fetchone()
        if not node_row:
            raise ValueError(f"Node '{agent_id}' is not registered.")

        prev_last_read_msg_seq = int(node_row["last_read_msg_seq"])
        role_changed_was_unread = 1 if bool(node_row["role_changed_unread"]) else 0

        policy = db.get_routing_policy(conn)
        node = db._row_to_node(conn, node_row)
        all_nodes = db.list_nodes(conn)
        goal = db.get_active_goal(conn)
        context_dict = {c.key: c.value for c in db.list_context(conn)}
        collaboration_mode = _collaboration_mode(db, conn)
        mode_directive = build_mode_directive(collaboration_mode, node.role)  # type: ignore[arg-type]
        audit_checklist = list(OBSESSIVE_AUDIT_CHECKLIST) if collaboration_mode == "high_precision" else []

        if node.status == "quota_exhausted":
            return NextWorkResponse(
                agent_id=agent_id,
                role=node.role,
                routing_policy=policy,
                collaboration_mode=collaboration_mode,  # type: ignore[arg-type]
                mode_directive=mode_directive,
                audit_checklist=audit_checklist,
                swarm_sizing=_swarm_sizing(db, conn, collaboration_mode, all_nodes, []),
                actionable=False,
                reason="quota_exhausted",
                goal=goal,
                context=context_dict,
                roster=all_nodes,
            )

        role_changed = bool(node_row["role_changed_unread"])
        unread_msgs = db.get_unread_targeted_messages(conn, node_row, mark_read=claim)

        # Fetch all tasks for the active goal
        goal_tasks: list[TaskRecord] = []
        if goal:
            trows = conn.execute(
                "SELECT * FROM tasks WHERE goal_id=? ORDER BY wave ASC, priority DESC, created_at ASC",
                (goal.id,),
            ).fetchall()
            goal_tasks = [_to_task(db, r, conn) for r in trows]
        tasks_by_id = {t.id: t for t in goal_tasks}
        swarm_sizing = _swarm_sizing(db, conn, collaboration_mode, all_nodes, goal_tasks)

        claimed_tasks: list[TaskRecord] = []
        newly_claimed_tasks: list[TaskRecord] = []
        review_tasks: list[TaskRecord] = []
        newly_claimed_reviews: list[TaskRecord] = []
        reasons: list[str] = []

        if role_changed:
            reasons.append(f"role_changed:{node.role}")
            if claim:
                conn.execute("UPDATE nodes SET role_changed_unread=0 WHERE id=?", (agent_id,))

        if unread_msgs:
            reasons.append(f"messages:{len(unread_msgs)}")

        healthy_verifiers = [
            n
            for n in all_nodes
            if n.role == "verifier" and n.status not in ("quota_exhausted", "offline", "draining")
        ]

        # ---------- Role: Coordinator ----------
        if node.role == "coordinator":
            if goal and not goal_tasks:
                reasons.append("new_goal_needs_plan")
            elif goal and goal_tasks and all(t.status == "done" for t in goal_tasks):
                reasons.append("all_tasks_done_review_goal")
            failed_tasks = [t for t in goal_tasks if t.status == "failed"]
            if failed_tasks:
                reasons.append(f"failed_tasks:{len(failed_tasks)}")
                claimed_tasks = failed_tasks
            if node.status != "draining":
                # Small-pool anti-deadlock fallback: surface review tasks the
                # online verifier pool cannot cover on its own.
                pool_score = swarm_sizing.online_verifier_pool_score
                fallback_reviews = [
                    t
                    for t in goal_tasks
                    if t.status == "review"
                    and (
                        len(healthy_verifiers) == 0
                        or pool_score < t.required_verify_score
                        or (
                            collaboration_mode == "high_precision"
                            and len(healthy_verifiers) < t.min_verify_passes
                        )
                    )
                ]
                if fallback_reviews:
                    review_tasks.extend(fallback_reviews)
                    reasons.append(f"review_fallback:{len(fallback_reviews)}")
                # Exact weighted-vote ties need a binding coordinator decision.
                tie_break_tasks = [t for t in goal_tasks if _vote_flag(t, "awaiting_tie_break")]
                if tie_break_tasks:
                    seen = {t.id for t in review_tasks}
                    review_tasks.extend(t for t in tie_break_tasks if t.id not in seen)
                    reasons.append(f"tie_break_needed:{len(tie_break_tasks)}")
                # Escalations awaiting coordinator intervention: failed ones are
                # already in claimed_tasks; surface any others for review too.
                intervention_tasks = [
                    t for t in goal_tasks if _vote_flag(t, "awaiting_coordinator_intervention")
                ]
                if intervention_tasks:
                    seen = {t.id for t in review_tasks} | {t.id for t in claimed_tasks}
                    review_tasks.extend(t for t in intervention_tasks if t.id not in seen)
                    reasons.append(
                        f"coordinator_intervention_needed:{len(intervention_tasks)}"
                    )

        # ---------- Role: Verifier ----------
        elif node.role == "verifier":
            # Held = unexpired leased verification this round, or legacy
            # reviewer_id lease (pre-quorum rows / first-lease compat).
            round_verifs: dict[str, list[TaskVerificationRecord]] = {}
            already_held: list[TaskRecord] = []
            for t in goal_tasks:
                if t.status != "review":
                    continue
                verifs = _current_round_verifications(db, conn, t, now_dt)
                round_verifs[t.id] = verifs
                holds_lease = any(
                    v.verifier_id == agent_id and v.verdict == "leased" for v in verifs
                )
                legacy_held = t.reviewer_id == agent_id and (
                    not t.review_lease_expires_at
                    or parse_iso(t.review_lease_expires_at) >= now_dt
                )
                if holds_lease or legacy_held:
                    already_held.append(t)

            if node.status != "draining":
                held_ids = {t.id for t in already_held}
                # Slot cap preserves legacy semantics: single => 1; batch =>
                # max_slots; auto with a lone max_slots=1 verifier => unlimited
                # (that verifier drains the whole queue). Held leases count
                # against the cap. select_parallel_verifiers also checks
                # active_slots < max_slots, so pass a copy whose active_slots
                # reflects this router-owned cap instead of the raw count
                # (which would break the legacy unlimited case).
                capped = len(healthy_verifiers) > 1 or node.max_slots > 1 or mode == "single"
                cap = (1 if mode == "single" else node.max_slots) if capped else None
                want_reviews = (
                    max(0, cap - len(already_held)) if cap is not None else len(goal_tasks)
                )

                available_reviews: list[TaskRecord] = []
                need_by_id: dict[str, int] = {}
                if want_reviews > 0:
                    probe = node.model_copy(update={"active_slots": 0})
                    for t in goal_tasks:
                        if t.status != "review" or t.id in held_ids:
                            continue
                        verifs = round_verifs.get(t.id, [])
                        if any(v.verifier_id == agent_id for v in verifs):
                            continue  # already leased/submitted this round
                        # A submitted reject / hard-gate failure will bounce at
                        # the barrier; don't pile new leases onto the round.
                        if any(
                            v.verdict == "reject"
                            or v.syntax_ok is False
                            or v.tests_passed is False
                            for v in verifs
                        ):
                            continue
                        coverage = verifs
                        selected = select_parallel_verifiers(
                            t,
                            [probe],
                            coverage,
                            exclude_coder_id=(
                                t.assigned_to
                                if collaboration_mode in ("teamwork", "high_precision")
                                else None
                            ),
                        )
                        if selected:
                            covered = sum(
                                v.verifier_score
                                for v in coverage
                                if v.verdict in ("leased", "approve", "approve_with_nits")
                            )
                            need_by_id[t.id] = max(0, t.required_verify_score - covered)
                            available_reviews.append(t)
                    # Best-fit first: a strong verifier should not waste its
                    # weight over-covering a nearly-covered task when another
                    # task still needs its full score (busy-Neon fallback:
                    # Hydrogen+2xMuse co-lease the uncovered task while a
                    # Muse completes Neon+Muse=8 on the first). Then strong
                    # verifiers take highest-requirement tasks, then priority.
                    available_reviews.sort(
                        key=lambda t: (
                            0
                            if need_by_id.get(t.id, 0) == 0
                            or need_by_id.get(t.id, 0) >= node.verifier_score
                            else 1,
                            -t.required_verify_score,
                            -t.priority,
                            t.wave,
                            t.created_at,
                        )
                    )

                has_verif_table = _has_verifications_table(conn)
                for cand_rev in available_reviews[:want_reviews]:
                    if not claim:
                        newly_claimed_reviews.append(cand_rev)
                        continue
                    inserted = False
                    if has_verif_table:
                        # Clear an expired lease row for this verifier so the
                        # UNIQUE(task, round, verifier) slot can be re-leased.
                        conn.execute(
                            """
                            DELETE FROM task_verifications
                            WHERE task_id=? AND review_round=? AND verifier_id=?
                              AND verdict='leased'
                              AND lease_expires_at IS NOT NULL AND lease_expires_at < ?
                            """,
                            (cand_rev.id, cand_rev.review_round, agent_id, now),
                        )
                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO task_verifications(
                                id, task_id, review_round, verifier_id, verifier_score,
                                verdict, severity, checklist_json, notes, tests_passed,
                                syntax_ok, lease_expires_at, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, 'leased', 'none', '{}', NULL, NULL, NULL, ?, ?, ?)
                            """,
                            (
                                short_id("verif"),
                                cand_rev.id,
                                cand_rev.review_round,
                                agent_id,
                                node.verifier_score,
                                lease_until,
                                now,
                                now,
                            ),
                        )
                        inserted = cur.rowcount > 0
                    # Legacy compat: first lease in the round claims reviewer_id.
                    legacy_rowcount = 0
                    if inserted or not has_verif_table:
                        legacy_cur = conn.execute(
                            """
                            UPDATE tasks
                            SET reviewer_id=?, review_lease_expires_at=?, updated_at=?
                            WHERE id=? AND status='review'
                              AND (reviewer_id IS NULL OR reviewer_id='' OR (review_lease_expires_at IS NOT NULL AND review_lease_expires_at < ?))
                            """,
                            (agent_id, lease_until, now, cand_rev.id, now),
                        )
                        legacy_rowcount = legacy_cur.rowcount
                    if inserted or (not has_verif_table and legacy_rowcount > 0):
                        updated_row = conn.execute(
                            "SELECT * FROM tasks WHERE id=?", (cand_rev.id,)
                        ).fetchone()
                        if updated_row:
                            newly_claimed_reviews.append(_to_task(db, updated_row, conn))

            review_tasks = [
                redact_blind_verifications(t, agent_id)
                for t in already_held + newly_claimed_reviews
            ]
            if review_tasks:
                reasons.append(f"review_queue:{len(review_tasks)}")

        # ---------- Role: Coder ----------
        elif node.role == "coder":
            own_failed = [
                t
                for t in goal_tasks
                if t.status == "failed"
                and t.assigned_to == agent_id
                and t.attempt_count < t.max_retries
                and not _vote_flag(t, "awaiting_coordinator_intervention")
                and not _vote_flag(t, "awaiting_tie_break")
            ]
            if own_failed:
                reasons.append(f"fix_requested:{len(own_failed)}")
                claimed_tasks.extend(own_failed)

            effective_mode = mode
            if effective_mode == "auto":
                effective_mode = "batch" if node.transport == "bundle" else "single"

            available_slots = max(0, node.max_slots - node.active_slots)
            want_count = available_slots if effective_mode == "batch" else min(1, available_slots)

            if node.status != "draining" and goal and want_count > 0:
                incomplete_waves = sorted({t.wave for t in goal_tasks if t.status != "done"})
                active_wave = incomplete_waves[0] if incomplete_waves else None
                locked_paths = _locked_paths_for_other_agents(conn, agent_id)
                batch_paths: list[str] = []

                # swarm = flat mesh (deps + owned_paths locks only, no wave
                # gate); teamwork/high_precision = strict wave gate.
                wave_gate = collaboration_mode in ("teamwork", "high_precision")
                candidates: list[tuple[int, bool, TaskRecord]] = []
                for t in goal_tasks:
                    if t.status != "pending":
                        continue
                    if t.attempt_count >= t.max_retries:
                        continue
                    if _vote_flag(t, "awaiting_coordinator_intervention") or _vote_flag(
                        t, "awaiting_tie_break"
                    ):
                        continue  # blocked until the coordinator acts
                    if wave_gate and active_wave is not None and t.wave > active_wave:
                        continue
                    if not _deps_satisfied(t, tasks_by_id):
                        continue
                    eligible, score = _task_matches_policy(t, node, policy, all_nodes)
                    if eligible:
                        # Retry preference: the previous coder (who holds the
                        # context from the rejected round) is strongly boosted
                        # to the front. Boost only — policy eligibility, deps,
                        # wave gate and path locks still apply, so a previous
                        # coder who is no longer eligible never force-claims.
                        is_previous = bool(
                            t.vote_summary
                            and t.vote_summary.get("previous_coder") == agent_id
                        )
                        candidates.append((score, is_previous, t))

                # Previous coder first, then explicit priority, policy score, FIFO
                candidates.sort(
                    key=lambda c: (not c[1], -c[2].priority, -c[0], c[2].created_at)
                )

                for _, _, cand in candidates:
                    if len(newly_claimed_tasks) >= want_count:
                        break
                    if paths_overlap(cand.owned_paths, locked_paths) or paths_overlap(cand.owned_paths, batch_paths):
                        continue
                    if claim:
                        branch = (
                            f"swarm/{agent_id}/{cand.id}"
                            if node.transport == "git_branch"
                            else None
                        )
                        cur = conn.execute(
                            """
                            UPDATE tasks
                            SET status='assigned', assigned_to=?, branch_name=COALESCE(branch_name, ?),
                                lease_expires_at=?, attempt_count=attempt_count + 1, updated_at=?
                            WHERE id=? AND status='pending'
                            """,
                            (agent_id, branch, lease_until, now, cand.id),
                        )
                        if cur.rowcount > 0:
                            updated_row = conn.execute("SELECT * FROM tasks WHERE id=?", (cand.id,)).fetchone()
                            if updated_row:
                                newly_claimed_tasks.append(_to_task(db, updated_row, conn))
                    else:
                        newly_claimed_tasks.append(cand)
                    batch_paths.extend(cand.owned_paths)

                if newly_claimed_tasks:
                    claimed_tasks.extend(newly_claimed_tasks)
                    reasons.append(f"assigned_tasks:{len(newly_claimed_tasks)}")

            if include_workspace and goal:
                existing_active = [
                    t
                    for t in goal_tasks
                    if t.assigned_to == agent_id and t.status in ("assigned", "in_progress")
                ]
                existing_ids = {t.id for t in claimed_tasks}
                added = [t for t in existing_active if t.id not in existing_ids]
                if added:
                    claimed_tasks.extend(added)
                    reasons.append(f"active_tasks:{len(added)}")

        actionable = bool(reasons)
        delivery_id: str | None = None
        if claim:
            if actionable:
                delivery_id = short_id("deliv")
                deliv_expires = (now_dt + timedelta(seconds=db.ack_timeout_seconds)).isoformat()
                conn.execute(
                    """
                    INSERT INTO deliveries(
                        id, agent_id, prev_last_read_msg_seq, role_changed_was_unread,
                        task_ids_json, review_task_ids_json, expires_at, acked
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        delivery_id,
                        agent_id,
                        prev_last_read_msg_seq,
                        role_changed_was_unread,
                        json.dumps([t.id for t in newly_claimed_tasks]),
                        json.dumps([t.id for t in newly_claimed_reviews]),
                        deliv_expires,
                    ),
                )

            if node.status == "draining":
                new_status = "draining"
            else:
                new_status = (
                    "working"
                    if (claimed_tasks or review_tasks or (node.role == "coordinator" and actionable))
                    else "sleeping"
                )

            if delivery_id is not None:
                conn.execute(
                    "UPDATE nodes SET last_seen=?, status=?, unacked_delivery_id=? WHERE id=?",
                    (now, new_status, delivery_id, agent_id),
                )
            else:
                conn.execute(
                    "UPDATE nodes SET last_seen=?, status=? WHERE id=?",
                    (now, new_status, agent_id),
                )
            all_nodes = db.list_nodes(conn)

    workspace = None
    if actionable and include_workspace and git_sync is not None and git_sync.is_configured():
        workspace = git_sync.export_workspace_snapshot()

    return NextWorkResponse(
        agent_id=agent_id,
        role=node.role,
        routing_policy=policy,
        collaboration_mode=collaboration_mode,  # type: ignore[arg-type]
        mode_directive=mode_directive,
        audit_checklist=audit_checklist,
        swarm_sizing=swarm_sizing,
        actionable=actionable,
        reason=", ".join(reasons) if reasons else "idle",
        delivery_id=delivery_id,
        goal=goal,
        tasks=claimed_tasks,
        review_tasks=review_tasks,
        messages=unread_msgs,
        context=context_dict,
        workspace=workspace,
        roster=all_nodes,
    )


def handle_quota_exhausted(
    db: SwarmDB,
    node_id: str,
    reason: str = "quota_exhausted",
) -> dict[str, object]:
    """Mark node exhausted, release its leased tasks, and auto-failover Coordinator if needed."""
    now = iso_now()
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        if not row:
            raise ValueError(f"Node '{node_id}' not found.")

        was_role = row["role"]
        db._rollback_agent_unacked_deliveries(conn, node_id, now)
        conn.execute(
            "UPDATE nodes SET status='quota_exhausted', last_error=?, unacked_delivery_id=NULL, last_seen=? WHERE id=?",
            (reason, now, node_id),
        )
        released_ids = db._release_node_leases(conn, node_id, now)

        promoted_id: str | None = None
        if was_role == "coordinator":
            promoted_id = db._promote_backup_coordinator(
                conn,
                departed_id=node_id,
                reason=reason,
                released_count=len(released_ids),
            )
        else:
            db._insert_message(
                conn,
                sender_id="hub",
                recipient_id=None,
                kind="system",
                content=(
                    f"Node @{node_id} ({was_role}) reported {reason}; "
                    f"released {len(released_ids)} task(s) back to pending queue."
                ),
            )

        nodes = db.list_nodes(conn)

    return {
        "node_id": node_id,
        "previous_role": was_role,
        "released_tasks": released_ids,
        "promoted_coordinator": promoted_id,
        "roster": [n.model_dump() for n in nodes],
    }
