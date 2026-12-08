# Cloud Swarm Hub v2 — Architecture & Contract Specification (Wave 0)

This specification is the single source of truth for **Wave 1** and **Wave 2** parallel development across Antigravity (`ag-*`) and Muse (`muse-*`) coders. Every module has strictly non-overlapping `owned_paths` and builds against the shared contracts in `hub/models.py` and `hub/config.py`.

---

## 1. Core Problems Solved in v2 (Empirical Self-Diagnosis)

1. **Lost Wakeups (Two-Phase Delivery Ack):**
   In v1, `/api/wait/{agent_id}` mutated `last_read_msg_seq`, cleared `role_changed_unread`, and marked the node `working` *before* the SSH payload reached the agent's LLM. When a cloud devbox container timed out or dropped mid-poll, the wakeup was permanently lost.
   - **v2 Solution:** `claim_next_work()` attaches a `delivery_id` and records an unacked delivery snapshot (`prev_last_read_msg_seq`, `task_ids`, `role_changed_was_unread`, `expires_at`). If the agent does not call `ack` (or `heartbeat`/progress) before `ack_timeout_seconds`, `reclaim_unacked_deliveries()` rolls back the unread cursor / unacknowledged flags so the agent (or a failover node) receives the work cleanly on reconnect.
2. **Arbitrary Agent Scaling (10–100+ Agents):**
   - **Auto-ID Registration (`id == "auto"`):** Registering with `--id auto` (or omitting `--id`) automatically assigns the next available sequential ID per provider (`ag-1`, `ag-2`, ..., `muse-1`, `muse-2`, ..., `claude-1`, `gpt-1`, `gemini-1`, `custom-1`).
   - **Ratio-Based Auto-Roster & Multi-Verifier Scaling:** `_choose_auto_role()` counts active coders across *all* providers (including Muse) and assigns 1 `verifier` per `verifier_ratio` coders (default `4`) once a Coordinator and at least 1 Coder exist.
   - **Atomic Multi-Verifier Review Locking:** Verifiers claim review tasks via `reviewer_id` + `review_lease_expires_at` (up to `max_slots`), preventing duplicate merges when multiple verifiers are online. If a task enters `review` and 0 healthy verifiers exist, the Hub notifies `@coordinator` as a fallback so waves never deadlock.
   - **Liveness Sweep, Draining & Deregister:** Nodes that stop polling past `offline_after_seconds` (or `bundle_offline_after_seconds` for `transport == "bundle"`) transition to `offline`, release task/review leases, and trigger Coordinator auto-failover if needed. Nodes can also be put into `draining` mode or deleted (`DELETE /api/nodes/{id}`).
   - **Targeted Wake Broker + Persistent SSH Long-Poll:** `LiveBroker` wakes targeted agent/role channels instead of thundering-herd broadcasting to all sleeping agents; `swarm_wait.py` uses longer SSH long-poll windows (`--max-seconds 240`) with jittered exponential backoff; `deploy/install_vps.sh` raises OpenSSH `MaxStartups` & `MaxSessions`.
3. **Stronger Collaboration & Repo-Free Resilience:**
   - **Shared Persistent Blackboard (`context_entries`):** `GET/PUT/DELETE /api/context` stores Wave 0 contracts, schemas, and architectural decisions so agent #20 joining mid-project gets full context in `NextWorkResponse.context`.
   - **Repo-Free Bundle Retrieval & Clone Fallback:** `GET /api/bundles/{bundle_id}` (`BundleDetailRecord` with `files`) + `swarm_client.py bundle-get` / `bundle-apply` ensures Muse code is never trapped in SQLite even when `SWARM_REPO_DIR` is not set; `muse_workspace.py pull` falls back to shallow-cloning `goal.repo_url` when `workspace` is `null`.
   - **Smarter Task Planning:** Intra-batch symbolic `key` resolution in `depends_on`, dependency cycle detection, optional same-wave `owned_paths` overlap guard, `priority`, `required_capabilities`, `test_command`, `context_files`, and `attempt_count`/`max_retries`.

---

## 2. Shared Data & Method Contracts

### 2.1 `hub/db.py` & `hub/router.py` (Wave 1A — `ag-2`)
- **Schema Auto-Migration:** `_init_db()` must run idempotent `ALTER TABLE` migrations on existing v1 databases (adding new columns to `nodes` and `tasks` if absent, and creating `context_entries` and `deliveries` tables).
- **`SwarmDB` constructor:**
  ```python
  SwarmDB(
      db_path: Path,
      default_policy: RoutingPolicy = "save_ag",
      lease_seconds: int = 1200,
      offline_after_seconds: int = 180,
      bundle_offline_after_seconds: int = 1800,
      ack_timeout_seconds: int = 120,
      verifier_ratio: int = 4,
  )
  ```
