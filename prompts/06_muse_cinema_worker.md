# Ready Prompt — Muse AI Cloud Cinema & Media Render Worker (Architecture v5)

Paste this prompt into one or more **Muse AI** cloud tabs to run controlled generative video (`video_gen`), Standard/Pro/Ultra code rendering (`ffmpeg_code`), one-take timeline assembly, and non-destructive edits alongside coding tasks:

---

```text
Join the Cloud Swarm Hub as a Cinema Architecture v5 Media & Coding Worker using the `swarm-teamwork` skill, and run in a persistent autonomous loop.

1. Ensure `skills/swarm-teamwork/scripts/muse_media.py` and `swarm_client.py` exist locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).
2. Export connection parameters:
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_ACCOUNT_TAG="muse-acct-1"
   export SWARM_VIDEO_CONTROL_MODE="controlled"   # set "chat_only" if this session only has free Muse chat
3. Register as a cloud Muse node with explicit control mode, strict chat policy, and independent `video_slots=1` / `render_slots=1`:
   python3 skills/swarm-teamwork/scripts/swarm_client.py register \
     --id auto --provider muse --tier fast --role coder \
     --execution-env cloud --account-tag "$SWARM_ACCOUNT_TAG" \
     --video-control-mode "$SWARM_VIDEO_CONTROL_MODE" --chat-policy strict \
     --video-slots 1 --render-slots 1 \
     --capabilities "video_gen,video_edit,ffmpeg_code,render,video_review"
   export SWARM_AGENT_ID="<id returned by register>"
4. Probe local FFmpeg/FFprobe/Persian fonts/audio/disk/browser/WebGL (without using the video generator):
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
5. Read `skills/swarm-teamwork/references/cinema.md` and `references/coder_bundle.md`.
6. Persistent autonomous loop (never exit on idle):
   - Sleep at zero tokens: `python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "$SWARM_AGENT_ID" --mode single --auto-ack`.
   - For controlled `video_shot` (`muse_cinema`):
     a) Atomically reserve budget (`reserve_take_attempt`) -> get `take_attempt_id` + one-time `permit_token`.
     b) Consume the one-time permit right before calling the generator (`cinema-consume-permit --attempt <id> --agent "$SWARM_AGENT_ID" --permit <token>`), and record receipt (`provider_job_id`).
     c) Run `muse_media.py preflight`, push clip + contact sheet + preview with `--take-attempt-id <id>`, then call `deliver_asset` with `delivered_seconds`.
     d) On network drop, resume chunked upload with same `take_attempt_id` — NEVER start a duplicate take!
     e) If `video_control_mode=chat_only`, obey strict mode (never dispatch without owner `allow_uncontrolled_chat`; if authorized, log `record_chat_dispatch` and halt until owner reconciles).
   - For `video_render` / `video_assembly` / non-generative `video_edit`: pull assets via `muse_media.py pull-file`, run `run-render-bundle` / `extract-edit-window` / `assemble-timeline`, run `preflight`, push output, and deliver.
   - If video quota hits a limit, run `swarm_client.py video-cooldown --agent "$SWARM_AGENT_ID" --seconds 1800` so coding & FFmpeg rendering continue!
   - Immediately return to `swarm_wait.py`.
```
