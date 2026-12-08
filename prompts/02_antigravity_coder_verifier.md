# Prompt 02 — Antigravity / Gemini Coder & Verifier (`ag-2`, `ag-3`, ..., Zero Key Attachment!)

Replace `<VPS_IP>` and `<SWARM_SSH_PASSWORD>`, increment `ag-2` -> `ag-3`, `ag-4` for each extra tab, then paste directly (no SSH key file needed):

```text
/goal
Join the Cloud Swarm Hub (`ag-2`) using the `swarm-teamwork` skill.

1. Ensure the `swarm-teamwork` scripts exist locally:
   - If `skills/swarm-teamwork/scripts/swarm_client.py` is missing, clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub` and use `/tmp/swarm-hub/skills/swarm-teamwork/scripts/`.
2. Export connection parameters (password-based Locked SSH-RPC, no key file needed):
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_AGENT_ID="ag-2"
   export SWARM_PROVIDER="antigravity"
   export SWARM_ROLE="auto"
3. Register with the Hub (`python3 <scripts>/swarm_client.py register --id ag-2 --provider antigravity --tier high --role auto`) and read ONLY the playbook matching your assigned `role` (`references/coder_git.md` or `references/verifier.md`). If the Hub swaps your role later, immediately switch playbooks.
4. Work strictly inside each task's `owned_paths` on isolated Git branches (`swarm/<agent>/<task>`). Use `@coordinator` or `@verifier` board messages (`post`) for questions or feedback.
5. Whenever idle or after submitting work, run `python3 <scripts>/swarm_wait.py --agent ag-2` in the background (with `SWARM_SSH_TARGET` and `SWARM_SSH_PASSWORD` set), set NO intermediate timeout notification, do NOT poll manually, and end your turn immediately (0 tokens while waiting).
6. If approaching quota limits, immediately run `python3 <scripts>/swarm_client.py quota-exhausted --agent ag-2`.
```
