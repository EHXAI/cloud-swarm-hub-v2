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
    CINEMA_MAX_GENERATIVE_TAKES,
    CINEMA_TASK_KINDS,
    CINEMA_TIER_POLICIES,
    OBSESSIVE_AUDIT_CHECKLIST,
    NextWorkResponse,
    NodeRecord,
    RoutingPolicy,
    SwarmSizingRecord,
    TaskRecord,
    TaskVerificationRecord,
)
from hub.quorum import (
    build_mode_directive,
    check_cinema_verifier_eligibility,
    is_cinema_task,
    redact_blind_verifications,
    select_parallel_verifiers,
)

if TYPE_CHECKING:
    from hub.git_sync import GitSyncManager

DIFFICULTY_SCORE = {"high": 3, "medium": 2, "low": 1}


def _has_healthy_provider(nodes: list[NodeRecord], provider: str, role: str = "coder") -> bool:
    return any(
        n.provider == provider and n.role == role and n.status not in ("quota_exhausted", "offline", "draining")
        for n in nodes
    )


def _cinema_task_matches_policy(
    task: TaskRecord,
    node: NodeRecord,
    policy: RoutingPolicy,
    all_nodes: list[NodeRecord],
    now_dt=None,
    db: SwarmDB | None = None,
    conn: sqlite3.Connection | None = None,
) -> tuple[bool, int]:
    """Strict Cinema Architecture v5 scheduler (Pages 1, 4, 5, 7, 9, 14).

    Enforces:
    - Coding tier rules (`standard`/`pro`/`ultra`) and cloud-only render execution.
    - Control path (`controlled` vs `chat_only` strict/owner-approved) before dispatch.
    - Whole-project + account rolling-window budgets, `zero` budget block (even on Ultra),
      owner-approved regeneration, and `uncertain_halt`.
    - Independent `video_slots` / `render_slots` and video cooldown isolation.
    - `save_ag` applies ONLY between already-eligible options; it NEVER overrides
      Pro/Ultra Gemini authoring or Pro Muse-only rendering.
    """
    now_dt = now_dt or utc_now()
    meta = task.cinema_meta or {}
    engine = str(meta.get("engine") or "muse_cinema").lower()
    tier = str(meta.get("quality_tier") or "pro").lower()
    phase = str(meta.get("phase") or "planning").lower()
    tier_policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
    node_caps = {c.strip().lower() for c in node.capabilities if c.strip()}
    req_caps = {c.strip().lower() for c in task.required_capabilities if c.strip()}

    if phase in (
        "done",
        "needs_review",
        "cancelled",
        "waiting_for_budget",
        "waiting_for_reconciliation",
        "waiting_for_owner_approval",
    ):
        return (False, 0)
    if meta.get("take_attempt_status") == "uncertain":
        # Never auto-dispatch a duplicate take while previous attempt status is unknown
        return (False, 0)

    # 1. Keyframe anchor generation
    if task.kind == "video_anchor":
        if req_caps and not req_caps.issubset(node_caps):
            return (False, 0)
        if node.provider in ("antigravity", "gemini"):
            return (True, 85)
        if node.provider == "muse":
            return (True, 65)
        return (False, 0)

    # 2. Code-driven authoring / concept design (`standard` -> Muse, `pro`/`ultra` -> Gemini/Antigravity)
    if task.kind == "video_code" or phase in ("concept_select", "authoring"):
        allowed_authors = tier_policy["author_providers"]
        if node.provider not in allowed_authors:
            return (False, 0)
        if req_caps and not req_caps.issubset(node_caps):
            return (False, 0)
        score = 80
        if meta.get("author_node_id") == node.id:
            score += 25  # keep same author for code fixes
        return (True, score)

    # 3. Cloud rendering / FFmpeg mastering / assembly
    if (
        task.kind in ("video_render", "video_assembly")
        or (task.kind == "video_edit" and engine == "ffmpeg_master")
        or phase == "waiting_for_renderer"
    ):
        # Local personal computer connection NEVER grants cloud render permission (v5 Page 9)
        if node.execution_env != "cloud":
            return (False, 0)
        allowed_renderers = tier_policy["allowed_render_providers"]
        if node.provider not in allowed_renderers:
            return (False, 0)
        if not ({"ffmpeg_code", "render"} & node_caps):
            return (False, 0)
        if req_caps and not req_caps.issubset(node_caps):
            return (False, 0)
        if node.render_slots <= 0 or node.active_render_slots >= node.render_slots:
            return (False, 0)

        # Optional probed feature requirements (v5 Page 9: persian_font, audio, browser, webgl)
        probe = node.probe_report or {}
        req_features = [str(f).strip().lower() for f in (meta.get("required_render_features") or [])]
        if "persian_font" in req_features and not (probe.get("persian_font_ok") or "persian_font" in node_caps):
            return (False, 0)
        if "browser" in req_features and not (probe.get("browser_ok") or "browser" in node_caps):
            return (False, 0)
        if "webgl" in req_features and not (probe.get("webgl_ok") or "webgl" in node_caps):
            return (False, 0)
        if "audio" in req_features and probe and probe.get("audio_sample_ok") is False and "audio_render" not in node_caps:
            return (False, 0)

        # Rank eligible cloud renderers: queue headroom, probed speed, disk space, locality, then save_ag tie-break
        score = 70 + max(0, node.render_slots - node.active_render_slots) * 8
        if meta.get("renderer_node_id") == node.id:
            score += 20  # prefer same node for preview + final render locality (v5 Page 9)
        if isinstance(probe.get("sample_render_ms"), (int, float)):
            ms = max(100, int(probe["sample_render_ms"]))
            score += max(0, 20 - int(ms / 1000))
        if isinstance(probe.get("free_disk_mb"), (int, float)) and probe["free_disk_mb"] < 256:
            score -= 15
        if policy == "save_ag" and node.provider == "muse":
            score += 10  # save_ag tie-break ONLY among allowed renderers (e.g. Ultra)
        return (True, score)

    # 4. Generative video (`muse_cinema` or generative plate of `hybrid` / `video_edit`)
    if node.provider != "muse" or node.execution_env != "cloud":
        return (False, 0)
    if node.video_control_mode == "none":
        return (False, 0)
    if not ({"video_gen", "video_edit"} & node_caps):
        return (False, 0)
    if req_caps and not req_caps.issubset(node_caps):
        return (False, 0)
    # Per-account cooldown check (pauses ONLY generative video_gen, not coding or render_slots!)
    if node.video_quota_until:
        try:
            if parse_iso(node.video_quota_until) > now_dt:
                return (False, 0)
        except Exception:
            pass
    # Separate video_slots cap per Muse account across all tabs
    if node.video_slots <= 0 or node.active_video_slots >= node.video_slots:
        return (False, 0)

    # v5 Pages 4, 5, 6, 14: Check control path, whole-project + account rolling budget, and uncertain_halt!
    project_id = meta.get("project_id")
    if db is not None and conn is not None and project_id:
        try:
            bstatus = db.compute_cinema_budget_status(
                conn, project_id, account_tag=node.account_tag, now_dt=now_dt
            )
        except Exception:
            return (False, 0)
        if bstatus["uncertain_halt"]:
            return (False, 0)
        if bstatus["generation_budget"] == "zero":
            return (False, 0)
        # Control path check: chat_only is BLOCKED in strict mode (default) unless owner enabled allow_uncontrolled_chat
        if node.video_control_mode == "chat_only":
            if not bstatus["allow_uncontrolled_chat"]:
                return (False, 0)
        req_sec = float(meta.get("requested_seconds") or meta.get("duration_sec") or 6.0)
        if bstatus["effective_remaining_attempts"] <= 0 or bstatus["effective_remaining_seconds"] < req_sec:
            return (False, 0)
        if str(meta.get("operation_type") or "generate").lower() == "regenerate":
            pcap = bstatus["project_cap"]
            if not bstatus["allow_regeneration"] or pcap["remaining_regenerations"] <= 0:
                return (False, 0)
    else:
        if node.video_control_mode == "chat_only" and node.chat_policy == "strict":
            return (False, 0)
        max_takes = int(meta.get("max_generative_takes") or CINEMA_MAX_GENERATIVE_TAKES)
        gen_takes = int(meta.get("gen_take_count") or 0)
        if max_takes <= 0 or gen_takes >= max_takes:
            return (False, 0)
    return (True, 90)


