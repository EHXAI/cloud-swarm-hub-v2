# Prompt 00 — Step 1: Full VPS Auto-Bootstrap — Cloud Swarm Hub + Swarm Cinema Architecture v5 (Zero Key Attachment Needed for Agents!)

Attach your VPS admin SSH key (`id_ed25519`) **ONLY ONCE** here to bootstrap the VPS (plus `cloud-swarm-hub-v2-cinema-v5.zip` if installing from the local zip before pushing to GitHub), edit ONLY the top `INPUTS` block, and send.
The agent will install/upgrade **Cloud Swarm Hub + Swarm Cinema Architecture v5**, auto-generate a strong random SSH password strictly for the locked `swarm` user (enabling `PasswordAuthentication yes` + `ForceCommand` ONLY via `Match User swarm` with high-concurrency OpenSSH limits for 50–100+ parallel agents), verify zero-VPS rendering & v5 budget/control endpoints live, and print ready-to-paste `--id auto` **password-based** prompts for all your Antigravity/Gemini, Muse (coding + cinema), and MCP tabs.

```text
=== INPUTS (EDIT ONLY THIS BLOCK) ===
VPS_IP: <YOUR_VPS_IP>
VPS_ADMIN_USER: <YOUR_VPS_SSH_USER>
SSH_KEY_FILE: id_ed25519
DASHBOARD_PORT: 80
CODING_POLICY: save_ag
HUB_ZIP_FILE: cloud-swarm-hub-v2-cinema-v5.zip
HUB_REPO_URL: https://github.com/EHXAI/cloud-swarm-hub-v2.git
HUB_BRANCH: feat/cinema-architecture-v5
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
     - If `${HUB_ZIP_FILE}` is attached/present locally, unpack it and upload its extracted codebase to `/tmp/cloud-swarm-hub-v2` on the VPS.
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
