# Cinema Studio v3 Playbook (Director, Media Worker & Visual Verifier)

Read this playbook when working on any `domain == "cinema"` goal or task (`video_anchor`, `video_shot`, `video_code`, `video_render`, `video_edit`, `video_assembly`).

## 1. Golden Rules (Non-Negotiable)
1. **Zero VPS Rendering:** Never run `ffmpeg`, `ffprobe`, frame extraction, or final assembly on the VPS. All media processing runs exclusively on **cloud** worker nodes (`execution_env="cloud"`) — Muse AI or Antigravity Cloud Remote Agents. Local personal computers (`execution_env="local"`) are forbidden from rendering.
2. **Zero Paid Vision API Keys:** Gemini/Antigravity agents sleep at zero tokens via `swarm_wait.py`, pull contact sheets / keyframes / 480p previews via `muse_media.py pull-file`, inspect them directly with native multimodal file viewing, and submit verdicts through `task-verify`.
3. **Engine Selection (`select_cinema_engine`):**
   - `muse_cinema`: photorealistic / organic / character / camera-motion shots (cloud Muse with `video_gen`).
   - `motion_code`: exact text, Persian/English typography, logos, UI demos, charts, kinetic motion graphics (code-driven Python/FFmpeg/Remotion/Manim).
   - `hybrid`: realistic video plate (Muse `video_gen`) + crisp graphic/text/UI overlay layer (code-driven).
   - `ffmpeg_master`: deterministic trims, color/LUT, speed, loudness (`-14 LUFS`), subtitles, and final assembly (0 generative cost).
4. **Three Quality Tiers (`standard` / `pro` / `ultra`) for Code-Driven & Graphic Layers:**
   - `standard`: Muse designs, writes code, and renders on cloud Muse; **independent** Muse reviews; max **1** code fix after v1.
   - `pro`: Gemini/Antigravity designs & writes code; **only cloud Muse** renders (`waiting_for_renderer` if Muse is offline — never falls back to VPS or AG); Gemini reviews; max **3** code fixes after v1.
   - `ultra`: Gemini/Antigravity creates ≥2 concepts (`submit_concepts` → `select_concept`), then writes code; Hub assigns cloud Muse **or** cloud Antigravity Remote Agent (`execution_env="cloud"`); **independent** Gemini reviews; max **5** code fixes after v1.
5. **Generative Video Budget & Cooldown Isolation:**
   - Max **3** generative takes per shot (including initial take 1). Always call `cinema-shot-action` with `action: "register_take_attempt"` **before** invoking Muse generative video!
   - If network drops mid-transfer, resume with `muse_media.py push-file --take-attempt-id <id>` — never launch a duplicate generative take while status is uncertain.
   - If Muse generative quota hits limit, run `swarm_client.py video-cooldown --agent "$SWARM_AGENT_ID" --seconds 1800` so coding (`max_slots`) and code-rendering (`render_slots`) continue uninterrupted.

## 2. Role Workflows

### A. Cinema Director (`role == "coordinator"`, Gemini/Antigravity)
1. On new `cinema` goal, read project brief from Blackboard (`context-get --key cinema:project:<project_id>`).
2. Break the prompt into ordered shots, pick the exact engine per shot (`muse_cinema`, `motion_code`, `hybrid`, `ffmpeg_master`), store character/style continuity in `soul_manifest`, and submit via:
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_client.py cinema-plan --project <project_id> --file plan.json
   ```
3. For `ultra` shots starting in `concept_select`, propose ≥2 visual concepts (`submit_concepts`) and lock the strongest one (`select_concept`) before code authoring.
4. For `pro` / `ultra` code shots (`video_code`), write the executable render bundle (`render.py` or `.zip`), upload it via `muse_media.py push-file --kind render_bundle`, and submit via `cinema-shot-action` with `action: "submit_code_bundle"`.
5. Never self-approve your own `ultra` shots or bypass `needs_review`.

### B. Cloud Media Worker (`Muse` or `Antigravity Cloud Remote Agent`)
1. On startup, register with `--execution-env cloud`, `--account-tag <account>`, `--video-slots 1`, `--render-slots 1`, and run capability probe:
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
   ```
2. **Code Render (`video_render` / `video_assembly`):**
   - Pull the `render_bundle_asset_id` (or ordered shot assets for assembly) via `muse_media.py pull-file`.
   - Execute render bundle with secrets scrubbed: `muse_media.py run-render-bundle --bundle <bundle> --out-dir ./render_out`.
   - Run local technical preflight: `muse_media.py preflight --file ./render_out/output.mp4 --out-dir ./preflight_out`.
   - Upload output MP4 + `contact_sheet.jpg` + `preview_480p.mp4` via `muse_media.py push-file`.
   - Deliver via `cinema-shot-action` (`action: "deliver_asset"` or `"submit_assembly"`).
3. **Generative Shot (`video_shot` on Muse `video_gen`):**
   - First register `take_attempt_id` (`action: "register_take_attempt"`).
   - Generate clip using Muse's native video tool.
   - Run `muse_media.py preflight`, push clip + contact sheet + preview with `--take-attempt-id`, then call `deliver_asset`.
4. **Non-Destructive Edit (`video_edit`):**
   - Pull `base_asset_id`, run `muse_media.py extract-edit-window` using the exact 0-indexed `start_frame..end_frame` from `cinema_meta.edit_window`, apply edit (keeping original audio when `keep_original_audio=true` and using `ffmpeg_master` only when `subtitle_only=true`), splice back, preflight, push, and `deliver_asset`.

### C. Visual Verifier (Zero-Token Sleep + Native Multimodal Review)
1. Wake from `swarm_wait.py` on a Cinema task in `review`.
2. Pull `contact_sheet_asset_id` and `preview_asset_id` (and `asset_id` if needed) via `muse_media.py pull-file`.
3. Inspect the files directly with your native vision/file-reading tool.
4. Score the 5 Cinema axes (`0..20`, omit or set `null` for N/A axes): `story`, `continuity`, `physics`, `text_ui`, `audio`.
   - Pass requires normalized `Q >= 82`, every active axis `>= 14`, `technical_ok=true`, and `critical_defect=false`. Any axis `< 10` is a hard reject.
5. Submit version-locked verdict (ALWAYS include `--asset-version` and `--take-attempt-id` if present!):
   ```bash
   python3 skills/swarm-teamwork/scripts/swarm_client.py task-verify \
     --id "<task.id>" --verifier "$SWARM_AGENT_ID" \
     --verdict approve|reject \
     --asset-version <cinema_meta.asset_version> \
     --rubric-json '{"story":18,"continuity":17,"physics":17,"text_ui":18,"audio":16}' \
     --technical-ok true --critical-defect false \
     --fix-recipe-json '{"repair_tier":"code_fix","instructions":"..."}' \
     --notes "Concise visual critique"
   ```
6. Return immediately to `swarm_wait.py` (0 tokens while waiting).
