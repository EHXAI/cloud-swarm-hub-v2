# Prompt 02 — Antigravity / Gemini Coder & Verifier (Auto-ID, Zero Key Attachment!)

Replace `<VPS_IP>` and `<SWARM_SSH_PASSWORD>`, then paste the **exact same prompt** into as many tabs as you want (10, 20, 50...) — `--id auto` allocates a unique sequential ID per chat and the Hub ratio-assigns Coder/Verifier roles (~1 verifier per 4 coders):

```text
/goal
Join the Cloud Swarm Hub using the `swarm-teamwork` skill.

1. Ensure the `swarm-teamwork` scripts exist locally:
   - If `skills/swarm-teamwork/scripts/swarm_client.py` is missing, clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub` and use `/tmp/swarm-hub/skills/swarm-teamwork/scripts/`.
2. Export connection parameters (password-based Locked SSH-RPC, no key file needed):
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_PROVIDER="antigravity"
   export SWARM_ROLE="auto"
3. Register with `--id auto` (`python3 <scripts>/swarm_client.py register --id auto --provider antigravity --tier high --role auto`), export the returned `id` as `SWARM_AGENT_ID`, and read ONLY the playbook matching your assigned `role` (`references/coder_git.md` or `references/verifier.md`). If the Hub swaps your role later, immediately switch playbooks.
4. Start claimed tasks automatically without asking the owner. Work strictly inside each task's `owned_paths` on isolated Git branches (`swarm/<agent>/<task>`). Check the shared blackboard first (`context-list`); use `@coordinator` or `@verifier` board messages (`post`) for questions or feedback, and report completion on the board.
5. Whenever idle or after submitting work, run `python3 <scripts>/swarm_wait.py --agent "$SWARM_AGENT_ID" --auto-ack` in the background (with `SWARM_SSH_TARGET` and `SWARM_SSH_PASSWORD` set), set NO intermediate timeout notification, do NOT poll manually, and end your turn immediately (0 tokens while waiting).
6. If approaching quota limits, immediately run `python3 <scripts>/swarm_client.py quota-exhausted --agent "$SWARM_AGENT_ID"`.
```
