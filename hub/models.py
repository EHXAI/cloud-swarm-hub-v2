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
ExecutionEnvType = Literal["cloud", "local", "unknown"]
DifficultyType = Literal["low", "medium", "high"]
TaskKind = Literal[
    "architecture",
    "feature",
    "bugfix",
    "refactor",
    "test",
    "docs",
    "review",
    "video_anchor",
    "video_shot",
    "video_code",
    "video_render",
    "video_edit",
    "video_assembly",
]
TaskStatus = Literal["pending", "assigned", "in_progress", "review", "done", "failed"]
GoalStatus = Literal["active", "completed", "paused"]
GoalDomain = Literal["code", "cinema"]
MessageKind = Literal["chat", "handoff", "system", "feedback", "question"]
RoutingPolicy = Literal["save_ag", "balanced", "all_hands"]
CollaborationMode = Literal["swarm", "teamwork", "high_precision"]
VerificationVerdict = Literal["leased", "approve", "approve_with_nits", "reject"]
VerificationSeverity = Literal["none", "nit", "blocker"]
ResolutionMode = Literal["normal", "weighted_vote", "coordinator_override"]
FileAction = Literal["create", "update", "delete"]

CinemaQualityTier = Literal["standard", "pro", "ultra"]
CinemaEngine = Literal["muse_cinema", "motion_code", "hybrid", "ffmpeg_master"]
CinemaShotPhase = Literal[
    "planning",
    "concept_select",
    "authoring",
    "waiting_for_renderer",
    "rendering",
    "reviewing",
    "done",
    "needs_review",
    "cancelled",
]
CinemaProjectMode = Literal["generate", "edit"]
CinemaProjectStatus = Literal[
    "queued",
    "planning",
    "producing",
    "assembling",
    "review",
    "done",
    "needs_review",
    "cancelled",
]
MediaAssetKind = Literal["video", "image", "audio", "subtitle", "contact_sheet", "render_bundle"]
MediaAssetStatus = Literal["uploading", "complete", "corrupt", "deleted"]
CinemaRepairTier = Literal["local_edit", "anchor_continue", "engine_pivot", "reshoot", "code_fix"]

MAX_CODER_REJECT_CYCLES = 3
MAX_COORDINATOR_INTERVENTIONS = 2

CINEMA_TASK_KINDS: frozenset[str] = frozenset(
    {
        "video_anchor",
        "video_shot",
        "video_code",
        "video_render",
        "video_edit",
        "video_assembly",
    }
)
CINEMA_MAX_GENERATIVE_TAKES = 3
CINEMA_MIN_TOTAL_SCORE = 82.0
CINEMA_MIN_AXIS_SCORE = 14
CINEMA_HARD_REJECT_AXIS_SCORE = 10
CINEMA_RUBRIC_AXES: tuple[str, ...] = ("story", "continuity", "physics", "text_ui", "audio")

CINEMA_TIER_POLICIES: dict[str, dict[str, Any]] = {
    "standard": {
        "author_providers": ("muse",),
        "design_providers": ("muse",),
        "allowed_render_providers": ("muse",),
        "reviewer_providers": ("muse",),
        "independent_reviewer": True,
        "max_code_fixes": 1,
        "multi_concept": False,
        "priority_label": "cost_saving",
    },
    "pro": {
        "author_providers": ("antigravity", "gemini"),
        "design_providers": ("antigravity", "gemini"),
        "allowed_render_providers": ("muse",),
        "reviewer_providers": ("antigravity", "gemini"),
        "independent_reviewer": False,
        "max_code_fixes": 3,
        "multi_concept": False,
        "priority_label": "quality",
    },
    "ultra": {
        "author_providers": ("antigravity", "gemini"),
        "design_providers": ("antigravity", "gemini"),
        "allowed_render_providers": ("muse", "antigravity", "gemini"),
        "reviewer_providers": ("antigravity", "gemini"),
        "independent_reviewer": True,
        "max_code_fixes": 5,
        "multi_concept": True,
        "priority_label": "highest_quality",
    },
}

OBSESSIVE_AUDIT_CHECKLIST: list[str] = [
    "owned_paths_and_contract_compliance",
    "syntax_and_full_test_suite_pass",
    "edge_cases_concurrency_and_security",
    "ui_rtl_and_backwards_compatibility",
]

