"""Parallel Weighted Multi-Verifier Quorum, Blind Review Barrier, Bounded Escalation, and Swarm Sizing engine.

Wave 0 Contract Stub — implemented completely in Wave 1 alongside hub/db.py and hub/router.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hub.models import (
    CollaborationMode,
    MAX_CODER_REJECT_CYCLES,
    MAX_COORDINATOR_INTERVENTIONS,
    NodeRecord,
    OBSESSIVE_AUDIT_CHECKLIST,
    SwarmSizingRecord,
    TaskRecord,
    TaskVerificationRecord,
)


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

    eligible = [
        n
        for n in idle_verifiers
        if n.id not in already_ids
        and (not exclude_coder_id or n.id != exclude_coder_id)
        and n.active_slots < n.max_slots
        and n.status not in ("offline", "quota_exhausted", "draining")
    ]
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
    "compute_swarm_sizing",
    "evaluate_verification_round",
    "redact_blind_verifications",
    "select_parallel_verifiers",
]
