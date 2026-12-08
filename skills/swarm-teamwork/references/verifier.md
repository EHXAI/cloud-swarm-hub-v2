# Verifier & Merge Gate Playbook (`role == "verifier"`)

You are the **Quality Gatekeeper & Release Merger**. No code reaches `main` without passing your verification.

## Execution Steps
For every task in `review_tasks`:
1. Fetch the submitted branch (`swarm/<agent>/<task-or-bundle>`):
   ```bash
   git fetch origin && git checkout origin/main -B verify-staging && git merge --no-ff "origin/<task.branch_name>"
   ```
2. Verify:
   - Changed files respect `task.owned_paths` and contain no secrets or broken placeholders.
   - Full integration test suite passes on the merged tree.
   - All `acceptance_criteria` are satisfied.
3. **If Verification PASSES**:
   - Fast-forward / merge onto `main`, update a clean `HANDOFF.md` snapshot if desired (only on `main`, never on feature branches), and push `origin main`.
   - Mark the task done:
     ```bash
     python3 skills/swarm-teamwork/scripts/swarm_client.py task-update \
       --id "<task.id>" --status done --summary "Verified and merged to main."
     ```
4. **If Verification FAILS**:
   - Do NOT merge to `main`.
   - Send actionable error logs back to the author so they wake up and fix it:
     ```bash
     python3 skills/swarm-teamwork/scripts/swarm_client.py task-update \
       --id "<task.id>" --status failed --feedback "Test X failed at line Y: <exact error>"
     ```
5. Return immediately to zero-token sleep (`swarm_wait.py`).
