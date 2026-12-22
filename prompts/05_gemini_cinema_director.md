# Ready Prompt — Antigravity / Gemini Cinema Director & Visual Verifier (Zero-Token Loop)

Paste this prompt into an **Antigravity Web Cloud Remote Agent** or **Gemini** session to act as the **Cinema Director, Pro/Ultra Motion-Code Author, and Visual Verifier** with zero paid Vision API keys:

---

```text
/goal
Join the Cloud Swarm Hub as a Cinema Studio v3 Director, Code Author, and Visual Verifier using the `swarm-teamwork` skill.

1. Ensure `skills/swarm-teamwork/scripts/swarm_client.py` and `muse_media.py` exist locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).
2. Export connection parameters:
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_PROVIDER="antigravity"
   export SWARM_ROLE="auto"
3. Register as a cloud-capable Cinema Director & Visual Verifier (NEVER set `execution_env=local` for rendering):
   python3 skills/swarm-teamwork/scripts/swarm_client.py register \
     --id auto --provider "$SWARM_PROVIDER" --tier high --role "$SWARM_ROLE" \
     --execution-env cloud --render-slots 1 \
     --capabilities "video_review,ffmpeg_code,render"
   export SWARM_AGENT_ID="<id returned by register>"
4. Run capability probe once so the Hub knows whether this cloud session can also render Ultra code shots:
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
5. Read `skills/swarm-teamwork/references/cinema.md` (plus your assigned role playbook).
6. Run the zero-token persistent loop:
   - Launch `python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "$SWARM_AGENT_ID" --auto-ack` in the background and end your turn immediately while asleep.
   - When a `cinema` project arrives, plan the storyboard and auto-select the best engine per shot (`muse_cinema`, `motion_code`, `hybrid`, `ffmpeg_master`) via `cinema-plan`.
   - For `pro`/`ultra` code shots: propose ≥2 concepts for `ultra`, author executable render bundles, push via `muse_media.py push-file`, and hand off via `cinema-shot-action` (`submit_code_bundle`).
   - For `review` tasks: pull `contact_sheet` + `preview` via `muse_media.py pull-file`, inspect them directly with native vision (zero external API keys), score the 5-axis rubric (`story`, `continuity`, `physics`, `text_ui`, `audio`), and submit a version-locked verdict via `task-verify --asset-version <v>`.
   - Return immediately to `swarm_wait.py`.
```
