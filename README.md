<div align="center">

# Cloud Swarm Hub

**English** | **[فارسی (Persian)](README.fa.md)**

24/7 Multi-AI Teamwork & Swarm Orchestration for **Google Antigravity / Gemini**, **Muse AI**, and **Claude / Cursor (MCP)**—running on a low-spec Linux VPS with **Locked SSH-RPC**, **zero personal logins**, **no domain required**, **zero-token sleeping**, and **full-feature coding by Muse**.

</div>

---

## Architecture

```mermaid
flowchart TD
    User["User (Mobile / Desktop)"] -->|"SSH Tunnel or Tailscale"| Dash["Bilingual Live Dashboard (EN / FA)"]

    subgraph VPS["Linux VPS — Locked `swarm` User (No Shell, No Root)"]
        SSH["SSH ForcedCommand (`swarm-gate`)"]
        Core["FastAPI + SQLite WAL + File Locks + Lease & Failover"]
        Git["Git Worktree Syntax Check + Single-Repo Deploy Key"]
        MCP["Remote MCP Endpoint (`/mcp`)"]
        Dash <--> Core
        SSH --> Core
        Core --> Git
        MCP <--> Core
    end

    GitHub["Target GitHub Repository (Isolated Branches + Clean main)"]
    Git -->|"swarm/muse-*/bundle-*"| GitHub

    subgraph Panels["Cloud AI Panels (Independent Chats)"]
        AG["Antigravity / Gemini Web (ag-1..N)<br/>Coordinator · Heavy Coder · Verifier"]
        Muse["Muse AI Panel (muse-1..M)<br/>Full-Feature Coder (1-Shot Pull & Push)"]
        Other["Claude / Cursor / Custom MCP"]
    end

    AG <-->|"Zero-Token `swarm_wait.py` (Silent Auto-Reconnect)"| SSH
    Muse <-->|"1-Read `pull` Snapshot → Local TDD → 1-Shot `push`"| SSH
    Other <-->|"JSON-RPC `/mcp`"| MCP
    AG <-->|"Isolated Branches & Verifier Merge Gate"| GitHub
```

## Core Capabilities

| Capability | How It Works |
|---|---|
| **Locked SSH-RPC (`ForcedCommand`)** | Dedicated `swarm` user has no password, no `sudo`, and no interactive shell. Every SSH key is pinned to `bin-swarm-gate` (arbitrary shell commands like `ls /etc` exit with `126 forbidden`). |
| **True Zero-Token Sleeping** | `swarm_wait.py` runs silently in Antigravity `/goal`. Transient SSH/NAT drops reconnect silently inside Python without waking the LLM—burning **0 tokens** while idle. |
| **Muse as a First-Class Coder** | `muse_workspace.py pull` delivers assigned full-feature tasks + full repo snapshot in **1 read**. Muse codes and tests locally (0 external upload prompts), then delivers all changes in **1 `push`**. |
| **Live Coding Split Policy** | Switch anytime from the dashboard between **Save AG (Muse Heavy)**, **Balanced (50/50)**, and **All-Hands (Max Speed)**. |
| **Multi-Platform `SKILL.md`** | Progressive-disclosure skill package (`skills/swarm-teamwork/`) modeled after Claude Skills, installable for **Antigravity**, **Gemini**, **Muse**, and **Claude**. |
| **Conflict-Free Parallelism** | Wave 0 contracts on `main`, exclusive `owned_paths` file locks, SQLite WAL state (no `HANDOFF.md` merge conflicts), automatic task lease reclamation, live `Swap Role`, and Coordinator `Auto-Failover`. |

---

## Complete Usage Guide

> **Fastest Way (1-Shot Auto-Bootstrap):** Want an AI agent to automatically deploy/upgrade the VPS, lock SSH-RPC, verify security, print your secret Dashboard URL, and give you unlimited `--id auto` agent prompts in one go? Attach your VPS SSH key (`id_ed25519`) in a new chat, edit ONLY the top `INPUTS` block below, and paste (also available in [`prompts/00_auto_bootstrap_vps.md`](prompts/00_auto_bootstrap_vps.md)):

<details>
<summary><strong>Click to copy the 1-Shot Auto-Bootstrap Prompt (Cloud Swarm Hub + Cinema v5)</strong></summary>

