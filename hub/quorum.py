"""Parallel Weighted Multi-Verifier Quorum, Blind Review Barrier, Bounded Escalation, and Swarm Sizing engine.

Wave 0 Contract Stub — implemented completely in Wave 1 alongside hub/db.py and hub/router.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hub.models import (
    CINEMA_HARD_REJECT_AXIS_SCORE,
    CINEMA_MAX_GENERATIVE_TAKES,
    CINEMA_MIN_AXIS_SCORE,
    CINEMA_MIN_TOTAL_SCORE,
    CINEMA_RUBRIC_AXES,
    CINEMA_TASK_KINDS,
    CINEMA_TIER_POLICIES,
    CollaborationMode,
    MAX_CODER_REJECT_CYCLES,
    MAX_COORDINATOR_INTERVENTIONS,
    NodeRecord,
    OBSESSIVE_AUDIT_CHECKLIST,
    SwarmSizingRecord,
    TaskRecord,
    TaskVerificationRecord,
)


def is_cinema_task(task: TaskRecord) -> bool:
    return task.kind in CINEMA_TASK_KINDS or bool(task.cinema_meta)


def check_cinema_verifier_eligibility(
    task: TaskRecord,
    verifier: NodeRecord,
) -> tuple[bool, str]:
    """Enforce Cinema Architecture v5 reviewer policy even in `swarm` mode (v5 Pages 7, 11, 14)."""
    meta = task.cinema_meta or {}
    engine = str(meta.get("engine") or "muse_cinema").lower()
    tier = str(meta.get("quality_tier") or "pro").lower()
    policy = CINEMA_TIER_POLICIES.get(tier, CINEMA_TIER_POLICIES["pro"])
    author_id = meta.get("author_node_id") or task.assigned_to
    renderer_id = meta.get("renderer_node_id")
    review_stage = str(meta.get("review_stage") or "").lower()
    caps = {c.strip().lower() for c in verifier.capabilities if c.strip()}

    # Code-driven motion graphics or code layer of hybrid uses tier reviewer policy
    is_code_layer = (
        task.kind in ("video_code", "video_render")
        and (engine == "motion_code" or review_stage == "code_layer")
    )
    if is_code_layer:
        allowed_providers = policy["reviewer_providers"]
        if verifier.provider not in allowed_providers:
            return (
                False,
                f"Tier '{tier}' requires reviewer provider in {allowed_providers}, got '{verifier.provider}'.",
            )
        if policy["independent_reviewer"]:
            if author_id and verifier.id == author_id:
                return (
                    False,
                    f"Tier '{tier}' forbids self-review: verifier '{verifier.id}' authored this shot.",
                )
            if renderer_id and verifier.id == renderer_id:
                return (
                    False,
                    f"Tier '{tier}' requires an independent reviewer (cannot be renderer '{renderer_id}').",
                )
        return (True, "ok")

    # Generative video, hybrid final review, video_edit, video_assembly, video_anchor:
    # Must be Gemini/Antigravity with video_review capability and independent from creator/renderer.
    if verifier.provider not in ("antigravity", "gemini"):
        return (
            False,
            f"Generative/composite video review requires Gemini/Antigravity, got '{verifier.provider}'.",
        )
    if "video_review" not in caps:
        return (
            False,
            f"Verifier '{verifier.id}' lacks required 'video_review' capability.",
        )
    if author_id and verifier.id == author_id and task.kind not in ("video_anchor",):
        return (
            False,
            f"Creator '{verifier.id}' cannot self-approve generative/composite video task '{task.id}'.",
        )
    if renderer_id and verifier.id == renderer_id and task.kind not in ("video_anchor",):
        return (
            False,
            f"Renderer '{verifier.id}' cannot self-approve generative/composite video task '{task.id}'.",
        )
    return (True, "ok")


def evaluate_cinema_rubric(
    rubric_scores: dict[str, int | None] | None,
    technical_ok: bool | None,
    critical_defect: bool,
    verdict: str,
) -> dict[str, Any]:
    """Evaluate Cinema Studio v3 5-axis rubric with N/A denominator normalization (Pages 5-6).

    - Each active axis is scored 0..20; N/A (None/omitted) axes are dropped from the denominator.
    - Normalized score Q = round(5 * mean(active_axes), 2) in [0, 100].
    - Acceptance requires: technical_ok != False, critical_defect == False, verdict != 'reject',
      Q >= 82, and every active axis >= 14.
    - Any active axis < 10 or technical_ok == False or critical_defect == True is a hard reject.
    """
    active: dict[str, int] = {}
    if rubric_scores:
        for axis, val in rubric_scores.items():
            if val is None:
                continue
            axis_key = str(axis).strip().lower()
            if axis_key not in CINEMA_RUBRIC_AXES:
                raise ValueError(f"Unknown Cinema rubric axis '{axis}'. Allowed: {CINEMA_RUBRIC_AXES}")
            score_val = int(val)
            if not (0 <= score_val <= 20):
                raise ValueError(f"Rubric score for '{axis_key}' must be between 0 and 20.")
            active[axis_key] = score_val

    quality_score: float | None = None
    if active:
        quality_score = round(5.0 * (sum(active.values()) / len(active)), 2)

    hard_reject_reasons: list[str] = []
    if technical_ok is False:
        hard_reject_reasons.append("technical_preflight_failed")
    if critical_defect:
        hard_reject_reasons.append("critical_defect_detected")
    for ax, sc in active.items():
        if sc < CINEMA_HARD_REJECT_AXIS_SCORE:
            hard_reject_reasons.append(f"axis_below_10:{ax}={sc}")

    soft_reject_reasons: list[str] = []
    if active:
        if quality_score is not None and quality_score < CINEMA_MIN_TOTAL_SCORE:
            soft_reject_reasons.append(f"score_below_82:{quality_score}")
        for ax, sc in active.items():
            if CINEMA_HARD_REJECT_AXIS_SCORE <= sc < CINEMA_MIN_AXIS_SCORE:
                soft_reject_reasons.append(f"axis_below_14:{ax}={sc}")

    if verdict == "reject":
        soft_reject_reasons.append("verifier_rejected")

    hard_reject = bool(hard_reject_reasons)
    approved = not hard_reject and not soft_reject_reasons
    return {
        "approved": approved,
        "hard_reject": hard_reject,
        "quality_score": quality_score,
        "active_axes": active,
        "reasons": hard_reject_reasons + soft_reject_reasons,
    }


@dataclass
class RoundEvaluation:
    """Result of evaluating all verifications in a task's current review_round."""

    ready: bool
    outcome: str  # "waiting" | "done" | "retry_coder" | "escalate_coordinator" | "weighted_vote_done" | "weighted_vote_failed" | "tie_break_coordinator"
    approve_weight: int = 0
    reject_weight: int = 0
    approved_passes: int = 0
    total_submitted: int = 0
    pending_leases: int = 0
    hard_gate_failed: bool = False
    consolidated_feedback: str | None = None
    vote_summary: dict[str, Any] = field(default_factory=dict)