def _task_matches_policy(
    task: TaskRecord,
    node: NodeRecord,
    policy: RoutingPolicy,
    all_nodes: list[NodeRecord],
    now_dt=None,
    db: SwarmDB | None = None,
    conn: sqlite3.Connection | None = None,
) -> tuple[bool, int]:
    """Return (eligible, priority_score) for assigning `task` to `node`."""
    if is_cinema_task(task):
        return _cinema_task_matches_policy(
            task, node, policy, all_nodes, now_dt=now_dt, db=db, conn=conn
        )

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
        active_goals_fn = getattr(db, "get_active_goals", None)
        active_goals = active_goals_fn(conn) if callable(active_goals_fn) else []
        if not active_goals:
            single_g = db.get_active_goal(conn)
            active_goals = [single_g] if single_g else []
        goal = active_goals[0] if active_goals else None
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

        # Fetch tasks across ALL active goals (dual-domain: code + cinema run concurrently!)
        goal_tasks: list[TaskRecord] = []
        tasks_by_goal: dict[str, list[TaskRecord]] = {g.id: [] for g in active_goals}
        if active_goals:
            placeholders = ",".join("?" for _ in active_goals)
            trows = conn.execute(
                f"SELECT * FROM tasks WHERE goal_id IN ({placeholders}) ORDER BY wave ASC, priority DESC, created_at ASC",
                tuple(g.id for g in active_goals),
            ).fetchall()
            goal_tasks = [_to_task(db, r, conn) for r in trows]
            for t in goal_tasks:
                tasks_by_goal.setdefault(t.goal_id, []).append(t)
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
            unplanned_goals = [g for g in active_goals if not tasks_by_goal.get(g.id)]
            completed_goals = [
                g
                for g in active_goals
                if tasks_by_goal.get(g.id) and all(t.status == "done" for t in tasks_by_goal[g.id])
            ]
            if unplanned_goals:
                reasons.append("new_goal_needs_plan")
                goal = unplanned_goals[0]
            elif completed_goals:
                reasons.append("all_tasks_done_review_goal")
                goal = completed_goals[0]
            failed_tasks = [t for t in goal_tasks if t.status == "failed"]
            if failed_tasks:
                reasons.append(f"failed_tasks:{len(failed_tasks)}")
                claimed_tasks = failed_tasks
            if node.status != "draining":
                # Small-pool anti-deadlock fallback: surface review tasks the
                # online verifier pool cannot cover on its own (respecting Cinema verifier eligibility).
                pool_score = swarm_sizing.online_verifier_pool_score
                fallback_reviews: list[TaskRecord] = []
                for t in goal_tasks:
                    if t.status != "review":
                        continue
                    if is_cinema_task(t):
                        eligible_verifiers = [
                            v for v in healthy_verifiers if check_cinema_verifier_eligibility(t, v)[0]
                        ]
                        if not eligible_verifiers and check_cinema_verifier_eligibility(t, node)[0]:
                            fallback_reviews.append(t)
                    elif (
                        len(healthy_verifiers) == 0
                        or pool_score < t.required_verify_score
                        or (
                            collaboration_mode == "high_precision"
                            and len(healthy_verifiers) < t.min_verify_passes
                        )
                    ):
                        fallback_reviews.append(t)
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
                        if any(
                            v.verdict == "reject"
                            or v.syntax_ok is False
                            or v.tests_passed is False
                            for v in verifs
                        ):
                            continue
                        coverage = verifs
                        # Cinema tasks enforce exact tier independence inside check_cinema_verifier_eligibility
                        excl = (
                            None
                            if is_cinema_task(t)
                            else (
                                t.assigned_to
                                if collaboration_mode in ("teamwork", "high_precision")
                                else None
                            )
                        )
                        selected = select_parallel_verifiers(
                            t,
                            [probe],
                            coverage,
                            exclude_coder_id=excl,
                        )
                        if selected:
                            covered = sum(
                                v.verifier_score
                                for v in coverage
                                if v.verdict in ("leased", "approve", "approve_with_nits")
                            )
                            need_by_id[t.id] = max(0, t.required_verify_score - covered)
                            available_reviews.append(t)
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
                and not (is_cinema_task(t) and (t.cinema_meta or {}).get("phase") == "needs_review")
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

            if node.status != "draining" and active_goals and want_count > 0:
                # Per-goal active wave so code and cinema goals never block each other!
                active_wave_by_goal: dict[str, int | None] = {}
                for g in active_goals:
                    gt = tasks_by_goal.get(g.id, [])
                    inc = sorted({t.wave for t in gt if t.status != "done"})
                    active_wave_by_goal[g.id] = inc[0] if inc else None

                locked_paths = _locked_paths_for_other_agents(conn, agent_id)
                batch_paths: list[str] = []
                batch_video_used = 0
                batch_render_used = 0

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
                    g_wave = active_wave_by_goal.get(t.goal_id)
                    if wave_gate and g_wave is not None and t.wave > g_wave:
                        continue
                    if not _deps_satisfied(t, tasks_by_id):
                        continue
                    eligible, score = _task_matches_policy(
                        t, node, policy, all_nodes, now_dt=now_dt, db=db, conn=conn
                    )
                    if eligible:
                        is_previous = bool(
                            t.vote_summary
                            and t.vote_summary.get("previous_coder") == agent_id
                        )
                        candidates.append((score, is_previous, t))

                candidates.sort(
                    key=lambda c: (not c[1], -c[2].priority, -c[0], c[2].created_at)
                )

                for _, _, cand in candidates:
                    if len(newly_claimed_tasks) >= want_count:
                        break
                    if paths_overlap(cand.owned_paths, locked_paths) or paths_overlap(cand.owned_paths, batch_paths):
                        continue

                    # Enforce independent Cinema video_slots and render_slots within a single batch claim
                    cand_is_cinema = is_cinema_task(cand)
                    c_meta = dict(cand.cinema_meta or {}) if cand_is_cinema else {}
                    c_engine = str(c_meta.get("engine") or "").lower()
                    c_phase = str(c_meta.get("phase") or "").lower()
                    consumes_video_slot = (
                        cand_is_cinema
                        and cand.kind in ("video_shot", "video_edit")
                        and c_engine == "muse_cinema"
                        and c_phase not in ("authoring", "concept_select")
                    )
                    consumes_render_slot = (
                        cand_is_cinema
                        and (
                            cand.kind in ("video_render", "video_assembly")
                            or (cand.kind == "video_edit" and c_engine == "ffmpeg_master")
                            or c_phase == "waiting_for_renderer"
                        )
                    )
                    if consumes_video_slot and (node.active_video_slots + batch_video_used) >= node.video_slots:
                        continue
                    if consumes_render_slot and (node.active_render_slots + batch_render_used) >= node.render_slots:
                        continue

                    if claim:
                        branch = (
                            f"swarm/{agent_id}/{cand.id}"
                            if (node.transport == "git_branch" and not cand_is_cinema)
                            else None
                        )
                        if cand_is_cinema:
                            shot_id = c_meta.get("shot_id")
                            if consumes_render_slot:
                                c_meta["phase"] = "rendering"
                                c_meta["renderer_node_id"] = agent_id
                                c_meta["waiting_reason"] = None
                            elif cand.kind == "video_code" or c_phase in ("authoring", "concept_select"):
                                c_meta["author_node_id"] = agent_id
                                c_meta["waiting_reason"] = None
                            elif consumes_video_slot:
                                c_meta["phase"] = "rendering"
                                c_meta["renderer_node_id"] = agent_id
                                c_meta["waiting_reason"] = None
                            cur = conn.execute(
                                """
                                UPDATE tasks
                                SET status='assigned', assigned_to=?, branch_name=COALESCE(branch_name, ?),
                                    lease_expires_at=?, attempt_count=attempt_count + 1,
                                    cinema_meta_json=?, updated_at=?
                                WHERE id=? AND status='pending'
                                """,
                                (agent_id, branch, lease_until, json.dumps(c_meta), now, cand.id),
                            )
                            if cur.rowcount > 0 and shot_id:
                                conn.execute(
                                    """
                                    UPDATE cinema_shots
                                    SET phase=?, author_node_id=COALESCE(?, author_node_id),
                                        renderer_node_id=COALESCE(?, renderer_node_id),
                                        waiting_reason=NULL, updated_at=?
                                    WHERE id=?
                                    """,
                                    (
                                        c_meta.get("phase", c_phase or "rendering"),
                                        c_meta.get("author_node_id"),
                                        c_meta.get("renderer_node_id"),
                                        now,
                                        shot_id,
                                    ),
                                )
                        else:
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
                    if consumes_video_slot:
                        batch_video_used += 1
                    if consumes_render_slot:
                        batch_render_used += 1

                if newly_claimed_tasks:
                    claimed_tasks.extend(newly_claimed_tasks)
                    reasons.append(f"assigned_tasks:{len(newly_claimed_tasks)}")

            # Cinema review fallback for non-verifier nodes when no dedicated verifier matches
            # (e.g. Standard 2-Muse setup or Pro 1-Gemini+1-Muse setup).
            if node.status != "draining" and not claimed_tasks:
                for t in goal_tasks:
                    if t.status != "review" or not is_cinema_task(t):
                        continue
                    verifs = _current_round_verifications(db, conn, t, now_dt)
                    if any(v.verdict == "leased" and v.verifier_id != agent_id for v in verifs):
                        continue
                    eligible_verifiers = [
                        v for v in healthy_verifiers if check_cinema_verifier_eligibility(t, v)[0]
                    ]
                    if not eligible_verifiers and check_cinema_verifier_eligibility(t, node)[0]:
                        review_tasks.append(t)
                if review_tasks:
                    reasons.append(f"cinema_review_queue:{len(review_tasks)}")

            if include_workspace and active_goals:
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

        # Keep returned `goal` aligned with the claimed work's goal when multiple domains are active
        if claimed_tasks:
            first_gid = claimed_tasks[0].goal_id
            for g in active_goals:
                if g.id == first_gid:
                    goal = g
                    break
        elif review_tasks:
            first_gid = review_tasks[0].goal_id
            for g in active_goals:
                if g.id == first_gid:
                    goal = g
                    break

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
