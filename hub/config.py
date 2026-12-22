"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class HubConfig:
    api_token: str
    host: str
    port: int
    db_path: Path
    routing_policy: str
    lease_seconds: int
    repo_dir: Path | None
    worktree_dir: Path
    base_branch: str
    auto_push: bool
    git_ssh_command: str | None
    dashboard_path: str = ""
    offline_after_seconds: int = 180
    bundle_offline_after_seconds: int = 1800
    ack_timeout_seconds: int = 120
    verifier_ratio: int = 4
    max_snapshot_bytes: int = 1_200_000
    media_dir: Path = Path("./data/media")
    max_media_bytes: int = 85_000_000
    cinema_api_token: str | None = None
    upload_ticket_ttl_seconds: int = 600
    download_ticket_ttl_seconds: int = 600
    default_account_budget_window_seconds: int = 86400
    default_account_max_attempts: int | None = None


def load_config() -> HubConfig:
    repo_raw = os.environ.get("SWARM_REPO_DIR", "").strip()
    worktree_raw = os.environ.get("SWARM_WORKTREE_DIR", "./data/worktrees").strip()
    db_raw = os.environ.get("SWARM_DB_PATH", "./data/swarm.db").strip()
    media_raw = os.environ.get("SWARM_MEDIA_DIR", "./data/media").strip()
    dash_raw = os.environ.get("SWARM_DASHBOARD_PATH", "").strip().strip("/")
    cinema_tok = os.environ.get("SWARM_CINEMA_TOKEN", "").strip() or None
    policy = os.environ.get("SWARM_ROUTING_POLICY", "save_ag").strip()
    if policy not in {"save_ag", "balanced", "all_hands"}:
        policy = "save_ag"
    acct_max_raw = os.environ.get("SWARM_ACCOUNT_MAX_VIDEO_ATTEMPTS", "").strip()
    acct_max = int(acct_max_raw) if acct_max_raw.isdigit() else None

    return HubConfig(
        api_token=os.environ.get("SWARM_API_TOKEN", "dev-swarm-token").strip(),
        host=os.environ.get("SWARM_HOST", "127.0.0.1").strip(),
        port=int(os.environ.get("SWARM_PORT", "8000")),
        db_path=Path(db_raw),
        routing_policy=policy,
        lease_seconds=int(os.environ.get("SWARM_LEASE_SECONDS", "1200")),
        repo_dir=Path(repo_raw) if repo_raw else None,
        worktree_dir=Path(worktree_raw),
        base_branch=os.environ.get("SWARM_BASE_BRANCH", "main").strip() or "main",
        auto_push=os.environ.get("SWARM_AUTO_PUSH", "0").strip() in {"1", "true", "yes"},
        git_ssh_command=os.environ.get("SWARM_GIT_SSH_COMMAND", "").strip() or None,
        dashboard_path=dash_raw,
        offline_after_seconds=int(os.environ.get("SWARM_OFFLINE_SECONDS", "180")),
        bundle_offline_after_seconds=int(os.environ.get("SWARM_BUNDLE_OFFLINE_SECONDS", "1800")),
        ack_timeout_seconds=int(os.environ.get("SWARM_ACK_TIMEOUT_SECONDS", "120")),
        verifier_ratio=max(1, int(os.environ.get("SWARM_VERIFIER_RATIO", "4"))),
        max_snapshot_bytes=int(os.environ.get("SWARM_MAX_SNAPSHOT_BYTES", "1200000")),
        media_dir=Path(media_raw),
        max_media_bytes=int(os.environ.get("SWARM_MAX_MEDIA_BYTES", "85000000")),
        cinema_api_token=cinema_tok,
        upload_ticket_ttl_seconds=int(os.environ.get("SWARM_UPLOAD_TICKET_TTL", "600")),
        download_ticket_ttl_seconds=int(os.environ.get("SWARM_DOWNLOAD_TICKET_TTL", "600")),
        default_account_budget_window_seconds=int(
            os.environ.get("SWARM_ACCOUNT_BUDGET_WINDOW_SECONDS", "86400")
        ),
        default_account_max_attempts=acct_max,
    )
