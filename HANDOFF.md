# Cloud Swarm Hub — v2.0 Release Handoff

## Status: v2.0 COMPLETED (Waves 0–2 merged to `cloud-swarm-hub-v2` main)

v2.0 turns the fixed-size v1 team into an **unlimited-scale swarm**: the same
low-spec VPS coordinates 10–50+ agents with zero renumbering, no lost
wakeups, and repo-free bundle delivery. All v1 behaviour and CLI flags are
preserved; the locked SSH gate remains a strict allowlist (`126 forbidden`
for arbitrary shell).

### What v2.0 added, by wave
- **Wave 0 — Contracts:** v2 schemas (`delivery_id` ack, context/blackboard,
  bundle detail, metrics, capabilities/tags), `docs/ARCHITECTURE_V2.md`,
  scale config (`SWARM_OFFLINE_SECONDS`, `SWARM_ACK_TIMEOUT_SECONDS`,
  `SWARM_VERIFIER_RATIO`, `SWARM_MAX_SNAPSHOT_BYTES`, …).
- **Wave 1A — Persistence:** `--id auto` zero-numbering allocation, two-phase
  delivery ack + rollback/redelivery, stale-node offline sweep & failover,
  ratio-based multi-verifier review locking, active workspace pull.
- **Wave 1B — GitSync:** LRU-cached + `include_paths`-scoped snapshots,
  `merge-tree` conflict pre-check, `repo_info`, merged-branch cleanup.
- **Wave 1C — Clients:** `swarm_client.py` v2 subcommands
  (ack/deregister/drain/bundle-get/bundle-apply/context-*/task-cancel/metrics),
  `swarm_wait.py` persistent 240s SSH long-poll + `--max-wait` + jitter +
  `--auto-ack`, `muse_workspace.py` clone-fallback + `.muse_context.json` +
  best-effort ack.
- **Wave 1D — Deploy & docs:** OpenSSH `MaxStartups`/`MaxSessions` tuning
  before `Match User`, `install_vps.sh --repo-url`, `--id auto` scaling docs,
  persistent autonomous Muse loop baked into prompts/skill/references.
- **Wave 1E — Dashboard:** scalable bilingual (EN/FA, RTL) UI, 1-click
  "+ Add Agent" spawner, roster search/filters/compact view, Drain/Remove,
  wave-grouped task board, bundle inspector, Contracts & Context blackboard.
- **Wave 2A — Hub core:** targeted LiveBroker wake channels, async lifespan
  reaper, non-blocking git sync, all 11 v2 REST endpoints.
- **Wave 2B — Gate & MCP parity:** locked gate v2 commands wired to REST,
  `register --id auto --capabilities --tags`, MCP server `2.0.0` with
  ack/deregister/drain/bundle/context/cancel/metrics tools.
- **Wave 2E — Docs:** bilingual v2.0 README (EN/FA parity), `.env.example`
  v2 tunables, this handoff + `PROGRESS.json`.

### Operating the v2 swarm
- Add agents: dashboard **+ Add Agent**, or
  `swarm_client.py register --id auto --provider muse --role coder`.
- Agents wait with `swarm_wait.py --window-seconds 240 --auto-ack`
  (zero tokens idle, targeted wakeups only).
- Muse coders run the autonomous loop: wait → auto-start assigned task →
  questions only to `@coordinator` → bundle + report → wait again.
- Repo-free delivery works end to end (`bundle-get`/`bundle-apply`, Muse
  clone-fallback) when the VPS has no repo configured (`pushed: false`);
  `install_vps.sh --repo-url <git-url>` wires deploy key + clone + auto-push.
- Upgrade is data-safe/idempotent: `git pull && bash deploy/install_vps.sh
  --repo-url ... && sudo systemctl restart swarm-hub`.

### Verification
- Full suite: `PYTHONPATH=. .venv/bin/pytest -v` — 15/15 passing on v2 main.
- Locked gate shell-injection tests, swarm_wait SSH-drop recovery
  (`slept == [2.0, 4.0]` deterministic backoff), Muse pull→code→push cycle,
  dashboard/MCP/skill-installer tests all green.