CINEMA_AUDIT_CHECKLIST: list[str] = [
    "story_and_prompt_adherence",
    "character_lighting_and_boundary_continuity",
    "physics_and_temporal_stability",
    "persian_rtl_typography_logo_and_ui_clarity",
    "audio_lipsync_and_loudness_balance",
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
    account_tag: str = Field(default="default", min_length=1, max_length=64)
    video_slots: int = Field(default=1, ge=0, le=10)
    render_slots: int = Field(default=1, ge=0, le=10)
    execution_env: ExecutionEnvType = "cloud"


class NodeUpdateRequest(BaseModel):
    model_name: str | None = Field(default=None, max_length=64)
    verifier_score: int | None = Field(default=None, ge=1, le=20)
    role: RoleType | None = None
    tier: TierType | None = None
    max_slots: int | None = Field(default=None, ge=1, le=20)
    capabilities: list[str] | None = None
    account_tag: str | None = Field(default=None, min_length=1, max_length=64)
    video_slots: int | None = Field(default=None, ge=0, le=10)
    render_slots: int | None = Field(default=None, ge=0, le=10)
    execution_env: ExecutionEnvType | None = None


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
    account_tag: str = "default"
    video_slots: int = 1
    render_slots: int = 1
    active_video_slots: int = 0
    active_render_slots: int = 0
    video_quota_until: str | None = None
    execution_env: ExecutionEnvType = "cloud"
    probe_report: dict[str, Any] | None = None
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


class VideoCooldownRequest(BaseModel):
    reason: str = "video_rate_limit"
    cooldown_minutes: int = Field(default=60, ge=0, le=10080)
    cooldown_seconds: int | None = Field(default=None, ge=0, le=604800)
    clear: bool = False


class NodeProbeRequest(BaseModel):
    ffmpeg_ok: bool = False
    ffprobe_ok: bool = False
    persian_font_ok: bool = False
    mp4_transfer_ok: bool = False
    webgl_ok: bool = False
    animation_tool_ok: bool = False
    free_disk_mb: int | None = None
    sample_render_ms: int | None = None
    font_name: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    add_capabilities: list[str] = Field(default_factory=list)


class GoalCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=2, max_length=20000)
    repo_url: str | None = Field(default=None, max_length=500)
    domain: GoalDomain = "code"
    owner_id: str = Field(default="admin", min_length=1, max_length=64)
    cinema_project_id: str | None = None


class GoalRecord(BaseModel):
    id: str
    title: str
    description: str
    repo_url: str | None = None
    domain: GoalDomain = "code"
    owner_id: str = "admin"
    cinema_project_id: str | None = None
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
    asset_version: int | None = None
    take_attempt_id: str | None = None
    quality_score: float | None = None
    rubric_scores: dict[str, int | None] | None = None
    technical_ok: bool | None = None
    critical_defect: bool = False
    fix_recipe: dict[str, Any] | None = None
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
    asset_version: int | None = Field(default=None, ge=1)
    take_attempt_id: str | None = Field(default=None, max_length=64)
    rubric_scores: dict[str, int | None] | None = None
    technical_ok: bool | None = None
    critical_defect: bool = False
    fix_recipe: dict[str, Any] | None = None
    replay_only: bool = False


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
    cinema_meta: dict[str, Any] | None = None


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
    cinema_meta: dict[str, Any] | None = None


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
    cinema_meta: dict[str, Any] | None = None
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
    cinema_projects_total: int = 0
    cinema_shots_waiting_renderer: int = 0


# ---------- Cinema Studio v3 Models ----------


def compute_edit_frame_window(
    start_sec: float,
    end_sec: float,
    fps: int = 24,
) -> dict[str, Any]:
    """Compute 0-indexed frame window and outside boundary reference frames (PDF v3 Page 7)."""
    if start_sec < 0 or end_sec <= start_sec:
        raise ValueError("Edit window requires 0 <= start_sec < end_sec.")
    if fps <= 0:
        raise ValueError("fps must be positive.")
    start_frame = int(round(start_sec * fps))
    end_frame = max(start_frame, int(round(end_sec * fps)) - 1)
    pre_ref_frame = max(0, start_frame - 1) if start_frame > 0 else None
    post_ref_frame = end_frame + 1
    return {
        "start_sec": float(start_sec),
        "end_sec": float(end_sec),
        "fps": int(fps),
        "start_frame": start_frame,
        "end_frame": end_frame,
        "pre_ref_frame": pre_ref_frame,
        "post_ref_frame": post_ref_frame,
    }


