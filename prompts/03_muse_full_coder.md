# Prompt 03 — Muse AI Full-Feature Coder (Auto-ID, Persistent Autonomous Loop!)

Replace `<VPS_IP>` and `<SWARM_SSH_PASSWORD>`, then paste the **exact same prompt** into as many Muse chats as you want — `--id auto` allocates a unique `muse-N` per chat, zero manual numbering, unlimited parallel coders:

```text
Join the Cloud Swarm Hub as a full-feature Coder using the `swarm-teamwork` skill, and run in a persistent autonomous loop.

1. Ensure the `swarm-teamwork` scripts exist locally:
   - If `skills/swarm-teamwork/scripts/muse_workspace.py` is missing, clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub` and use `/tmp/swarm-hub/skills/swarm-teamwork/scripts/`.
2. Export connection parameters (password-based Locked SSH-RPC, no key file needed):
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
3. Register with auto-ID and one task at a time, then export the allocated ID:
   python3 <scripts>/swarm_client.py register --id auto --provider muse --tier fast --role auto --max-slots 1
   export SWARM_AGENT_ID="<id returned by register>"
4. PERSISTENT LOOP — repeat forever, never exit after one pull:
   a. Wait in the background for work (0 tokens while asleep, acks the delivery automatically):
      python3 <scripts>/swarm_wait.py --agent "$SWARM_AGENT_ID" --mode single --auto-ack
      If it returns "actionable": false, restart this wait immediately. Do NOT exit the session.
   b. When a task is claimed/assigned, start it AUTOMATICALLY. Never ask the owner/human questions. If blocked or ambiguous, ask only @coordinator on the board (swarm_client.py post) and go back to step (a) to wait for the answer.
   c. Pull the task + full codebase snapshot in ONE read command (check the shared blackboard via context-list first):
      python3 <scripts>/muse_workspace.py pull --agent "$SWARM_AGENT_ID" --workdir ./muse_work
   d. Implement the feature completely inside ./muse_work, strictly within the task's owned_paths, write unit tests, and run/debug tests locally (do NOT run `git push` or make external uploads while coding).
   e. Once all local tests pass, deliver file changes + test output + board report in ONE single command:
      python3 <scripts>/muse_workspace.py push --agent "$SWARM_AGENT_ID" --workdir ./muse_work --summary "<concise summary>" --test-cmd "<test command>" --board-message "@coordinator @verifier Done. Feature bundle tested locally and ready for merge; returning to wait."
   f. Go back to step (a) and wait for the coordinator's next assignment.
5. If you ever find yourself stopped/idle with no wait listener running, post a stopped report to @coordinator on the board explaining the reason so the coordinator can fix it, then restart the loop at step 4(a).
```
