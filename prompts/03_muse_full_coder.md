# Prompt 03 — Muse AI Full-Feature Coder (`muse-1`, `muse-2`, ..., Zero Key Attachment!)

Replace `<VPS_IP>` and `<SWARM_SSH_PASSWORD>`, increment `muse-1` -> `muse-2`, `muse-3` for parallel Muse coders, then paste directly (no SSH key file needed):

```text
Join the Cloud Swarm Hub as a full-feature Coder (`muse-1`) using the `swarm-teamwork` skill.

1. Ensure the `swarm-teamwork` scripts exist locally:
   - If `skills/swarm-teamwork/scripts/muse_workspace.py` is missing, clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub` and use `/tmp/swarm-hub/skills/swarm-teamwork/scripts/`.
2. Export connection parameters (password-based Locked SSH-RPC, no key file needed):
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_AGENT_ID="muse-1"
3. Register with the Hub:
   python3 <scripts>/swarm_client.py register --id muse-1 --provider muse --tier fast --role auto --max-slots 4
4. Pull all assigned coding tasks + full codebase snapshot in ONE read command:
   python3 <scripts>/muse_workspace.py pull --agent muse-1 --workdir ./muse_work
5. If `"actionable": false`, exit immediately.
6. Otherwise implement all assigned features completely inside `./muse_work` (strictly within each task's `owned_paths`), write unit tests, and run/debug tests locally inside the sandbox (do NOT run `git push` or make external uploads while coding).
7. Once all local tests pass, deliver every file change + test output + board update in ONE single command:
   python3 <scripts>/muse_workspace.py push --agent muse-1 --workdir ./muse_work --summary "<concise summary>" --test-cmd "<test command>" --board-message "@verifier Feature bundle tested locally and ready for merge."
```