def select_cinema_engine(
    *,
    needs_realism: bool,
    needs_exact_text_or_ui: bool,
    existing_clip_only: bool = False,
) -> CinemaEngine:
    """Deterministic auto-engine selector (PDF v3 Page 3)."""
    if existing_clip_only and not needs_realism and not needs_exact_text_or_ui:
        return "ffmpeg_master"
    if needs_realism and needs_exact_text_or_ui:
        return "hybrid"
    if needs_realism:
        return "muse_cinema"
    if needs_exact_text_or_ui:
        return "motion_code"
    return "ffmpeg_master"


class MediaAssetRecord(BaseModel):
    id: str
    project_id: str
    owner_id: str = "admin"
    shot_id: str | None = None
    revision_id: str | None = None
    take_attempt_id: str | None = None
    kind: MediaAssetKind
    filename: str
    mime_type: str
    sha256: str | None = None
    size_bytes: int = 0
    expected_size_bytes: int | None = None
    received_bytes: int = 0
    status: MediaAssetStatus = "uploading"
    version: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str = "user"
    created_at: str
    updated_at: str


class MediaPushInitRequest(BaseModel):
    project_id: str
    kind: MediaAssetKind = "video"
    filename: str
    expected_size_bytes: int | None = Field(default=None, ge=1)
    expected_sha256: str | None = None
    shot_id: str | None = None
    revision_id: str | None = None
    take_attempt_id: str | None = None
    agent_id: str = "user"
    asset_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class MediaPushChunkRequest(BaseModel):
    asset_id: str
    offset: int = Field(default=0, ge=0)
    data_b64: str


class MediaPushCompleteRequest(BaseModel):
    asset_id: str
    expected_sha256: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CinemaGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=20000)
    title: str | None = Field(default=None, max_length=200)
    duration_sec: float = Field(default=15.0, ge=2.0, le=600.0)
    aspect_ratio: str = Field(default="9:16", max_length=16)
    fps: int = Field(default=24, ge=12, le=60)
    quality_tier: CinemaQualityTier = "pro"
    engine_override: CinemaEngine | None = None
    reference_asset_ids: list[str] = Field(default_factory=list)
    max_generative_takes: int = Field(default=CINEMA_MAX_GENERATIVE_TAKES, ge=1, le=5)
    idempotency_key: str | None = Field(default=None, max_length=128)
    owner_id: str | None = Field(default=None, max_length=64)


class CinemaEditRequest(BaseModel):
    project_id: str | None = None
    base_asset_id: str | None = None
    base_revision_id: str | None = None
    instruction: str = Field(..., min_length=2, max_length=10000)
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)
    fps: int = Field(default=24, ge=12, le=60)
    keep_original_audio: bool = True
    locked_elements: list[str] = Field(default_factory=list)
    subtitle_only: bool = False
    allow_expand_window: bool = False
    quality_tier: CinemaQualityTier | None = None
    engine_override: CinemaEngine | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    owner_id: str | None = Field(default=None, max_length=64)


