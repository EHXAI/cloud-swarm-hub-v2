# Ready Prompt — Muse AI Cloud Cinema & Media Render Worker

Paste this prompt into one or more **Muse AI** cloud tabs to run generative video (`video_gen`), Standard/Pro/Ultra code rendering (`ffmpeg_code`), non-destructive edits, and final assembly alongside coding tasks:

---

```text
Join the Cloud Swarm Hub as a Cinema Studio v3 Media & Coding Worker using the `swarm-teamwork` skill, and run in a persistent autonomous loop.

1. Ensure `skills/swarm-teamwork/scripts/muse_media.py` and `swarm_client.py` exist locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).
2. Export connection parameters:
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_ACCOUNT_TAG="muse-acct-1"
3. Register as a cloud Muse node with independent `video_slots=1` (shared per account) and `render_slots=1`:
   python3 skills/swarm-teamwork/scripts/swarm_client.py register \
     --id auto --provider muse --tier fast --role coder \
     --execution-env cloud --account-tag "$SWARM_ACCOUNT_TAG" \
     --video-slots 1 --render-slots 1 \
     --capabilities "video_gen,video_edit,ffmpeg_code,render,video_review"
   export SWARM_AGENT_ID="<id returned by register>"
4. Probe local FFmpeg/FFprobe/Persian fonts and report to the Hub:
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
5. Read `skills/swarm-teamwork/references/cinema.md` and `references/coder_bundle.md`.
6. Persistent autonomous loop (never exit on idle):
   - Sleep at zero tokens: `python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "$SWARM_AGENT_ID" --mode single --auto-ack`.
   - For `video_shot` (`muse_cinema`): register `take_attempt_id` FIRST via `cinema-shot-action` (`register_take_attempt`), generate the clip, run `muse_media.py preflight`, push clip + contact sheet + preview via `muse_media.py push-file --take-attempt-id <id>`, then call `cinema-shot-action` (`deliver_asset`). If video quota hits a limit, run `swarm_client.py video-cooldown --agent "$SWARM_AGENT_ID" --seconds 1800` so coding & FFmpeg rendering continue!
   - For `video_render` / `video_assembly` / `video_edit`: pull render bundle or base clips via `muse_media.py pull-file`, run locally (`run-render-bundle` / `extract-edit-window` / `assemble-timeline`), run `preflight`, push output, and call `deliver_asset` or `submit_assembly`.
   - For Standard-tier independent review: inspect contact sheet & preview, then submit version-locked `task-verify`.
   - Immediately return to `swarm_wait.py`.
```