```text
=== INPUTS (EDIT ONLY THIS BLOCK) ===
VPS_IP: <YOUR_VPS_IP>
VPS_ADMIN_USER: <YOUR_VPS_SSH_USER>
SSH_KEY_FILE: id_ed25519
DASHBOARD_PORT: 80
CODING_POLICY: save_ag
HUB_ZIP_FILE: ""
HUB_REPO_URL: https://github.com/EHXAI/cloud-swarm-hub-v2.git
HUB_BRANCH: main
TARGET_REPO_URL: ""
ACCOUNT_TAG: default
ACCOUNT_MAX_VIDEO_ATTEMPTS_24H: 1
=====================================

=== AUTOMATIC VPS SETUP — CLOUD SWARM HUB + CINEMA v5 (DO NOT EDIT BELOW) ===
Fully bootstrap/upgrade, harden, and verify **Cloud Swarm Hub + Swarm Cinema Architecture v5** on my Linux VPS using the attached admin SSH key (`${SSH_KEY_FILE}`). Configure **random-password Locked SSH-RPC** for the `swarm` user (plus high-concurrency OpenSSH limits for 50–100+ parallel agents) so my future Antigravity/Gemini, Muse, and MCP tabs NEVER need an SSH key file attached and NEVER need manual agent numbering (`--id auto`). Do NOT install or run `ffmpeg`/`ffprobe` on the VPS (Zero-VPS render invariant). Do NOT start the multi-agent `/goal` loop yet—stop cleanly once the VPS is verified and ready:

1. **Configure Admin SSH Access (Bootstrap Only)**:
   - Copy the attached private key `${SSH_KEY_FILE}` to `~/.ssh/vps_admin_key` with `chmod 600`.
   - Verify admin SSH access to `${VPS_ADMIN_USER}@${VPS_IP}`.

2. **Install / Upgrade Cloud Swarm Hub + Cinema v5 + High-Concurrency SSH Hardening**:
   - Source selection:
     - If `${HUB_ZIP_FILE}` is non-empty and attached/present locally, unpack it and upload its extracted codebase to `/tmp/cloud-swarm-hub-v2` on the VPS.
     - Otherwise, clone `${HUB_REPO_URL}` (branch `${HUB_BRANCH}`, falling back to `main`) and upload to `/tmp/cloud-swarm-hub-v2` on the VPS.
   - Run on the VPS:
     - If `TARGET_REPO_URL` is empty:
       `bash /tmp/cloud-swarm-hub-v2/deploy/install_vps.sh --host 0.0.0.0 --port ${DASHBOARD_PORT}`
     - If `TARGET_REPO_URL` is non-empty:
       `bash /tmp/cloud-swarm-hub-v2/deploy/install_vps.sh --host 0.0.0.0 --port ${DASHBOARD_PORT} --repo-url "${TARGET_REPO_URL}"`
   - Confirm `/etc/ssh/sshd_config.d/99-swarm.conf` has global `MaxStartups 60:30:200`, `MaxSessions 100`, `ClientAliveInterval 30`, `ClientAliveCountMax 6` placed **BEFORE** `Match User swarm` (with `PasswordAuthentication yes` and `ForceCommand /opt/swarm/bin-swarm-gate`), and confirm `sshd -t` + reload succeeded cleanly.
   - Ensure `SWARM_ROUTING_POLICY=${CODING_POLICY}`, `SWARM_SSH_TARGET=swarm@${VPS_IP}`, `SWARM_MEDIA_DIR=/opt/swarm/data/media`, and `SWARM_ACCOUNT_BUDGET_WINDOW_SECONDS=86400` are set in `/opt/swarm/.env` (deduplicated) and restart `swarm-hub.service` if modified. (Any existing `/opt/swarm/data/swarm.db` auto-migrates in place to Cinema v5 tables/columns.)
   - Remove temporary files in `/tmp/cloud-swarm-hub-v2` on the VPS.

3. **Optional Target Project Repo Mirror (Only If `TARGET_REPO_URL` Is Non-Empty)**:
   - Print `/opt/swarm/.ssh/deploy_key.pub` so I can add it under GitHub `Settings → Deploy keys` with **Allow write access**.
   - If the initial clone in step 2 couldn't authenticate yet, give me the exact 1-line retry command to clone `${TARGET_REPO_URL}` into `/opt/swarm/repo` and restart `swarm-hub.service`.

4. **Configure Initial Cinema v5 Rolling Account Budget & Run Full Live Verification**:
   - Read `SWARM_DASHBOARD_PATH`, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD` from `/opt/swarm/.env` on the VPS.
   - Using `SWARM_SSH_PASSWORD` ONLY (NO SSH key!), test via `skills/swarm-teamwork/scripts/swarm_client.py`:
     - `ping` MUST return `{"status": "ok", ...}`.
     - `metrics`, `context-list`, and `cinema-status` MUST return valid JSON (confirming v5 gate + DB auto-migration).
     - Set the initial owner rolling-window account cap via `cinema-account-budget --account "${ACCOUNT_TAG}" --stdin-json` with `{"max_attempts": ${ACCOUNT_MAX_VIDEO_ATTEMPTS_24H}, "window_seconds": 86400, "chat_policy": "strict", "updated_by": "owner"}` and verify `cinema-account-budget --account "${ACCOUNT_TAG}"` reads it back cleanly.
   - Confirm ForceCommand shell lock works under password auth too: attempting `ls /etc` as `swarm@${VPS_IP}` with `${SWARM_SSH_PASSWORD}` MUST fail with exit code `126` (`forbidden`).
   - Verify externally over HTTP that `/` and `/docs` return `404`, while the secret Dashboard URL (`http://${VPS_IP}/${SWARM_DASHBOARD_PATH}`, or with `:${DASHBOARD_PORT}` if port != 80) returns `200 OK` and serves the Cinema v5 Dashboard (with quality/budget selectors, 4 independent metering counters, and `+ Add Agent`).