def build_mode_directive(mode: CollaborationMode, role: str) -> str:
    """Return concise role-specific runtime directive for the active collaboration mode."""
    if mode == "high_precision":
        if role == "verifier":
            return (
                "HIGH PRECISION mode: Blind independent audit required. Run full syntax + test checks, "
                "audit every checklist item, and submit structured verdict via task-verify."
            )
        if role == "coordinator":
            return (
                "HIGH PRECISION mode: Monitor swarm_sizing & verifier quorum pool, enforce wave gate, "
                "handle escalations (max 2 interventions) and exact-tie final votes."
            )
        return (
            "HIGH PRECISION mode: Strict wave gate + blind double-verification quorum active. "
            "Stay strictly within owned_paths, run full tests, and address consolidated verifier feedback."
        )
    if mode == "teamwork":
        if role == "verifier":
            return (
                "TEAMWORK mode: Independent Verifier Gate active (coder self-approval forbidden). "
                "Verify handoff summary, contracts, and tests before approving."
            )
        if role == "coordinator":
            return (
                "TEAMWORK mode: Structured Wave Pipeline active (Wave N+1 locked until Wave N is done). "
                "Publish contracts on blackboard and advance waves cleanly."
            )
        return (
            "TEAMWORK mode: Structured role pipeline active. Follow Wave 0 contracts, stay inside "
            "owned_paths, and provide clear handoff summaries."
        )
    return "SWARM mode: Flat maximum-throughput parallel mesh with owned_paths file locks."


