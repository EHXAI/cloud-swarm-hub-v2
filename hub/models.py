"""Shared Pydantic v2 schemas for Cloud Swarm Hub."""

from __future__ import annotations

from typing import Literal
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
FileAction = Literal["create", "update", "delete"]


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


class TaskBulkCreateRequest(BaseModel):
    goal_id: str
    created_by: str
    tasks: list[TaskCreateItem] = Field(..., min_length=1, max_length=100)
    allow_same_wave_overlap: bool = False


class TaskUpdateRequest(BaseModel):
    status: TaskStatus | None = None
    branch_name: str | None = Field(default=None, max_length=200)
    result_summary: str | None = Field(default=None, max_length=10000)
    feedback: str | None = Field(default=None, max_length=10000)
    assigned_to: str | None = None
    reviewer_id: str | None = None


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


class WorkspaceSnapshot(BaseModel):
    base_branch: str
    commit_sha: str | None
    files: dict[str, str]
    truncated: bool = False


class NextWorkResponse(BaseModel):
    agent_id: str
    role: RoleType
    routing_policy: RoutingPolicy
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