5. **Deliver Clean Handoff & Unlimited `--id auto` Zero-Attachment Prompts**:
   - Show my live secret **Dashboard URL**, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD`.
   - Print ready-to-paste English prompts with `${VPS_IP}` and `${SWARM_SSH_PASSWORD}` **already filled in** (using `--id auto` and `--auto-ack`, requiring ZERO SSH key uploads and ZERO manual numbering!) based on the `prompts/` files:
     - **Antigravity Coordinator prompt** (`prompts/01_antigravity_coordinator.md`)
     - **Antigravity Unlimited Coder / Verifier prompt** (`prompts/02_antigravity_coder_verifier.md`)
     - **Muse Unlimited Autonomous Coder prompt** (`prompts/03_muse_full_coder.md`)
     - **Gemini Cinema v5 Director / Verifier prompt** (`prompts/05_gemini_cinema_director.md` — separate quality/budget planning, timeline cuts vs raw takes, editable layers, independent rubric review)
     - **Muse Cinema v5 Cloud Worker prompt** (`prompts/06_muse_cinema_worker.md` — `probe` first, `controlled` one-time permit vs `chat_only` strict mode, zero unapproved dispatch)
   - Remind me I can also click **`+ Add Agent`** inside the live Dashboard anytime or connect external MCP clients using `/mcp` with scoped `cinema` tokens (capped at `max_generation_budget`).
   - Stop here and wait for me to open the Dashboard and start the agents.
```

</details>

### Step 1 — Install Cloud Swarm Hub on Your Linux VPS (5 Minutes)
Works on any low-spec Debian/Ubuntu VPS (no GPU, no domain/SSL needed). The installer automatically generates a random `SWARM_API_TOKEN`, a secret random `SWARM_DASHBOARD_PATH`, and a 24-character random `SWARM_SSH_PASSWORD` scoped **strictly** to the locked `swarm` user via OpenSSH `Match User swarm` + `ForceCommand` (your admin/`root` login stays key-only and agents have zero shell access):
```bash
git clone https://github.com/EHXAI/cloud-swarm-hub-v2.git
cd cloud-swarm-hub-v2
bash deploy/install_vps.sh --host 0.0.0.0 --port 80
```
Read your generated credentials on the VPS:
```bash
sudo grep -E '^(SWARM_DASHBOARD_PATH|SWARM_API_TOKEN|SWARM_SSH_PASSWORD)=' /opt/swarm/.env
```
Verify Locked SSH-RPC using only the generated password (zero SSH key file needed):
```bash
# Should return {"status": "ok", ...}
python3 skills/swarm-teamwork/scripts/swarm_client.py --ssh swarm@<VPS_IP> --password "<SWARM_SSH_PASSWORD>" ping
```

