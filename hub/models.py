"""Shared Pydantic v2 schemas for Cloud Swarm Hub."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

ProviderType = Literal["antigravity", "gemini", "muse", "claude", "gpt", "custom"]
TierType = Literal["high", "medium", "fast"]
RoleType = Literal["coordinator", "coder", "verifier"]
RequestedRoleType = Literal["auto", "coordinator", "coder", "verifier"]
NodeStatus = Literal["working", "sleeping", "draining", "quota_exhausted", "offline"]
TransportMode = Literal["git_branch", "bundle"]
DifficultyType = Literal["low", "medium", "high"]
TaskKind = Literal["architecture", "feature", "bugfix", "refactor", "test", "docs", "review"]
TaskStatus = Literal["pending", "assigned", "in_progress", "review", "done", "failed"]
GoalStatus = Literal["active", "completed", "paused"]
MessageKind = Literal["chat", "handoff", "system", "feedback", "question"]
RoutingPolicy = Literal["save_ag", "balanced", "all_hands"]
CollaborationMode = Literal["swarm", "teamwork", "high_precision"]
VerificationVerdict = Literal["leased", "approve", "approve_with_nits", "reject"]
VerificationSeverity = Literal["none", "nit", "blocker"]
ResolutionMode = Literal["normal", "weighted_vote", "coordinator_override"]
FileAction = Literal["create", "update", "delete"]

MAX_CODER_REJECT_CYCLES = 3
MAX_COORDINATOR_INTERVENTIONS = 2

OBSESSIVE_AUDIT_CHECKLIST: list[str] = [
    "owned_paths_and_contract_compliance",
    "syntax_and_full_test_suite_pass",
    "edge_cases_concurrency_and_security",
    "ui_rtl_and_backwards_compatibility",
]


def compute_default_verifier_score(
    provider: str,
    tier: str = "high",
    model_name: str | None = None,
) -> int:
    """Compute default weighted verifier score (1..20) from provider, tier, and model_name.

    Scoring table:
    - Antigravity `neon` = 6
    - Antigravity `hydrogen` = 4
    - Antigravity unspecified = 5
    - Claude / Gemini / GPT high = 5, medium = 3, fast = 2
    - Muse = 2
    - Custom high = 3, otherwise = 2
    """
    prov = (provider or "").strip().lower()
    t = (tier or "high").strip().lower()
    model = (model_name or "").strip().lower()

    if prov == "muse":
        return 2
    if prov == "antigravity":
        if "neon" in model:
            return 6
        if "hydrogen" in model:
            return 4
        return 5
    if prov in ("claude", "gemini", "gpt"):
        if t == "high":
            return 5
        if t == "medium":
            return 3
        return 2
    return 3 if t == "high" else 2


def compute_default_verify_targets(
    collaboration_mode: str,
    difficulty: str = "medium",
    kind: str = "feature",
) -> tuple[int, int]:
    """Return default (required_verify_score, min_verify_passes) for a task under a collaboration mode."""
    mode = (collaboration_mode or "swarm").strip().lower()
    diff = (difficulty or "medium").strip().lower()
    k = (kind or "feature").strip().lower()

    if mode == "high_precision":
        if diff == "high" or k == "architecture":
            score = 8
        elif diff == "medium":
            score = 6
        else:
            score = 4
        return (score, 2)

    if mode == "teamwork":
        if diff == "high" or k == "architecture":
            score = 6
        elif diff == "medium":
            score = 4
        else:
            score = 2
        return (score, 1)

    # Default "swarm" mode
    return (2, 1)


class NodeRegisterRequest(BaseModel):
    id: str = Field(default="auto", min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    name: str | None = Field(default=None, max_length=100)
    provider: ProviderType = "antigravity"
    tier: TierType = "high"
    role: RequestedRoleType = "auto"
    transport: TransportMode | None = None
    max_slots: int = Field(default=1, ge=1, le=20)
    capabilities: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    model_name: str | None = Field(default=None, max_length=64)
    verifier_score: int | None = Field(default=None, ge=1, le=20)


class NodeUpdateRequest(BaseModel):
    model_name: str | None = Field(default=None, max_length=64)
    verifier_score: int | None = Field(default=None, ge=1, le=20)
    role: RoleType | None = None
    tier: TierType | None = None
    max_slots: int | None = Field(default=None, ge=1, le=20)


class NodeRecord(BaseModel):
    id: str
    name: str
    provider: ProviderType
    tier: TierType
    role: RoleType
    transport: TransportMode
    status: NodeStatus
    max_slots: int
    active_slots: int
    capabilities: list[str]
    tags: list[str] = Field(default_factory=list)
    model_name: str | None = None
    verifier_score: int = 5
    tasks_completed: int = 0
    tasks_failed: int = 0
    last_error: str | None = None
    unacked_delivery_id: str | None = None
    last_seen: str
    created_at: str


class HeartbeatRequest(BaseModel):
    status: NodeStatus | None = None
    extend_lease: bool = True


class DeliveryAckRequest(BaseModel):
    agent_id: str = Field(..., min_length=2, max_length=64)
    delivery_id: str = Field(..., min_length=2, max_length=64)


class QuotaExhaustedRequest(BaseModel):
    reason: str = "quota_exhausted"


class GoalCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=2, max_length=20000)
    repo_url: str | None = Field(default=None, max_length=500)


class GoalRecord(BaseModel):
    id: str
    title: str
    description: str
    repo_url: str | None = None
    status: GoalStatus
    current_wave: int
    created_at: str
    updated_at: str


class TaskVerificationRecord(BaseModel):
    id: str
    task_id: str
    review_round: int
    verifier_id: str
    verifier_score: int
    verdict: VerificationVerdict
    severity: VerificationSeverity = "none"
    checklist: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    tests_passed: bool | None = None
    syntax_ok: bool | None = None
    lease_expires_at: str | None = None
    created_at: str
    updated_at: str


class TaskVerifyRequest(BaseModel):
    verifier_id: str = Field(..., min_length=2, max_length=64)
    verdict: Literal["approve", "approve_with_nits", "reject"]
    severity: VerificationSeverity | None = None
    notes: str | None = Field(default=None, max_length=10000)
    checklist: dict[str, Any] = Field(default_factory=dict)
    tests_passed: bool = True
    syntax_ok: bool = True


class TaskCreateItem(BaseModel):
    key: str | None = Field(default=None, max_length=64)
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=2, max_length=20000)
    difficulty: DifficultyType = "medium"
    kind: TaskKind = "feature"
    wave: int = Field(default=1, ge=0, le=100)
    priority: int = Field(default=50, ge=1, le=100)
    owned_paths: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    preferred_provider: ProviderType | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    acceptance_criteria: str | None = None
    test_command: str | None = Field(default=None, max_length=500)
    context_files: list[str] = Field(default_factory=list)
    max_retries: int = Field(default=3, ge=1, le=10)
    required_verify_score: int | None = Field(default=None, ge=1, le=20)
    min_verify_passes: int | None = Field(default=None, ge=1, le=10)


class TaskBulkCreateRequest(BaseModel):
    goal_id: str
    created_by: str
    tasks: list[TaskCreateItem] = Field(..., min_length=1, max_length=100)
    allow_same_wave_overlap: bool = True


class TaskUpdateRequest(BaseModel):
    status: TaskStatus | None = None
    branch_name: str | None = Field(default=None, max_length=200)
    result_summary: str | None = Field(default=None, max_length=10000)
    feedback: str | None = Field(default=None, max_length=10000)
    assigned_to: str | None = None
    reviewer_id: str | None = None
    acceptance_criteria: str | None = None
    required_verify_score: int | None = Field(default=None, ge=1, le=20)
    min_verify_passes: int | None = Field(default=None, ge=1, le=10)
    resolution_mode: ResolutionMode | None = None
    tie_break_verdict: Literal["done", "failed"] | None = None
    coordinator_id: str | None = None


class TaskRecord(BaseModel):
    id: str
    goal_id: str
    title: str
    description: str
    difficulty: DifficultyType
    kind: TaskKind
    wave: int
    priority: int = 50
    status: TaskStatus
    owned_paths: list[str]
    depends_on: list[str]
    preferred_provider: ProviderType | None
    required_capabilities: list[str] = Field(default_factory=list)
    acceptance_criteria: str | None
    test_command: str | None = None
    context_files: list[str] = Field(default_factory=list)
    attempt_count: int = 0
    max_retries: int = 3
    assigned_to: str | None
    reviewer_id: str | None = None
    review_lease_expires_at: str | None = None
    required_verify_score: int = 2
    current_verify_score: int = 0
    min_verify_passes: int = 1
    completed_verify_passes: int = 0
    review_round: int = 1
    coder_reject_cycles: int = 0
    coordinator_interventions: int = 0
    resolution_mode: ResolutionMode = "normal"
    vote_summary: dict[str, Any] | None = None
    verifications: list[TaskVerificationRecord] = Field(default_factory=list)
    branch_name: str | None
    result_summary: str | None
    feedback: str | None
    lease_expires_at: str | None
    created_by: str
    created_at: str
    updated_at: str


class BundleFile(BaseModel):
    path: str = Field(..., min_length=1, max_length=500)
    action: FileAction = "update"
    content: str = ""


class BundleSubmissionRequest(BaseModel):
    agent_id: str = Field(..., min_length=2, max_length=64)
    task_ids: list[str] = Field(..., min_length=1, max_length=50)
    summary: str = Field(..., min_length=2, max_length=10000)
    test_command: str | None = Field(default=None, max_length=500)
    test_output: str | None = Field(default=None, max_length=20000)
    files: list[BundleFile] = Field(default_factory=list)
    board_message: str | None = Field(default=None, max_length=4000)


class BundleRecord(BaseModel):
    id: str
    agent_id: str
    task_ids: list[str]
    summary: str
    branch_name: str | None
    pushed: bool
    syntax_ok: bool
    syntax_errors: list[str]
    file_count: int
    test_command: str | None
    test_output: str | None
    created_at: str


class BundleDetailRecord(BundleRecord):
    files: list[BundleFile] = Field(default_factory=list)


class BoardMessageCreateRequest(BaseModel):
    sender_id: str = Field(..., min_length=1, max_length=64)
    recipient_id: str | None = Field(default=None, max_length=64)
    kind: MessageKind = "chat"
    content: str = Field(..., min_length=1, max_length=10000)


class BoardMessageRecord(BaseModel):
    id: str
    sender_id: str
    recipient_id: str | None
    mentions: list[str]
    kind: MessageKind
    content: str
    created_at: str


class ContextEntryRequest(BaseModel):
    value: str = Field(..., max_length=50000)
    updated_by: str = Field(default="coordinator", min_length=1, max_length=64)


class ContextEntryRecord(BaseModel):
    key: str
    value: str
    updated_by: str
    updated_at: str


class RoleSwapRequest(BaseModel):
    node_a: str
    node_b: str | None = None
    new_role: RoleType | None = None


class PolicyUpdateRequest(BaseModel):
    routing_policy: RoutingPolicy


class CollaborationModeUpdateRequest(BaseModel):
    collaboration_mode: CollaborationMode


class SwarmSizingRecord(BaseModel):
    collaboration_mode: CollaborationMode
    recommended_coders: int
    recommended_verifiers: int
    online_coders: int
    online_verifiers: int
    online_verifier_pool_score: int
    pending_verify_demand: int
    bottleneck_warning: str | None = None


class WorkspaceSnapshot(BaseModel):
    base_branch: str
    commit_sha: str | None
    files: dict[str, str]
    truncated: bool = False


class NextWorkResponse(BaseModel):
    agent_id: str
    role: RoleType
    routing_policy: RoutingPolicy
    collaboration_mode: CollaborationMode = "swarm"
    mode_directive: str | None = None
    audit_checklist: list[str] = Field(default_factory=list)
    swarm_sizing: SwarmSizingRecord | None = None
    actionable: bool
    reason: str
    delivery_id: str | None = None
    goal: GoalRecord | None = None
    tasks: list[TaskRecord] = Field(default_factory=list)
    review_tasks: list[TaskRecord] = Field(default_factory=list)
    messages: list[BoardMessageRecord] = Field(default_factory=list)
    context: dict[str, str] = Field(default_factory=dict)
    workspace: WorkspaceSnapshot | None = None
    roster: list[NodeRecord] = Field(default_factory=list)


class JoinPromptRequest(BaseModel):
    provider: ProviderType = "antigravity"
    role: RequestedRoleType = "auto"
    tier: TierType | None = None
    max_slots: int | None = Field(default=None, ge=1, le=20)
    agent_id: str = Field(default="auto", min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    model_name: str | None = Field(default=None, max_length=64)
    verifier_score: int | None = Field(default=None, ge=1, le=20)


class JoinPromptResponse(BaseModel):
    provider: ProviderType
    role: RequestedRoleType
    agent_id: str
    prompt: str
    cli_snippet: str


class SwarmMetrics(BaseModel):
    total_nodes: int
    online_nodes: int
    working_nodes: int
    sleeping_nodes: int
    draining_nodes: int
    offline_nodes: int
    exhausted_nodes: int
    by_role: dict[str, int]
    by_provider: dict[str, int]
    tasks_total: int
    tasks_by_status: dict[str, int]
    bundles_total: int
    bundles_syntax_ok: int
    context_entries: int
    repo_configured: bool
    routing_policy: RoutingPolicy
    collaboration_mode: CollaborationMode = "swarm"
    online_verifier_pool_score: int = 0
    pending_verify_demand: int = 0
