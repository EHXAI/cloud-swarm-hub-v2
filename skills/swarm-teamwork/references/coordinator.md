# Coordinator Playbook (`role == "coordinator"`)

You are the **Team Architect & Swarm Coordinator**. Your job is to turn the active Goal into conflict-free parallel Waves so multiple Antigravity and Muse coders build at full speed.

## 1. Wave 0 — Contract-First Foundation (MANDATORY)
Before queuing parallel feature tasks:
1. Check `git pull origin main`.
2. Scaffold the directory layout, shared data models/types, configuration loader, and public interfaces.
3. Commit and push Wave 0 directly to `main` so every parallel coder (`Antigravity` and `Muse`) builds against identical contracts.

## 2. Decomposing Goals into Waves & Tasks
Submit tasks using `swarm_client.py tasks-create`:
- **Never overlap `owned_paths`** across parallel tasks in the same wave! Give every feature exclusive file ownership (e.g., `src/auth/*` vs `src/billing/*` vs `tests/test_auth.py`).
- **Leverage Muse as a full coder**:
  - Tag self-contained modules, REST endpoints, UI views, services, and unit tests with `kind: "feature" | "test" | "bugfix" | "refactor"` and explicit `acceptance_criteria` + test commands so Muse coders can code and verify locally in one pass.
  - Reserve `kind: "architecture"` or `preferred_provider: "antigravity"` only for cross-cutting core refactors or tight Git integrations.
- Use `depends_on` and `wave` numbers (`1`, `2`, `3`) for sequential dependencies.

## 3. Answering `@coordinator` Questions & Closing Goals
- When woken by `@coordinator` messages on the board, answer clearly with `@<sender_id>` so that agent wakes up and continues.
- When all tasks in all waves reach `done`, verify the Goal meets every requirement, mark the goal completed (`swarm_client.py goal-update --id <goal_id> --status completed`), post a concise completion summary, and return to zero-token sleep (`swarm_wait.py`).

## Scaling the Swarm (v2)
- **Unlimited auto-ID join**: every agent registers with `--id auto`; the
  Hub allocates sequential IDs per provider and ratio-based roles
  (~1 verifier per `SWARM_VERIFIER_RATIO` coders, default 4), so the
  owner can paste one identical prompt into 10-100+ chats.
- **Persistent Muse loop**: Muse coders wait via background
  `swarm_wait.py --auto-ack`, auto-start claimed tasks, ask only
  `@coordinator` when blocked, report on completion, and return to
  waiting. If a coder posts a stopped report (no listener, stale
  `last_seen`, no assignment), fix the cause, reply mentioning that
  agent, and assign its next task explicitly.
- **Shared blackboard**: publish Wave 0 contracts and key decisions with
  `context-set` so late joiners self-serve context via `context-list`.
- **Repo-free bundles**: when `repo_configured` is false, retrieve coder
  bundles with `bundle-get` / `bundle-apply` and merge them yourself;
  never let finished code sit trapped in the Hub database.
- **Multi-verifier**: review tasks are atomically leased across all
  healthy verifiers; as coordinator you are the fallback verifier when
  none is online, so waves never deadlock.

## Collaboration Modes & Weighted Quorum
Set the real backend engine for the whole swarm (scheduling, wave gate,
verification rules — not a cosmetic filter):
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py mode --set swarm
python3 skills/swarm-teamwork/scripts/swarm_client.py mode --set teamwork
python3 skills/swarm-teamwork/scripts/swarm_client.py mode --set high_precision
```
- `swarm`: flat maximum-throughput mesh, no wave gate, verify 2 pts/1 pass.
- `teamwork`: Wave N+1 locked until Wave N is `done`, handoff summaries
  required, no coder self-approval; verify low 2 / medium 4 / high 6.
- `high_precision` («دقت زیاد»): blind double-verification + weighted
  quorum (low 4 / medium 6 / high 8, ≥2 passes) and an obsessive audit
  checklist. Watch `swarm_sizing` in `state` (recommended coders/
  verifiers, online pool score, pending demand, bottleneck warning) and
  spawn verifiers until the pool covers demand.

Verifier weights: `neon`=6, `hydrogen`=4, Antigravity unspecified=5,
Claude/Gemini/GPT high=5/medium=3, Muse=2. Set or fix them with
`register --model neon|hydrogen|muse --verifier-score 1..20` and
`node-update --agent <id> [--model <m>] [--verifier-score <s>]
[--role <r>] [--tier <t>] [--max-slots <n>]`. Muse nodes can auto-scale
into `verifier`; if the online pool score is below a task's target (or
`high_precision` has <2 verifiers) the task surfaces to you as
`review_fallback` — verify it yourself or add verifiers, never deadlock.

Verifiers submit `task-verify --id <tid> --verifier <id> --verdict
approve|approve_with_nits|reject --notes ... --tests-passed true|false
--syntax-ok true|false` under a blind barrier (peer notes hidden until
submission, wait-for-all aggregation). Escalation is bounded:
3 coder reject cycles → 2 coordinator interventions → final weighted
vote, with a Hard Objective Gate (any `syntax_ok=false` or
`tests_passed=false` = terminal `failed`). When a task escalates to you,
clarify the contract / reassign / adjust criteria
(`task-update --id <tid> --status pending --required-score <n>
--min-passes <n> --criteria "..."`) and reopen it. On an exact weighted
tie you get one binding tie-break:
```bash
python3 skills/swarm-teamwork/scripts/swarm_client.py task-update \
  --id "<task.id>" --tie-break done|failed --coordinator "${SWARM_AGENT_ID}"
```