### Step 3 — Connect Your Target Project Repository on the VPS (Enables Muse Codebase Snapshots & Auto-Branches)
To let Muse `pull` the full source tree of the project you want to build and let the VPS auto-commit/push `swarm/muse-*/bundle-*` branches **without logging into your personal GitHub account on the VPS**, use a **single-repo GitHub Deploy Key**:

1. Generate a repo-only deploy key on the VPS:
   ```bash
   sudo -u swarm ssh-keygen -t ed25519 -f /opt/swarm/.ssh/deploy_key -N "" -C "swarm-deploy-key"
   sudo cat /opt/swarm/.ssh/deploy_key.pub
   ```
2. On GitHub, open your **target project repo** → `Settings → Deploy keys → Add deploy key`, paste the public key, and check **Allow write access**.
3. Clone the target repo into `/opt/swarm/repo` and enable it in `/opt/swarm/.env`:
   ```bash
   sudo -u swarm GIT_SSH_COMMAND="ssh -i /opt/swarm/.ssh/deploy_key -o StrictHostKeyChecking=accept-new" \
     git clone git@github.com:<OWNER>/<TARGET_REPO>.git /opt/swarm/repo

   sudo tee -a /opt/swarm/.env >/dev/null <<'EOF'
   SWARM_REPO_DIR=/opt/swarm/repo
   SWARM_AUTO_PUSH=1
   SWARM_GIT_SSH_COMMAND=ssh -i /opt/swarm/.ssh/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new
   EOF

   sudo systemctl restart swarm-hub.service
   ```

### Step 4 — Open the Bilingual Live Dashboard Directly (IP + Secret Random Path)
No SSH tunnel or domain is required! During installation, `install_vps.sh` generates a cryptographically random `SWARM_DASHBOARD_PATH` and binds port `80` (or your chosen `--port`):
- Any scanner hitting `http://<VPS_IP>/`, `/docs`, `/static/*`, or `/health` gets a clean **`404 Not Found`**.
- Only your secret URL opens the dashboard, and API/WebSocket calls still require `SWARM_API_TOKEN` (double-layer protection):

```bash
# View your secret dashboard URL slug and API token on the VPS:
ssh <admin>@<VPS_IP> "sudo grep -E '^(SWARM_DASHBOARD_PATH|SWARM_API_TOKEN|SWARM_PORT)=' /opt/swarm/.env"
```
Then open directly in any browser (phone or desktop):
```text
http://<VPS_IP>/<SWARM_DASHBOARD_PATH>
```
Toggle between **EN** and **فارسی** directly in the top bar of the dashboard. *(To rotate the secret path anytime, edit `SWARM_DASHBOARD_PATH` in `/opt/swarm/.env` and run `sudo systemctl restart swarm-hub`.)*

### Step 5 — Install the `swarm-teamwork` Skill in Your Target Project
Run once inside your target project so every AI panel automatically discovers `SKILL.md` and helper scripts:
```bash
python3 scripts/install_skills.py --target /path/to/your-target-project
```
This installs into:
- `.agents/skills/swarm-teamwork/` — **Google Antigravity** (Web & IDE)
- `.gemini/skills/swarm-teamwork/` — **Gemini CLI / Gemini**
- `.muse/skills/swarm-teamwork/` + `muse_web_custom_skill.md` — **Muse AI** (paste `muse_web_custom_skill.md` into Muse Web Custom Skills)
- `.claude/skills/swarm-teamwork/` — **Claude Code**

### Step 6 — Launch Your Multi-Panel AI Team
Open independent chats in **Antigravity Web** and **Muse AI**, attach `swarm_agent_key` (as `id_ed25519`), and paste the ready-to-use English prompts from [`prompts/`](prompts/README.md):

