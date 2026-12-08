# Prompt 00 — Step 1: Full VPS Auto-Bootstrap (Auto-Generates Random Agent Password — Zero Key Attachment Needed for Agents!)

Attach your VPS admin SSH key (`id_ed25519`) **ONLY ONCE** here to bootstrap the VPS, edit ONLY the top `INPUTS` block, and send.
The agent will install Cloud Swarm Hub, auto-generate a strong random SSH password strictly for the locked `swarm` user (enabling `PasswordAuthentication yes` + `ForceCommand` ONLY via `Match User swarm` so `root`/admin stay key-only and agents have zero shell access), verify everything live, and print ready-to-paste **password-based** prompts for all your Antigravity & Muse tabs (no file attachment needed in any agent tab!).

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

=== AUTOMATIC VPS SETUP (DO NOT EDIT BELOW) ===
Fully bootstrap, harden, and verify **Cloud Swarm Hub** on my Linux VPS using the attached admin SSH key (`${SSH_KEY_FILE}`). Configure **random-password Locked SSH-RPC** for the `swarm` user so my future Antigravity & Muse tabs NEVER need an SSH key file attached. Do NOT start the multi-agent `/goal` loop yet—stop cleanly once the VPS is verified and ready:

1. **Configure Admin SSH Access (Bootstrap Only)**:
   - Copy the attached private key `${SSH_KEY_FILE}` to `~/.ssh/vps_admin_key` with `chmod 600`.
   - Verify admin SSH access to `${VPS_ADMIN_USER}@${VPS_IP}`.

2. **Install Cloud Swarm Hub + Auto-Generate Random Agent SSH Password**:
   - Use the connected `cloud-swarm-hub` repository if present in the workspace; otherwise clone `${HUB_REPO_URL}`.
   - Upload the codebase to `/tmp/cloud-swarm-hub` on the VPS and run:
     `bash /tmp/cloud-swarm-hub/deploy/install_vps.sh --host 0.0.0.0 --port ${DASHBOARD_PORT}`
   - Confirm `/etc/ssh/sshd_config.d/99-swarm.conf` was created with `Match User swarm`, `PasswordAuthentication yes`, and `ForceCommand /opt/swarm/bin-swarm-gate` (so ONLY `swarm` allows password auth and has zero shell access; admin/root stay unchanged), and `sshd` reloaded cleanly.
   - Ensure `SWARM_ROUTING_POLICY=${CODING_POLICY}` is set in `/opt/swarm/.env` and restart `swarm-hub.service` if modified.
   - Remove temporary files in `/tmp` on the VPS.

3. **Optional Target Project Repo Mirror (Only If `TARGET_REPO_URL` Is Non-Empty)**:
   - Generate a repo-only SSH Deploy Key on the VPS (`/opt/swarm/.ssh/deploy_key`) for user `swarm`.
   - Print the `.pub` key and give me the exact 1-line command to clone `${TARGET_REPO_URL}` into `/opt/swarm/repo` and enable `SWARM_REPO_DIR=/opt/swarm/repo` + `SWARM_AUTO_PUSH=1` once I add the Deploy Key (with write access) on GitHub.

4. **Run Full Live Verification Using the Generated Random Password**:
   - Read `SWARM_DASHBOARD_PATH`, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD` from `/opt/swarm/.env` on the VPS.
   - Using `SWARM_SSH_PASSWORD` ONLY (NO SSH key!), test via `skills/swarm-teamwork/scripts/swarm_client.py`:
     - `python3 skills/swarm-teamwork/scripts/swarm_client.py --ssh swarm@${VPS_IP} --password "${SWARM_SSH_PASSWORD}" ping` MUST return `{"status": "ok", ...}`.
   - Confirm ForceCommand shell lock works under password auth too: attempting `ls /etc` as `swarm@${VPS_IP}` with `${SWARM_SSH_PASSWORD}` MUST fail with exit code `126` (`forbidden`).
   - Verify externally over HTTP that `/` and `/docs` return `404`, while the secret Dashboard URL (`http://${VPS_IP}/${SWARM_DASHBOARD_PATH}`, or with `:${DASHBOARD_PORT}` if port != 80) returns `200 OK`.

5. **Deliver Clean Handoff & Zero-Attachment Password Prompts for Step 2**:
   - Show my live secret **Dashboard URL**, `SWARM_API_TOKEN`, and `SWARM_SSH_PASSWORD`.
   - Print ready-to-paste English prompts with `${VPS_IP}` and `${SWARM_SSH_PASSWORD}` **already filled in** (requiring ZERO SSH key file uploads!) based on `prompts/01_antigravity_coordinator.md`, `prompts/02_antigravity_coder_verifier.md`, and `prompts/03_muse_full_coder.md` for:
     - Antigravity Tab 1 (`ag-1` — Coordinator)
     - Antigravity Tabs 2 & 3 (`ag-2`, `ag-3` — Coder & Verifier)
     - Muse AI Tabs (`muse-1`, `muse-2` — Full-Feature Coders)
   - Stop here and wait for me to open the Dashboard and start the agents.
```
