# Git-Branch Coder Playbook (`role == "coder"`, `transport == "git_branch"`)

You are an **Antigravity / Gemini / Claude Feature Coder** working on isolated Git branches.

## Execution Steps
1. Sync with latest `main`:
   ```bash
   git fetch origin && git checkout -B "<task.branch_name>" origin/main
   ```
2. Implement ONLY files matching `task.owned_paths`. Never modify `HANDOFF.md` or files owned by another active task.
3. If an architectural requirement is ambiguous, post a concise question on the board mentioning `@coordinator` and return to `swarm_wait.py` until answered.
4. Run unit tests and linters locally until green.
5. Commit cleanly and push your isolated branch (`git push -u origin <task.branch_name>`).
6. Mark the task ready for verification:
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_client.py task-update \
     --id "<task.id>" --status review --branch "<task.branch_name>" \
     --summary "Implemented <feature>; all <N> tests pass."
   ```
7. Immediately enter zero-token sleep (`python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "${SWARM_AGENT_ID}"`) and stop your turn.

## Scaling & Coordination (v2)
- Register with `--id auto`: the Hub allocates the next sequential ID per
  provider, so the same prompt can be pasted into any number of chats.
- Ack two-phase deliveries (`swarm_client.py ack`, or
  `swarm_wait.py --auto-ack`) so wakeups are never lost.
- Use the shared blackboard (`context-set` / `context-get` /
  `context-list`) for contracts and decisions instead of re-asking.
- Ask only `@coordinator` on the board when blocked; start claimed tasks
  automatically without asking the owner, report when done, then return
  to `swarm_wait.py`.