def select_parallel_verifiers(
    task: TaskRecord,
    idle_verifiers: list[NodeRecord],
    existing_round_verifications: list[TaskVerificationRecord],
    exclude_coder_id: str | None = None,
) -> list[NodeRecord]:
    """Choose the minimal concurrent set of idle verifiers needed to cover required_verify_score & min_verify_passes.

    - Strong-first when strong verifiers are idle (e.g. Neon(6) + Muse(2) = 8).
    - Automatic light fallback when strong verifiers are busy (e.g. Hydrogen(4) + 2*Muse(2) = 8 or 4*Muse(2) = 8).
    - Never selects a verifier already leased/submitted in this round or matching exclude_coder_id.
    - For Cinema tasks, strictly enforces Cinema v3 tier/capability/independence rules.
    """
    already_ids = {v.verifier_id for v in existing_round_verifications}
    covered_score = sum(
        v.verifier_score
        for v in existing_round_verifications
        if v.verdict in ("leased", "approve", "approve_with_nits")
    )
    covered_passes = sum(
        1
        for v in existing_round_verifications
        if v.verdict in ("leased", "approve", "approve_with_nits")
    )
    need_score = max(0, task.required_verify_score - covered_score)
    need_passes = max(0, task.min_verify_passes - covered_passes)
    if need_score == 0 and need_passes == 0:
        return []

    cinema = is_cinema_task(task)
    eligible: list[NodeRecord] = []
    for n in idle_verifiers:
        if n.id in already_ids:
            continue
        if exclude_coder_id and n.id == exclude_coder_id:
            continue
        if n.active_slots >= n.max_slots:
            continue
        if n.status in ("offline", "quota_exhausted", "draining"):
            continue
        if cinema:
            ok, _reason = check_cinema_verifier_eligibility(task, n)
            if not ok:
                continue
        eligible.append(n)
    # Strong-first descending by verifier_score, then deterministic by id
    eligible.sort(key=lambda n: (-n.verifier_score, n.active_slots, n.id))

    selected: list[NodeRecord] = []
    acc_score = 0
    acc_passes = 0
    for cand in eligible:
        if acc_score >= need_score and acc_passes >= need_passes:
            break
        selected.append(cand)
        acc_score += cand.verifier_score
        acc_passes += 1
    return selected


def redact_blind_verifications(
    task: TaskRecord,
    viewer_id: str,
) -> TaskRecord:
    """Hide peer verifiers' current-round notes/verdicts/checklist from `viewer_id` until round closes."""
    redacted: list[TaskVerificationRecord] = []
    for v in task.verifications:
        if v.review_round == task.review_round and v.verifier_id != viewer_id:
            redacted.append(
                v.model_copy(
                    update={
                        "verdict": "leased",
                        "severity": "none",
                        "notes": None,
                        "checklist": {},
                        "tests_passed": None,
                        "syntax_ok": None,
                    }
                )
            )
        else:
            redacted.append(v)
    return task.model_copy(update={"verifications": redacted, "vote_summary": None})


