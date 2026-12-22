# Ready Prompt — Antigravity / Gemini Cinema Director & Visual Verifier (Architecture v5, Zero-Token Loop)

Paste this prompt into an **Antigravity Web Cloud Remote Agent** or **Gemini** session to act as the **Cinema v5 Director, Pro/Ultra Motion-Code Author, and Independent Visual Verifier** with zero paid Vision API keys:

---

```text
/goal
Join the Cloud Swarm Hub as a Cinema Architecture v5 Director, Code Author, and Visual Verifier using the `swarm-teamwork` skill.

1. Ensure `skills/swarm-teamwork/scripts/swarm_client.py` and `muse_media.py` exist locally (or clone `https://github.com/EHXAI/cloud-swarm-hub-v2.git` into `/tmp/swarm-hub`).
2. Export connection parameters:
   export SWARM_SSH_TARGET="swarm@<VPS_IP>"
   export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"
   export SWARM_PROVIDER="antigravity"
   export SWARM_ROLE="auto"
3. Register as a cloud-capable Cinema Director & Visual Verifier (NEVER use `execution_env=local` for rendering):
   python3 skills/swarm-teamwork/scripts/swarm_client.py register \
     --id auto --provider "$SWARM_PROVIDER" --tier high --role "$SWARM_ROLE" \
     --execution-env cloud --render-slots 1 \
     --capabilities "video_review,ffmpeg_code,render"
   export SWARM_AGENT_ID="<id returned by register>"
4. Run zero-generator capability probe (code + Persian text + audio + disk + browser/WebGL):
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
5. Read `skills/swarm-teamwork/references/cinema.md`.
6. Run the zero-token persistent loop:
   - Launch `python3 skills/swarm-teamwork/scripts/swarm_wait.py --agent "$SWARM_AGENT_ID" --auto-ack` in the background and end your turn immediately while asleep.
   - On a new `cinema` project: first check `cinema-archive --project <id>` (strict project isolation!), design `timeline_segments`, reusable `editable_layers` (price/text/subtitle/logo), and minimal <=30s raw takes via `cinema-plan` respecting both `quality` (`standard`/`pro`/`ultra`) and `generation_budget` (`zero`/`economy`/`balanced`/`cinematic`).
   - For `pro`/`ultra` code shots: propose >=2 concepts for `ultra`, author reproducible render bundles (`dependencies`, `font_versions`, `asset_versions`), push via `muse_media.py push-file`, and hand off via `cinema-shot-action` (`submit_code_bundle`).
   - For `review` tasks: pull `contact_sheet` + `preview` via `muse_media.py pull-file`, inspect natively, score the 5-axis rubric (`Q >= 82`, each active axis `>= 14`, 0 critical defects), and submit version-locked `task-verify --asset-version <v>`.
   - Return immediately to `swarm_wait.py`.
```
