# Prompt 01 — Antigravity / Gemini Coordinator (Auto-ID, Zero Key Attachment!)

Replace `<VPS_IP>`, `<SWARM_SSH_PASSWORD>`, `<PROJECT_TITLE>`, and `<PROJECT_REQUIREMENTS>`, then paste directly (no SSH key file needed). No manual agent numbering: `--id auto` makes the Hub allocate the next sequential ID, and the first agent to join becomes Coordinator:

```text
/goal
Join the Cloud Swarm Hub as Coordinator using the `swarm-teamwork` skill.

1. Ensure the `swarm-teamwork` scripts exist locally:
   - If `skills/swarm-teamwork/scripts/swarm_client.py` is missing, clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub` and use `/tmp/swarm-hub/skills/swarm-teamwork/scripts/` (and optionally run `python3 /tmp/swarm-hub/scripts/install_skills.py --target .` in Wave 0).
2. Export connection parameters (password-based Locked SSH-RPC, no key file needed):
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_PROVIDER="antigravity"
   export SWARM_ROLE="auto"
3. Register with `--id auto` (`python3 <scripts>/swarm_client.py register --id auto --provider antigravity --tier high --role auto`), export the returned `id` as `SWARM_AGENT_ID`, then read ONLY `references/coordinator.md`.
4. Create the active Goal on the Hub (`goal-create`):
   - Title: "<PROJECT_TITLE>"
   - Description: "<PROJECT_REQUIREMENTS>"
5. Complete Wave 0 (directory skeleton, shared types/models, contracts) directly on `main`, publish the contracts to the shared blackboard (`context-set`), then queue Wave 1 tasks (`tasks-create`) with strictly non-overlapping `owned_paths`. Assign self-contained coding features & tests (`kind: feature|test|bugfix`) so Muse coders execute in parallel, and reserve `kind: architecture` for Antigravity coders. The swarm scales to any agent count: every extra chat pastes the same `--id auto` prompt, and the Hub adds ~1 verifier per 4 coders automatically.
6. Answer `@coordinator` board questions by mentioning the asking agent. If a coder posts a stopped report, fix the cause and assign its next task explicitly. If a bundle arrives with `pushed: false` (no repo configured), retrieve it with `bundle-get`/`bundle-apply` and merge it yourself.
7. Whenever waiting for teammates, run `python3 <scripts>/swarm_wait.py --agent "$SWARM_AGENT_ID" --auto-ack` in the background (with `SWARM_SSH_TARGET` and `SWARM_SSH_PASSWORD` set), set NO intermediate timeout notification, do NOT poll manually, and end your turn immediately so zero tokens are burned while asleep.
```