def evaluate_verification_round(
    task: TaskRecord,
    round_verifications: list[TaskVerificationRecord],
) -> RoundEvaluation:
    """Evaluate Wait-For-All Barrier, 3->2 Bounded Escalation, Hard Objective Gate & Final Weighted Vote."""
    active_leases = [v for v in round_verifications if v.verdict == "leased"]
    submitted = [v for v in round_verifications if v.verdict != "leased"]
    if active_leases or not submitted:
        return RoundEvaluation(
            ready=False,
            outcome="waiting",
            total_submitted=len(submitted),
            pending_leases=len(active_leases),
        )

    approve_rows = [v for v in submitted if v.verdict in ("approve", "approve_with_nits")]
    reject_rows = [v for v in submitted if v.verdict == "reject"]
    approve_weight = sum(v.verifier_score for v in approve_rows)
    reject_weight = sum(v.verifier_score for v in reject_rows)
    hard_gate_failed = any((v.syntax_ok is False) or (v.tests_passed is False) for v in submitted)

    # Deduplicated consolidated feedback across all reviewers
    seen_notes: set[str] = set()
    feedback_lines: list[str] = []
    for v in submitted:
        note = (v.notes or "").strip()
        if not note:
            continue
        key = note.lower()
        if key not in seen_notes:
            seen_notes.add(key)
            feedback_lines.append(f"[{v.verifier_id} ({v.verdict}, score={v.verifier_score})]: {note}")
    consolidated = "\n".join(feedback_lines) if feedback_lines else None

    vote_summary: dict[str, Any] = {
        "review_round": task.review_round,
        "approve_weight": approve_weight,
        "reject_weight": reject_weight,
        "approved_passes": len(approve_rows),
        "rejected_passes": len(reject_rows),
        "required_verify_score": task.required_verify_score,
        "min_verify_passes": task.min_verify_passes,
        "hard_gate_failed": hard_gate_failed,
        "votes": [
            {
                "verifier_id": v.verifier_id,
                "verifier_score": v.verifier_score,
                "verdict": v.verdict,
                "severity": v.severity,
                "syntax_ok": v.syntax_ok,
                "tests_passed": v.tests_passed,
            }
            for v in submitted
        ],
    }

    # Case 1: All approved & meets quorum score + passes (and objective gate passes)
    if (
        not reject_rows
        and not hard_gate_failed
        and approve_weight >= task.required_verify_score
        and len(approve_rows) >= task.min_verify_passes
    ):
        return RoundEvaluation(
            ready=True,
            outcome="done",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=False,
            consolidated_feedback=consolidated,
            vote_summary=vote_summary,
        )

    # If no explicit reject yet, but quorum score/passes still below threshold, keep waiting for more verifiers
    if not reject_rows and not hard_gate_failed:
        return RoundEvaluation(
            ready=False,
            outcome="waiting",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            pending_leases=0,
            hard_gate_failed=False,
            consolidated_feedback=consolidated,
            vote_summary=vote_summary,
        )

    # Rejection or hard-gate failure occurred: apply bounded 3 -> 2 -> Weighted Vote escalation
    if task.coder_reject_cycles < MAX_CODER_REJECT_CYCLES:
        return RoundEvaluation(
            ready=True,
            outcome="retry_coder",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=hard_gate_failed,
            consolidated_feedback=consolidated or "Verification rejected; please fix and resubmit.",
            vote_summary=vote_summary,
        )

    if task.coordinator_interventions < MAX_COORDINATOR_INTERVENTIONS:
        return RoundEvaluation(
            ready=True,
            outcome="escalate_coordinator",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=hard_gate_failed,
            consolidated_feedback=consolidated or "Escalated to Coordinator after 3 coder reject cycles.",
            vote_summary=vote_summary,
        )

    # Final Weighted Vote (after 2 Coordinator interventions — NO MORE LOOPS)
    if hard_gate_failed:
        vote_summary["final_decision"] = "failed_hard_objective_gate"
        return RoundEvaluation(
            ready=True,
            outcome="weighted_vote_failed",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=True,
            consolidated_feedback=consolidated or "Hard Objective Gate failed (syntax_ok=False or tests_passed=False).",
            vote_summary=vote_summary,
        )

    if approve_weight > reject_weight:
        vote_summary["final_decision"] = "done_weighted_vote"
        return RoundEvaluation(
            ready=True,
            outcome="weighted_vote_done",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=False,
            consolidated_feedback=consolidated,
            vote_summary=vote_summary,
        )

    if reject_weight > approve_weight:
        vote_summary["final_decision"] = "failed_weighted_vote"
        return RoundEvaluation(
            ready=True,
            outcome="weighted_vote_failed",
            approve_weight=approve_weight,
            reject_weight=reject_weight,
            approved_passes=len(approve_rows),
            total_submitted=len(submitted),
            hard_gate_failed=False,
            consolidated_feedback=consolidated or "Final weighted vote rejected task.",
            vote_summary=vote_summary,
        )

    # Exact tie -> single binding Coordinator tie-break (no further review rounds)
    vote_summary["final_decision"] = "tie_break_coordinator"
    return RoundEvaluation(
        ready=True,
        outcome="tie_break_coordinator",
        approve_weight=approve_weight,
        reject_weight=reject_weight,
        approved_passes=len(approve_rows),
        total_submitted=len(submitted),
        hard_gate_failed=False,
        consolidated_feedback=consolidated or "Exact weighted vote tie; awaiting binding Coordinator tie-break.",
        vote_summary=vote_summary,
    )