class CinemaImportRequest(BaseModel):
    project_id: str | None = None
    mode: Literal["upload_ticket", "source_url", "media_push"] = "upload_ticket"
    kind: MediaAssetKind = "video"
    filename: str = Field(..., min_length=1, max_length=160)
    expected_size_bytes: int | None = Field(default=None, ge=1)
    expected_sha256: str | None = None
    source_url: str | None = Field(default=None, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    owner_id: str | None = Field(default=None, max_length=64)


class CinemaShotPlanItem(BaseModel):
    key: str | None = Field(default=None, max_length=64)
    title: str = Field(..., min_length=2, max_length=200)
    prompt: str = Field(..., min_length=2, max_length=10000)
    seq_index: int = Field(default=1, ge=1, le=200)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: float = Field(default=6.0, gt=0.0)
    engine: CinemaEngine | None = None
    needs_realism: bool = True
    needs_exact_text_or_ui: bool = False
    existing_clip_only: bool = False
    quality_tier: CinemaQualityTier | None = None
    wave: int = Field(default=1, ge=0, le=100)
    depends_on: list[str] = Field(default_factory=list)
    reference_asset_ids: list[str] = Field(default_factory=list)
    requires_audio: bool = True
    requires_lip_sync: bool = False
    concept_options: list[dict[str, Any]] = Field(default_factory=list)


class CinemaPlanRequest(BaseModel):
    created_by: str = "coordinator"
    soul_manifest: dict[str, Any] = Field(default_factory=dict)
    shots: list[CinemaShotPlanItem] = Field(..., min_length=1, max_length=60)
    include_assembly: bool = True


class CinemaShotActionRequest(BaseModel):
    agent_id: str = Field(..., min_length=2, max_length=64)
    action: Literal[
        "submit_concepts",
        "select_concept",
        "submit_code_bundle",
        "register_take_attempt",
        "deliver_asset",
        "submit_assembly",
    ]
    concept_options: list[dict[str, Any]] = Field(default_factory=list)
    selected_concept_id: str | None = None
    render_bundle_asset_id: str | None = None
    code_summary: str | None = None
    code_spec: dict[str, Any] = Field(default_factory=dict)
    take_attempt_id: str | None = None
    asset_id: str | None = None
    preview_asset_id: str | None = None
    contact_sheet_asset_id: str | None = None
    technical_ok: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)
    replay_only: bool = False


class CinemaShotRecord(BaseModel):
    id: str
    project_id: str
    revision_id: str
    task_id: str
    seq_index: int
    title: str
    prompt: str
    start_sec: float
    end_sec: float
    duration_sec: float
    engine: CinemaEngine
    quality_tier: CinemaQualityTier
    phase: CinemaShotPhase
    status: TaskStatus
    depends_on_shot_ids: list[str] = Field(default_factory=list)
    author_node_id: str | None = None
    renderer_node_id: str | None = None
    reviewer_node_id: str | None = None
    code_version: int = 0
    take_attempt_id: str | None = None
    gen_take_count: int = 0
    max_generative_takes: int = CINEMA_MAX_GENERATIVE_TAKES
    code_fix_count: int = 0
    max_code_fixes: int = 3
    asset_id: str | None = None
    asset_version: int = 0
    preview_asset_id: str | None = None
    contact_sheet_asset_id: str | None = None
    render_bundle_asset_id: str | None = None
    reference_asset_ids: list[str] = Field(default_factory=list)
    concept_options: list[dict[str, Any]] = Field(default_factory=list)
    selected_concept_id: str | None = None
    edit_window: dict[str, Any] | None = None
    waiting_reason: str | None = None
    last_score: float | None = None
    last_rubric: dict[str, int | None] | None = None
    last_fix_recipe: dict[str, Any] | None = None
    rejected_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str
    updated_at: str


class CinemaRevisionRecord(BaseModel):
    id: str
    project_id: str
    parent_revision_id: str | None = None
    version_number: int
    mode: CinemaProjectMode
    instruction: str
    edit_spec: dict[str, Any] | None = None
    status: CinemaProjectStatus
    final_asset_id: str | None = None
    created_at: str
    updated_at: str


class CinemaProjectRecord(BaseModel):
    id: str
    goal_id: str
    owner_id: str = "admin"
    idempotency_key: str | None = None
    title: str
    prompt: str
    mode: CinemaProjectMode
    duration_sec: float
    aspect_ratio: str
    fps: int
    quality_tier: CinemaQualityTier
    engine_override: CinemaEngine | None = None
    status: CinemaProjectStatus
    waiting_reason: str | None = None
    current_revision_id: str | None = None
    base_asset_id: str | None = None
    final_asset_id: str | None = None
    max_generative_takes: int = CINEMA_MAX_GENERATIVE_TAKES
    reference_asset_ids: list[str] = Field(default_factory=list)
    edit_spec: dict[str, Any] | None = None
    shots: list[CinemaShotRecord] = Field(default_factory=list)
    revisions: list[CinemaRevisionRecord] = Field(default_factory=list)
    created_at: str
    updated_at: str


class CinemaTokenCreateRequest(BaseModel):
    owner_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    label: str = Field(default="cinema-mcp-client", max_length=100)
    token: str | None = Field(default=None, min_length=12, max_length=128)


class CinemaTokenRecord(BaseModel):
    id: str
    owner_id: str
    label: str
    scope: Literal["cinema"] = "cinema"
    token_preview: str
    created_at: str
    revoked: bool = False

