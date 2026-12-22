# Ready-to-Paste Agent Prompts

All prompts are written in clean, universal **English** for maximum coding & Cinema orchestration accuracy across every AI platform. Replace placeholders before pasting:

| Placeholder | Example |
|---|---|
| `<VPS_IP>` | `203.0.113.10` |
| `<SWARM_SSH_PASSWORD>` | the locked `swarm` user password from `/opt/swarm/.env` |
| `<PROJECT_TITLE>` | `SaaS Billing Engine` |
| `<PROJECT_REQUIREMENTS>` | Concise architecture & acceptance criteria |

## Scaling to any number of agents (no manual numbering!)
Every prompt registers with `--id auto`: the Hub allocates the next sequential ID per provider (`ag-1`, `ag-2`, ..., `muse-1`, `muse-2`, ..., `claude-1`) and ratio-assigns roles (~1 verifier per 4 coders). Paste the **exact same prompt** into 10, 20, or 50 chats and each session becomes a unique, correctly-roled swarm member. All agents run a persistent loop: wait (`swarm_wait.py --auto-ack`) -> auto-start claimed tasks (questions only to `@coordinator` on the board) -> implement/test -> report -> wait again.

## Files
0. [`00_auto_bootstrap_vps.md`](00_auto_bootstrap_vps.md) — **One-Shot Auto-Bootstrap (Hub + Cinema v5)** (attach your VPS SSH key — and optionally `cloud-swarm-hub-v2-cinema-v5.zip` — so the AI deploys, configures the rolling account budget, verifies everything, and prints ready-to-paste prompts for all coding + cinema tabs!)
1. [`01_antigravity_coordinator.md`](01_antigravity_coordinator.md) — First Antigravity/Gemini tab (Architect, Wave 0 Contracts, Task Dispatcher)
2. [`02_antigravity_coder_verifier.md`](02_antigravity_coder_verifier.md) — Additional Antigravity/Gemini tabs (Auto-ID, auto-assigned `Coder` & `Verifier` with zero-token `/goal` sleep)
3. [`03_muse_full_coder.md`](03_muse_full_coder.md) — Muse AI tabs (Auto-ID full-feature coding in a persistent autonomous loop: wait, 1-read `pull`, local TDD, 1-shot `push`, report, wait again)
4. [`04_mcp_claude_cursor.md`](04_mcp_claude_cursor.md) — Claude, Cursor, ChatGPT, or any Remote MCP client (Auto-ID + scoped Cinema MCP tools)
5. [`05_gemini_cinema_director.md`](05_gemini_cinema_director.md) — **Gemini / Antigravity Cinema v5 Director & Independent Verifier** (separate quality/budget planning, timeline cuts vs raw takes, reusable editable layers, 5-axis rubric verification, preview -> final lock)
6. [`06_muse_cinema_worker.md`](06_muse_cinema_worker.md) — **Muse Cloud Cinema v5 Worker** (zero-cost local probe, `controlled` one-time permit vs `chat_only` strict mode, resumable chunked MP4 push/pull, multi-cut FFmpeg assembly)