def compute_swarm_sizing(
    collaboration_mode: CollaborationMode,
    nodes: list[NodeRecord],
    tasks: list[TaskRecord],
) -> SwarmSizingRecord:
    """Compute live swarm sizing telemetry and verifier bottleneck warnings."""
    healthy = [n for n in nodes if n.status not in ("offline", "quota_exhausted", "draining")]
    online_coders = [n for n in healthy if n.role == "coder"]
    online_verifiers = [n for n in healthy if n.role == "verifier"]
    pool_score = sum(n.verifier_score * max(1, n.max_slots) for n in online_verifiers)

    review_tasks = [t for t in tasks if t.status == "review"]
    active_or_pending = [t for t in tasks if t.status in ("pending", "assigned", "in_progress", "review")]
    pending_demand = sum(max(0, t.required_verify_score - t.current_verify_score) for t in review_tasks)

    if collaboration_mode == "high_precision":
        recommended_coders = max(10, len(active_or_pending))
        recommended_verifiers = max(10, (max(len(online_coders), recommended_coders) + 1) // 2)
    elif collaboration_mode == "teamwork":
        recommended_coders = max(4, len(active_or_pending))
        recommended_verifiers = max(2, max(len(online_coders), 4) // 3)
    else:
        recommended_coders = max(4, len(active_or_pending))
        recommended_verifiers = max(1, max(len(online_coders), 4) // 4)

    warning: str | None = None
    max_task_req = max((t.required_verify_score for t in review_tasks), default=0)
    if collaboration_mode == "high_precision" and len(online_verifiers) < 2:
        warning = "High Precision requires >=2 parallel verifiers for blind double-verification; Coordinator fallback active."
    elif pending_demand > 0 and pool_score < max_task_req:
        warning = f"Verifier pool score ({pool_score}) is below task target ({max_task_req}); add verifiers or use Coordinator fallback."
    elif pending_demand > pool_score and pending_demand > 0:
        warning = f"Verification queue demand ({pending_demand} pts) exceeds online verifier pool ({pool_score} pts)."

    return SwarmSizingRecord(
        collaboration_mode=collaboration_mode,
        recommended_coders=recommended_coders,
        recommended_verifiers=recommended_verifiers,
        online_coders=len(online_coders),
        online_verifiers=len(online_verifiers),
        online_verifier_pool_score=pool_score,
        pending_verify_demand=pending_demand,
        bottleneck_warning=warning,
    )


__all__ = [
    "OBSESSIVE_AUDIT_CHECKLIST",
    "RoundEvaluation",
    "build_mode_directive",
    "check_cinema_verifier_eligibility",
    "compute_swarm_sizing",
    "evaluate_cinema_rubric",
    "evaluate_verification_round",
    "is_cinema_task",
    "redact_blind_verifications",
    "select_parallel_verifiers",
]
