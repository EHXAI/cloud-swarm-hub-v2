# Cinema Architecture v5 Playbook (Director, Media Worker & Visual Verifier)

Read this playbook when working on any `domain == "cinema"` goal or task (`video_anchor`, `video_shot`, `video_code`, `video_render`, `video_edit`, `video_assembly`).

## 1. Golden Rules (Non-Negotiable — v5 Pages 1–15)
1. **Zero VPS Rendering:** Never run `ffmpeg`, `ffprobe`, frame extraction, or final assembly on the VPS. All media processing runs exclusively on **cloud** worker nodes (`execution_env="cloud"`). Local personal computers (`execution_env="local"`) are forbidden from rendering.
2. **Edit & Timeline First, Generate Last:**
   - First search **this project's own archive** (`cinema-archive --project <id>`) — never pull another project's assets without permission!
   - Render charts, titles, logos, prices, subtitles, and UI layers with **code** (`motion_code` / `ffmpeg_master`).
   - Group compatible continuous movements into **ONE take** (<=30s max) and map multiple timeline cuts (`timeline_segments`) onto that single raw file via `[source_in_sec, source_out_sec]` + optional `crop_transform`.
   - Record reusable `editable_layers` (`price`, `text`, `subtitle`, `logo`, `mask`, `code`) so later edits re-render at **0 generative cost**.
3. **Separate Coding Quality (`quality`) & Video Generation Budget (`generation_budget`):**
   - **Coding Quality (`standard` / `pro` / `ultra`, default `pro`):**
     - `standard`: Muse designs, writes code, renders on cloud Muse; **independent** Muse reviews; max **1** code fix after v1.
     - `pro`: Gemini/Antigravity designs & writes code; **only cloud Muse** renders (`waiting_for_renderer` if Muse offline — `save_ag` NEVER switches Pro coder or renderer); Gemini reviews; max **3** code fixes after v1.
     - `ultra`: Gemini/Antigravity creates >=2 concepts (`submit_concepts` -> `select_concept`), then writes code; renders on cloud Muse **or** cloud Antigravity Web (`execution_env="cloud"`); **independent** Gemini reviews; max **5** code fixes after v1.
   - **Generation Budget (`zero` / `economy` / `balanced` / `cinematic`, default `economy`, WHOLE PROJECT cap):**
     - `zero`: 0 attempts, 0s, 0 regenerations (even with `ultra`!).
     - `economy`: 1 attempt, 30s, 0 regenerations.
     - `balanced`: 3 attempts, 90s, max 1 regeneration (counted inside 3 / 90s; requires owner approval).
     - `cinematic`: 5 attempts, 150s, max 2 regenerations (counted inside 5 / 150s; requires owner approval).
   - **Never Reset Counters:** Switching tabs, `video_edit`, new revisions, or upgrading to `ultra` NEVER resets consumed project attempts or requested seconds.
   - **Effective Cap:** Every generation must simultaneously fit inside Project Cap AND Account Rolling-Window Cap (`account_tag`, e.g., 1 attempt / 24h) AND <=30s per single clip.
4. **Two Execution Paths (`controlled` vs `chat_only`):**
   - `controlled`: Atomically reserve (`reserve_take_attempt`) to receive a one-time `permit_token`, consume it right at tool execution (`cinema-consume-permit`), record receipt (`provider_job_id`), and deliver.
   - `chat_only`: **Strict mode by default** — do NOT dispatch uncontrolled film-making to chat! Deliver code preview + `manual_prompt` for owner. Only if owner explicitly enables `allow_uncontrolled_chat` (and budget != `zero`), send ONE message (`record_chat_dispatch`), keep `internal_execution_count = None` (unknown — NEVER `0` or guessed from MP4 count), and halt further dispatches on that project + account until owner reconciles (`cinema-reconcile`).
5. **Four Independent Metering Numbers:**
   - Log `sent_messages`, `actual_attempts` (controlled / receipted / unknown), `video_seconds` (requested / delivered / input / edited), and `reported_usage` (`before`/`after` via `cinema-usage-log`) separately. Unknown MUST stay `null`/`None`.

## 2. Role Workflows

### A. Cinema Director (`role == "coordinator"`, Gemini/Antigravity)
1. Read project brief from Blackboard (`context-get --key cinema:project:<project_id>`) and inspect project archive (`cinema-archive --project <project_id>`).
2. Plan **timeline segments**, **editable layers**, and minimal **raw takes** via `cinema-plan --project <project_id> --file plan.json`. Include `tradeoff_alternatives` if attempt count and fresh seconds conflict.
3. For `pro`/`ultra` code shots (`video_code`), submit render bundle with `dependencies`, `font_versions`, `asset_versions`, `reproducible_settings`, and optional `render_stage: "preview"` (approving preview auto-queues final render of that exact `code_version`).
4. Never self-approve `ultra` or generative shots and never auto-upgrade tier on `needs_review`.

### B. Cloud Media Worker (`Muse` or `Antigravity Cloud Remote Agent`)
1. Register with `--execution-env cloud --account-tag <acct> --video-control-mode controlled|chat_only --chat-policy strict --video-slots 1 --render-slots 1`.
2. Run zero-generator capability probe (tests code + Persian text + audio + disk + browser/WebGL):
   ```bash
   python3 skills/swarm-teamwork/scripts/muse_media.py probe --agent "$SWARM_AGENT_ID"
   ```
3. **Controlled Generative Shot (`video_shot`):**
   - Call `cinema-shot-action` (`action: "reserve_take_attempt"`) -> receive `take_attempt_id` + one-time `permit_token`.
   - Immediately before invoking video generator, consume permit: `swarm_client.py cinema-consume-permit --attempt <id> --agent "$SWARM_AGENT_ID" --permit <token> --job-id <receipt>`.
   - Optionally log `before`/`after` account meter via `cinema-usage-log`.
   - Run `muse_media.py preflight`, upload with `--take-attempt-id <id>`, then call `deliver_asset` with `delivered_seconds`.
   - On network drop, resume chunked upload with same `take_attempt_id`; NEVER start a duplicate take!
4. **Code Render / Assembly / Non-Destructive Edit:**
   - Pull assets via `muse_media.py pull-file`, run `run-render-bundle` / `extract-edit-window` / `assemble-timeline` (supporting `[source_in_sec, source_out_sec]` + `crop_transform`), run `preflight`, push output, and call `deliver_asset` / `submit_assembly`.

### C. Visual Verifier (Zero-Token Sleep + Native Multimodal Review)
1. Pull `contact_sheet` and `preview` via `muse_media.py pull-file` and inspect directly (zero paid Vision API keys).
2. Score the 5 Cinema axes (`0..20`, omit/null N/A): `story`, `continuity`, `physics`, `text_ui`, `audio`. Pass requires `Q >= 82`, every active axis `>= 14`, `technical_ok=true`, `critical_defect=false` (0 critical defects).
3. Submit version-locked verdict (`--asset-version <v>` and `--take-attempt-id` if present). Independence is enforced even in `swarm` mode for `standard`, `ultra`, and generative/composite shots.
