# Prompt 00 — Step 1: Full VPS Auto-Bootstrap — Cloud Swarm Hub v2.0 (Random Agent Password + High-Concurrency SSH — Zero Key Attachment Needed for Agents!)

Attach your VPS admin SSH key (`id_ed25519`) **ONLY ONCE** here to bootstrap the VPS, edit ONLY the top `INPUTS` block, and send.
The agent will install/upgrade Cloud Swarm Hub v2.0, auto-generate a strong random SSH password strictly for the locked `swarm` user (enabling `PasswordAuthentication yes` + `ForceCommand` ONLY via `Match User swarm` with high-concurrency OpenSSH limits for 50–100+ parallel agents), verify everything live, and print ready-to-paste `--id auto` **password-based** prompts for all your Antigravity, Muse, and MCP tabs (no file attachment needed in any agent tab!).

```text
=== INPUTS (EDIT ONLY THIS BLOCK) ===
VPS_IP: <YOUR_VPS_IP>
VPS_ADMIN_USER: <YOUR_VPS_SSH_USER>
SSH_KEY_FILE: id_ed25519
DASHBOARD_PORT: 80
CODING_POLICY: save_ag
HUB_REPO_URL: https://github.com/EHXAI/cloud-swarm-hub-v2.git
TARGET_REPO_URL: ""
=====================================

=== AUTOMATIC VPS SETUP — CLOUD SWARM HUB v2.0 (DO NOT EDIT BELOW) ===
Fully bootstrap/upgrade, harden, and verify **Cloud Swarm Hub v2.0** on my Linux VPS using the attached admin SSH key (`${SSH_KEY_FILE}`). Configure **random-password Locked SSH-RPC** for the `swarm` user (plus high-concurrency OpenSSH limits for 50–100+ parallel agents) so my future Antigravity, Muse, and MCP tabs NEVER need an SSH key file attached and NEVER need manual agent numbering (`--id auto`). Do NOT start the multi-agent `/goal` loop yet—stop cleanly once the VPS is verified and ready:

1. **Configure Admin SSH Access (Bootstrap Only)**:
   - Copy the attached private key `${SSH_KEY_FILE}` to `~/.ssh/vps_admin_key` with `chmod 600`.
   - Verify admin SSH access to `${VPS_ADMIN_USER}@${VPS_IP}`.

2. **Install / Upgrade Cloud Swarm Hub v2.0 + High-Concurrency SSH Hardening**:
   - Clone `${HUB_REPO_URL}` (branch `main`), upload the codebase to `/tmp/cloud-swarm-hub-v2` on the VPS, and run:
     - If `TARGET_REPO_URL` is empty:
       `bash /tmp/cloud-swarm-hub-v2/deploy/install_vps.sh --host 0.0.0.0 --port ${DASHBOARD_PORT}`
     - If `TARGET_REPO_URL` is non-empty:
       `bash /tmp/cloud-swarm-hub-v2/deploy/install_vps.sh --host 0.0.0.0 --port ${DASHBOARD_PORT} --repo-url "${TARGET_REPO_URL}"`
   - Confirm `/etc/ssh/sshd_config.d/99-swarm.conf` has global `MaxStartups 60:30:200`, `MaxSessions 100`, `ClientAliveInterval 30`, `ClientAliveCountMax 6` placed **BEFORE** `Match User swarm` (with `PasswordAuthentication yes` and `ForceCommand /opt/swarm/bin-swarm-gate`), and confirm `sshd -t` + reload succeeded cleanly.
   - Ensure `SWARM_ROUTING_POLICY=${CODING_POLICY}` and `SWARM_SSH_TARGET=swarm@${VPS_IP}` are set in `/opt/swarm/.env` (deduplicated) and restart `swarm-hub.service` if modified. (Note: any existing `/opt/swarm/data/swarm.db` will auto-migrate from v1 to v2 in place.)
   - Remove temporary files in `/tmp/cloud-swarm-hub-v2` on the VPS.

3. **Optional Target Project Repo Mirror (Only If `TARGET_REPO_URL` Is Non-Empty)**:
   - Print `/opt/swarm/.ssh/deploy_key.pub` so I can add it under GitHub `Settings → Deploy keys` with **Allow write access**.
   - If the initial clone in step 2 couldn't authenticate yet, give me the exact 1-line retry command to clone `${TARGET_REPO_URL}` into `/opt/swarm/repo` and restart `swarm-hub.service`.

4. **Run Full Live v2.0 Verification Using the Generated Random Password**:
   - Read `SWARM_DASHBOARD_PATH`, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD` from `/opt/swarm/.env` on the VPS.
   - Using `SWARM_SSH_PASSWORD` ONLY (NO SSH key!), test via the v2 `skills/swarm-teamwork/scripts/swarm_client.py`:
     - `ping` MUST return `{"status": "ok", "version": "2.0.0", ...}`.
     - `metrics` and `context-list` MUST return valid JSON (confirming v2 gate + DB auto-migration).
   - Confirm ForceCommand shell lock works under password auth too: attempting `ls /etc` as `swarm@${VPS_IP}` with `${SWARM_SSH_PASSWORD}` MUST fail with exit code `126` (`forbidden`).
   - Verify externally over HTTP that `/` and `/docs` return `404`, while the secret Dashboard URL (`http://${VPS_IP}/${SWARM_DASHBOARD_PATH}`, or with `:${DASHBOARD_PORT}` if port != 80) returns `200 OK` and serves the v2 Dashboard (with the `+ Add Agent` modal).

5. **Deliver Clean Handoff & Unlimited `--id auto` Zero-Attachment Prompts**:
   - Show my live secret **Dashboard URL**, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD`.
   - Print ready-to-paste English prompts with `${VPS_IP}` and `${SWARM_SSH_PASSWORD}` **already filled in** (pointing script clones to `${HUB_REPO_URL}`, using `--id auto` and `--auto-ack`, requiring ZERO SSH key uploads and ZERO manual numbering!) based on the v2 `prompts/` files:
     - **Antigravity Coordinator prompt** (`prompts/01_antigravity_coordinator.md`)
     - **Antigravity Unlimited Coder / Verifier prompt** (`prompts/02_antigravity_coder_verifier.md` — same prompt pasteable into as many tabs as I want; auto-scales Verifiers via `SWARM_VERIFIER_RATIO=4`)
     - **Muse Unlimited Autonomous Coder prompt** (`prompts/03_muse_full_coder.md` — persistent `swarm_wait.py --auto-ack` loop, same prompt pasteable into as many Muse tabs as I want)
   - Remind me I can also click **`+ Add Agent`** inside the live Dashboard anytime to generate prompts for additional Antigravity, Muse, or Claude/MCP agents.
   - Stop here and wait for me to open the Dashboard and start the agents.
```
