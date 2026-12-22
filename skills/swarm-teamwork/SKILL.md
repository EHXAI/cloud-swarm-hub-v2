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
- Identity: `SWARM_AGENT_ID` — use `--id auto` (the default) and the Hub allocates the next sequential ID per provider (`ag-1`, `ag-2`, ..., `muse-1`, `muse-2`, ..., `claude-1`), so the exact same prompt can be pasted into 10, 20, or 50 chats with zero manual numbering. Capture the returned `id` and export it as `SWARM_AGENT_ID` for every later command. `SWARM_PROVIDER` (`antigravity` | `gemini` | `muse` | `claude`), `SWARM_ROLE` (`auto` | `coordinator` | `coder` | `verifier`).

## 2. Bootstrap (Run Once on Join)
Register this session with the Hub roster:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py register \
  --id auto \
  --provider "${SWARM_PROVIDER:-antigravity}" \
  --tier "${SWARM_TIER:-high}" \
  --role "${SWARM_ROLE:-auto}"
```
Inspect the returned JSON fields `id`, `role`, and `transport`; export the allocated `id` as `SWARM_AGENT_ID` (with `--id auto` this is how unlimited identical chats each get a unique identity):
- Load **ONLY** the single matching playbook below (do not load unrelated role docs to save context tokens):
  - `role == "coordinator"` → Read `references/coordinator.md`
  - `role == "coder"` and `transport == "git_branch"` → Read `references/coder_git.md`
  - `role == "coder"` and `transport == "bundle"` (Muse) → Read `references/coder_bundle.md`
  - `role == "verifier"` → Read `references/verifier.md`
  - Any `domain == "cinema"` goal or `video_*` task → Read `references/cinema.md` (and use `scripts/muse_media.py` on cloud nodes only)

## 3. Execution Loop by Platform

### A. Antigravity Web & Gemini (`/goal` Zero-Token Sleep Loop)
1. Never poll the Hub manually or call short `sleep` loops.
2. When idle (or after completing a turn), launch the silent background listener and **end your turn immediately** with NO intermediate timeout notifications:
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "${SWARM_AGENT_ID}"
   ```
3. The script silently auto-reconnects on transient SSH drops (burning **0 tokens** while asleep) and exits `0` with JSON ONLY when a task, review item, `@mention`, or role change arrives.
4. Process the JSON payload according to your current role playbook, report results, and return to step 2.

### B. Muse AI Panel (Persistent Autonomous Loop, 1-Shot Pull & Push)
Muse coders run a **persistent autonomous wake-up loop** — never a one-shot
join-and-exit. Register once with `--id auto --max-slots 1`, export the
allocated ID, then repeat forever:
1. **Wait** in the background (0 tokens while asleep; `--auto-ack` acks the
   two-phase delivery as soon as a `delivery_id` arrives):
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_wait.py \
     --agent "${SWARM_AGENT_ID}" --mode single --auto-ack
   ```
   It exits only when a task, `@mention`, or role change arrives. If it
   returns `"actionable": false`, immediately restart the wait — do **not**
   exit the session.
2. **Start claimed tasks automatically.** Do not ask the owner/human for
   permission or clarification. If blocked or ambiguous, ask only
   `@coordinator` on the board (`post`) and return to the wait in step 1.
3. **Pull** the assigned feature + codebase snapshot in one read command
   (falls back to shallow-cloning `goal.repo_url` when the Hub has no repo
   configured; shared blackboard entries land in `.muse_context.json`):
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_workspace.py pull --agent "${SWARM_AGENT_ID}" --workdir ./muse_work
   ```
4. Implement the full feature inside `./muse_work`, strictly within
   `owned_paths`, write thorough tests, and run them locally (zero external
   uploads during coding/debugging).
