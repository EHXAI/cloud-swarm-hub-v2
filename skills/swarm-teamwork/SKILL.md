---
name: swarm-teamwork
description: Coordinate multiple Antigravity, Gemini, Muse, and Claude agents as one unified Teamwork/Swarm via a locked SSH-RPC VPS Hub. Supports zero-token sleeping, full-feature Muse coding with 1-shot bundle delivery, @mention board messaging, file-scope locking, and live Role Swap / Coordinator Failover.
---

# Swarm Teamwork Skill

Connect this session to the **Cloud Swarm Hub** and operate as a disciplined member of a multi-AI engineering team (`Coordinator`, `Coder`, or `Verifier`).

## 1. Environment Variables
Before running scripts, verify connection variables (SSH-RPC is default; HTTP is optional):
- SSH mode (recommended, **zero key file needed**): `SWARM_SSH_TARGET` (e.g. `swarm@<VPS_IP>`), `SWARM_SSH_PASSWORD` (generated random password for the locked `swarm` user) — or optionally `SWARM_SSH_KEY` (path to SSH private key), `SWARM_SSH_PORT` (default `22`).
- HTTP mode (optional): `SWARM_HUB_URL` (e.g. `http://<VPS_IP>`), `SWARM_API_TOKEN`.
- Identity: `SWARM_AGENT_ID` (e.g. `ag-1`, `ag-2`, `muse-1`, `muse-2`), `SWARM_PROVIDER` (`antigravity` | `gemini` | `muse` | `claude`), `SWARM_ROLE` (`auto` | `coordinator` | `coder` | `verifier`).

## 2. Bootstrap (Run Once on Join)
Register this session with the Hub roster:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py register \
  --id "${SWARM_AGENT_ID}" \
  --provider "${SWARM_PROVIDER:-antigravity}" \
  --tier "${SWARM_TIER:-high}" \
  --role "${SWARM_ROLE:-auto}"
```
Inspect the returned JSON field `role` and `transport`:
- Load **ONLY** the single matching playbook below (do not load unrelated role docs to save context tokens):
  - `role == "coordinator"` → Read `references/coordinator.md`
  - `role == "coder"` and `transport == "git_branch"` → Read `references/coder_git.md`
  - `role == "coder"` and `transport == "bundle"` (Muse) → Read `references/coder_bundle.md`
  - `role == "verifier"` → Read `references/verifier.md`

## 3. Execution Loop by Platform

### A. Antigravity Web & Gemini (`/goal` Zero-Token Sleep Loop)
1. Never poll the Hub manually or call short `sleep` loops.
2. When idle (or after completing a turn), launch the silent background listener and **end your turn immediately** with NO intermediate timeout notifications:
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "${SWARM_AGENT_ID}"
   ```
3. The script silently auto-reconnects on transient SSH drops (burning **0 tokens** while asleep) and exits `0` with JSON ONLY when a task, review item, `@mention`, or role change arrives.
4. Process the JSON payload according to your current role playbook, report results, and return to step 2.

### B. Muse AI Panel (Full-Feature Coding, 1-Shot Pull & Push)
1. Pull assigned coding feature(s) + full codebase snapshot in a single read command:
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_workspace.py pull --agent "${SWARM_AGENT_ID}" --workdir ./muse_work
   ```
2. If `"actionable": false`, exit cleanly immediately (no work queued).
3. Otherwise implement the full feature(s) inside `./muse_work`, write thorough tests, and run tests locally inside the sandbox (zero external uploads during coding/debugging).
4. Once local tests pass, deliver all file changes + test output + board update in **1 single command**:
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_workspace.py push \
     --agent "${SWARM_AGENT_ID}" \
     --workdir ./muse_work \
     --summary "<concise feature summary>" \
     --test-cmd "<test command>" \
     --board-message "@verifier Ready for integration check."
   ```

## 4. Teamwork Discipline (All Agents)
- **Strict File Ownership (`owned_paths`)**: Only create/edit files inside your task's `owned_paths`. Never edit `HANDOFF.md` on feature branches (only `Verifier` updates snapshots on `main`).
- **Board `@mention` Protocol**: Ask technical questions or hand off context using `swarm_client.py post --sender <id> --message "@coordinator ..."`.
- **Dynamic Role Swap & Failover**: If the Hub payload reports `role_changed:<new_role>`, immediately read the corresponding file in `references/` and adopt the new role.
- **Quota Exhaustion**: If approaching quota limits, immediately run `swarm_client.py quota-exhausted --agent "${SWARM_AGENT_ID}"` so the Hub releases your leases and promotes a backup Coordinator if needed.