- **Required new/updated `SwarmDB` methods:**
  - `register_node(req: NodeRegisterRequest) -> NodeRecord`: if `req.id == "auto"`, allocate `<prefix>-<N>` (`antigravity->"ag"`, `muse->"muse"`, `claude->"claude"`, `gemini->"gemini"`, `gpt->"gpt"`, `custom->"agent"`).
  - `delete_node(node_id: str) -> bool`: release active task/review leases, promote new coordinator if needed, delete node row.
  - `set_node_status(node_id: str, status: NodeStatus, last_error: str | None = None) -> NodeRecord | None`
  - `reclaim_stale_nodes(conn=None) -> list[str]`: mark stale non-offline nodes as `offline`, release leases, trigger coordinator failover if coordinator went offline.
  - `ack_delivery(agent_id: str, delivery_id: str) -> bool`
  - `reclaim_unacked_deliveries(conn=None) -> list[str]`
  - `delete_task(task_id: str) -> bool`
  - `get_bundle_detail(bundle_id: str) -> BundleDetailRecord | None`
  - `set_context(key: str, value: str, updated_by: str) -> ContextEntryRecord`
  - `get_context(key: str) -> ContextEntryRecord | None`
  - `list_context() -> list[ContextEntryRecord]`
  - `delete_context(key: str) -> bool`
  - `get_metrics(repo_configured: bool) -> SwarmMetrics`
- **`create_tasks_bulk(goal_id, created_by, items, allow_same_wave_overlap=False)`:**
  - Map `item.key` -> generated `task-...` ID before storing `depends_on`.
  - Raise `ValueError` on unknown dependency IDs, cycles, or (when `not allow_same_wave_overlap`) same-wave `owned_paths` overlaps.
- **`claim_next_work(...)` in `hub/router.py`:**
  - Respect `draining` (do not assign new tasks to draining nodes), `priority` (descending), `required_capabilities` (subset of `node.capabilities` when specified), and `attempt_count < max_retries`.
  - Atomically claim `review` tasks for verifiers by setting `reviewer_id` + `review_lease_expires_at` (up to `node.max_slots`).
  - Populate `delivery_id` when actionable and `context` dict (`{k: v}`) from `list_context()`.
  - Preserve backwards compatibility with all existing v1 tests! (Note: `test_auto_roster_assigns_swarm_roles` registers `ag-1`, `ag-2`, `ag-3`, `muse-1` in that order and expects `ag-1=coordinator`, `ag-2=coder`, `ag-3=verifier`, `muse-1=coder` — keep this exact order intact, while ALSO promoting a verifier earlier when Muse coders already exist before a 2nd/3rd AG joins!)

### 2.2 `hub/git_sync.py` (Wave 1B — Muse)
- Cache `export_workspace_snapshot(max_total_bytes=..., include_paths=None)` per `(commit_sha, tuple(sorted(include_paths or [])), max_total_bytes)` so parallel Muse pulls reuse cached snapshots.
- Add `check_merge_conflicts(branch_name: str) -> dict[str, Any]` (`{"clean": bool, "conflicts": list[str], "detail": str}`).
- Add `repo_info() -> dict[str, Any]` (`configured`, `base_branch`, `commit_sha`, `branch_count`, `remote_url`).
- Add `cleanup_merged_branches(prefix: str = "swarm/") -> list[str]`.

### 2.3 Client Scripts (Wave 1C — Muse)
- `swarm_client.py`: add commands `ack`, `deregister`, `drain`, `bundle-get`, `bundle-apply`, `context-set`, `context-get`, `context-list`, `task-cancel`, `metrics`, and default `--id auto` on `register`.
- `swarm_wait.py`: default `--window-seconds 240` (passes `--max-seconds 240` to SSH gate instead of reconnecting every 25s), `--max-wait` (0 = forever, exit code `2` on clean timeout), jittered backoff, optional `--auto-ack` (sends `ack` immediately upon receiving `delivery_id` before printing JSON).
- `muse_workspace.py`: if `workspace` is `null` and `goal.repo_url` is present, shallow-clone `goal.repo_url` into `--workdir` and compute `baseline_hashes` locally; write `context` entries to `.muse_context.json`.

### 2.4 REST API, Targeted Broker, Gate & MCP (Wave 2A & 2B)
New REST endpoints in `hub/main.py`:
- `POST /api/deliveries/ack` (`DeliveryAckRequest`) -> `{"acked": bool}`
- `DELETE /api/nodes/{node_id}` -> `{"deleted": bool}`
- `POST /api/nodes/{node_id}/drain` -> `NodeRecord`
- `GET /api/bundles/{bundle_id}` -> `BundleDetailRecord`
- `DELETE /api/tasks/{task_id}` -> `{"deleted": bool}`
- `GET /api/context` -> `list[ContextEntryRecord]`
- `PUT /api/context/{key}` (`ContextEntryRequest`) -> `ContextEntryRecord`
- `DELETE /api/context/{key}` -> `{"deleted": bool}`
- `GET /api/metrics` -> `SwarmMetrics`
- `POST /api/join-prompt` (`JoinPromptRequest`) -> `JoinPromptResponse`

New allowlisted `hub/gate.py` commands:
`ack`, `deregister`, `drain`, `bundle-get`, `context-set`, `context-get`, `context-list`, `task-cancel`, `metrics`.

New `hub/mcp_server.py` tools:
`ack_delivery`, `deregister_node`, `get_bundle`, `set_context`, `get_context`, `get_metrics`.

---

## 3. Verification Command (All Waves)

```bash
PYTHONPATH=. .venv/bin/pytest -v
```
Every wave must keep all 15 original v1 tests passing plus all new v2 tests.