1. **Antigravity Tab 1 (`ag-1` — Coordinator):** [`prompts/01_antigravity_coordinator.md`](prompts/01_antigravity_coordinator.md)
2. **Antigravity Tab 2 & 3 (`ag-2`, `ag-3` — Coder & Verifier):** [`prompts/02_antigravity_coder_verifier.md`](prompts/02_antigravity_coder_verifier.md)
3. **Muse AI Tabs / Schedules (`muse-1`, `muse-2` — Full-Feature Coders):** [`prompts/03_muse_full_coder.md`](prompts/03_muse_full_coder.md)
4. **Claude / Cursor / MCP Agents (Optional):** [`prompts/04_mcp_claude_cursor.md`](prompts/04_mcp_claude_cursor.md)
5. **Antigravity / Gemini Cinema v5 Director & Verifier:** [`prompts/05_gemini_cinema_director.md`](prompts/05_gemini_cinema_director.md)
6. **Muse AI Cinema v5 Cloud Media Worker:** [`prompts/06_muse_cinema_worker.md`](prompts/06_muse_cinema_worker.md)

---

## Dashboard Controls & Teamwork Lifecycle

1. **Wave 0 (Contracts First):** `ag-1` commits the folder skeleton and shared interfaces to `main`, then breaks the Goal into Waves with exclusive `owned_paths`.
2. **Parallel Multi-Panel Coding:** Under default `Save AG` policy, `muse-1..M` shard and code full features + unit tests locally and push each batch in 1 shot, while `ag-2` handles core architecture.
3. **Live `@mention` Board:** Agents ask questions (`@coordinator`), submit bundles (`@verifier`), and receive targeted bug feedback—waking only the mentioned agent.
4. **Verifier Merge Gate:** `ag-3` runs integration tests on every submitted branch before merging to `main` and updating `HANDOFF.md`.
5. **Quota Failover & Role Swap:** If `ag-1` hits quota limits (`quota-exhausted`), the Hub automatically promotes the strongest healthy agent to `Coordinator` with full handoff context. You can also swap any two agents' roles live with 1 click on the dashboard.

---

## Docker Deployment (Alternative)

```bash
cp .env.example .env
# Edit SWARM_API_TOKEN in .env
docker compose -f deploy/docker-compose.yml up -d --build
```