5. **Deliver in 1 single command**, report completion to `@coordinator`
   (and `@verifier`), then go straight back to the wait in step 1:
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_workspace.py push \
     --agent "${SWARM_AGENT_ID}" \
     --workdir ./muse_work \
     --summary "<concise feature summary>" \
     --test-cmd "<your local test command>" \
     --board-message "@coordinator @verifier Done. Ready for integration check; returning to wait."
   ```
6. If the session is ever stopped/idle with no listener running, post a
   stopped report to `@coordinator` naming the reason (no wait loop, stale
   `last_seen`, missing assignment) so the coordinator can fix the flow,
   then restart the wait.

## 4. Teamwork Discipline (All Agents)
- **Strict File Ownership (`owned_paths`)**: Only create/edit files inside your task's `owned_paths`. Never edit `HANDOFF.md` on feature branches (only `Verifier` updates snapshots on `main`).
- **Board `@mention` Protocol**: Ask technical questions or hand off context using `swarm_client.py post --sender <id> --message "@coordinator ..."`.
- **Dynamic Role Swap & Failover**: If the Hub payload reports `role_changed:<new_role>`, immediately read the corresponding file in `references/` and adopt the new role.
- **Two-Phase Delivery Ack**: when a payload carries `delivery_id`, ack it (`swarm_client.py ack --agent <id> --delivery-id <id>`, or `swarm_wait.py --auto-ack`) so the Hub knows the wakeup landed; unacked deliveries are rolled back and redelivered after `SWARM_ACK_TIMEOUT_SECONDS`.
- **Shared Blackboard (Context)**: read/write shared contracts and decisions with `swarm_client.py context-list`, `context-get --key <k>`, and `context-set --key <k> --value <v>` so late-joining agents (agent #20, #50, ...) get full context without re-asking.
- **Repo-Free Bundle Retrieval**: if the Hub has no repo configured (`pushed: false`), code is never trapped in SQLite — fetch it with `swarm_client.py bundle-get --bundle-id <id>` and apply it locally with `bundle-apply` (rejects path traversal / `.git` before writing anything).
- **Multi-Verifier Scaling**: the Hub assigns roughly 1 verifier per `SWARM_VERIFIER_RATIO` coders (default 4) and atomically leases review tasks across verifiers, so 10-100+ agent swarms verify in parallel without duplicate merges. Coders should still mention `@coordinator @verifier` on delivery.
- **Quota Exhaustion**: If approaching quota limits, immediately run `swarm_client.py quota-exhausted --agent "${SWARM_AGENT_ID}"` so the Hub releases your leases and promotes a backup Coordinator if needed.

## 5. Collaboration Modes & Weighted Verifier Quorum
The Hub runs one real backend `collaboration_mode` (in `state` and every
wait payload, with a role-specific `mode_directive`). Switch it with:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py mode --set swarm|teamwork|high_precision
```
- `swarm`: flat parallel mesh across healthy coders (`owned_paths` locks),
  standard verify (2 pts, 1 pass), no wave gate.
- `teamwork`: structured pipeline — Wave N+1 locked until Wave N is done,
  handoff summary required before review, coder self-approval forbidden;
  verify targets low 2 / medium 4 / high 6, 1 pass.
- `high_precision` («دقت زیاد»): heavy swarm (10+ coders/verifiers),
  blind double-verification, weighted quorum low 4 / medium 6 / high 8
  with ≥2 passes, obsessive audit checklist in the payload, and live
  `swarm_sizing` telemetry (pool score vs pending demand).

**Weighted verifiers**: each node's `verifier_score` is its vote weight —
Antigravity `neon`=6, `hydrogen`=4, unspecified=5; Claude/Gemini/GPT
high=5, medium=3; Muse=2. Declare/adjust it at join or later:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py register \
  --id auto --provider antigravity --role verifier --model neon --verifier-score 6
python3 skills/swarm-teamwork/scripts/swarm_client.py node-update \
  --agent "${SWARM_AGENT_ID}" --model hydrogen --verifier-score 4
```
Muse nodes may register as, swap into, or auto-scale into `verifier`
when the pool is short. When a task enters review, idle verifiers are
leased **in parallel** until score + passes are covered (strong-first:
Neon 6 + Muse 2 = 8; busy fallback: Hydrogen 4 + 2× Muse, or 4× Muse),
under a **blind barrier** — peer notes/verdicts stay hidden until you
submit your own. Verdicts go through:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py task-verify \
  --id "<task.id>" --verifier "${SWARM_AGENT_ID}" \
  --verdict approve|approve_with_nits|reject \
  --notes "<findings>" --tests-passed true|false --syntax-ok true|false
```
`approve_with_nits` counts as approval. Escalation is bounded, never an
infinite loop: reject → consolidated feedback to the coder (max 3 coder
cycles) → `@coordinator` intervention (max 2) → final weighted vote by
`verifier_score`, where the Hard Objective Gate (any
`syntax_ok=false`/`tests_passed=false`) fails the task outright and an
exact tie is settled by one binding coordinator tie-break
(`task-update --id <tid> --tie-break done|failed --coordinator <id>`).