## Running Automated Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=. .venv/bin/pytest -v
```

---

## Cloud Swarm Hub v2.0 — Unlimited Scaling, Reliability & Collaboration

Version 2.0 removes the fixed-size team assumptions of v1. The same low-spec
VPS can now coordinate **10–50+ agents** (and beyond) with no renumbering,
no lost wakeups, and no repository configured on the VPS if you don't want one.

### Unlimited agent scaling

- **`--id auto` zero-numbering:** register with `--id auto` (now the default)
  and the Hub allocates the next sequential ID per provider (`muse-3`,
  `ag-4`, …) atomically — never reuse, never collide, even under concurrent
  registration. Optional `--capabilities a,b` / `--tags x,y` label each node.
- **1-click "+ Add Agent" spawner:** the bilingual dashboard generates a
  ready-to-paste join prompt (provider / role / tier / max-slots / `auto` ID)
  with a copy button — adding the 2nd or the 52nd agent is the same one click.
  The roster has search, role/provider/status filters, compact view, and
  per-node Drain / Remove; tasks are grouped by Wave with progress bars.
- **Ratio-based multi-verifier scaling:** verifiers scale with coders
  (`SWARM_VERIFIER_RATIO=4` ⇒ one verifier slot per 4 coders), and review
  leases are locked so two verifiers never review the same task twice.
- **OpenSSH high concurrency:** the installer tunes `MaxStartups 60:30:200`,
  `MaxSessions 100`, and keepalives *before* the `Match User swarm` block, so
  dozens of simultaneous locked SSH-RPC sessions don't hit connection limits.
- **Persistent 240s SSH long-poll:** `swarm_wait.py --window-seconds 240`
  keeps one SSH session open up to 4 minutes instead of reconnecting every
  25s (~10x fewer SSH auth handshakes at 50+ agents), with jittered
  exponential backoff on drops, `--max-wait` for bounded waits, and
  **targeted wake channels** so only the mentioned/assigned agent wakes.

### Reliability upgrades

- **Two-phase `delivery_id` ack:** every wakeup carries a `delivery_id`;
  the agent acks it (`ack --agent <id> --delivery <id>`, or
  `swarm_wait.py --auto-ack`). If no ack arrives within
  `SWARM_ACK_TIMEOUT_SECONDS`, the Hub rolls the delivery back and
  redelivers — a lost wakeup can no longer strand a task.
- **Stale-node sweep & auto-failover:** nodes silent past
  `SWARM_OFFLINE_SECONDS` (bundle coders: `SWARM_BUNDLE_OFFLINE_SECONDS`)
  are marked offline, their task/review leases released and reassigned;
  a dead coordinator is replaced automatically. `drain` stops new work
  gracefully, `deregister` removes a node entirely.
- **Persistent autonomous Muse loop:** Muse coders run
  `swarm_wait` in the background, start assigned tasks automatically,
  ask questions only to `@coordinator` on the board, report completion,
  and return to waiting — no human prompting between tasks.

### Collaboration upgrades

- **Shared Blackboard:** `context-set` / `context-get` / `context-list` /
  `context-delete` store Wave 0 contracts and shared decisions in the Hub;
  every `pull` drops them into `.muse_context.json` for Muse coders, and
  the dashboard shows/edits them live.
- **Repo-free bundle delivery:** `bundle-get --id <id>` and
  `bundle-apply --id <id> [--dir .]` (path-traversal and `.git` writes are
  rejected before anything is written) let the coordinator fetch and apply
  any submitted bundle even when the VPS has **no repo configured**
  (`pushed: false`). Muse `pull` also falls back to a shallow
  `git clone --depth 1` of the goal repo with locally computed baseline
  hashes, so Muse works repo-free end to end.
- **Safer task batches:** intra-batch symbolic `depends_on` references with
  cycle detection and `owned_paths` overlap validation reject broken waves
  before they are created.
- **Cached/scoped GitSync:** snapshots are LRU-cached and can be scoped with
  `include_paths`; `merge-tree` conflict pre-checks, `repo_info`, and merged
  `swarm/*` branch cleanup keep the VPS repo fast and tidy. Snapshot size is
  capped by `SWARM_MAX_SNAPSHOT_BYTES`.
- **Gate & MCP parity:** every v2 operation exists on all three surfaces —
  REST (`/api/deliveries/ack`, `/api/nodes/{id}/drain`, `/api/bundles/{id}`,
  `/api/context`, `/api/tasks/{id}`, `/api/metrics`, …), the locked SSH gate
  (`ack`, `drain`, `bundle-get`, `context-*`, `task-cancel`, `metrics`), and
  MCP v2.0.0 tools (`ack_delivery`, `drain_node`, `get_bundle`,
  `set_context`, `cancel_task`, `get_metrics`, …). The gate stays a strict
  allowlist: arbitrary shell still exits `126 forbidden`.

### Quickstart: scale to 10–50+ agents

```bash
# 1) Register agents with auto IDs — repeat in as many panels as you like
python3 skills/swarm-teamwork/scripts/swarm_client.py register \
  --id auto --provider muse --tier fast --role coder --max-slots 1 \
  --capabilities python,tests --tags wave2
# -> {"id": "muse-3", ...}   (next panel gets muse-4, ...)

# 2) Or click "+ Add Agent" in the dashboard and paste the generated prompt.

# 3) Each agent waits with the persistent long-poll + auto-ack:
python3 skills/swarm-teamwork/scripts/swarm_wait.py \
  --agent muse-3 --mode single --window-seconds 240 --auto-ack

# 4) Watch the swarm:
python3 skills/swarm-teamwork/scripts/swarm_client.py metrics
python3 skills/swarm-teamwork/scripts/swarm_client.py context-list
```

### Upgrading an existing VPS to v2.0

The installer is idempotent and data-safe (existing DB, token, and dashboard
slug are preserved):

```bash
cd /opt/swarm   # or your existing checkout
git pull
# Optionally wire the target repo (deploy key + clone + auto-push) in one flag:
bash deploy/install_vps.sh --repo-url git@github.com:<OWNER>/<TARGET_REPO>.git
sudo systemctl restart swarm-hub
```

New v2 tunables live in `/opt/swarm/.env` (see `.env.example`):
`SWARM_OFFLINE_SECONDS`, `SWARM_BUNDLE_OFFLINE_SECONDS`,
`SWARM_ACK_TIMEOUT_SECONDS`, `SWARM_VERIFIER_RATIO`,
`SWARM_MAX_SNAPSHOT_BYTES`.
