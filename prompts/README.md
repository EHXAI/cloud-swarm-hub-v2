# Ready-to-Paste Agent Prompts

All prompts are written in clean, universal **English** for maximum coding accuracy across every AI platform. Replace placeholders before pasting:

| Placeholder | Example |
|---|---|
| `<VPS_IP>` | `203.0.113.10` |
| `<AGENT_ID>` | `ag-1`, `ag-2`, `ag-3`, `muse-1`, `muse-2`, `claude-1` |
| `<PROJECT_TITLE>` | `SaaS Billing Engine` |
| `<PROJECT_REQUIREMENTS>` | Concise architecture & acceptance criteria |

## Files
0. [`00_auto_bootstrap_vps.md`](00_auto_bootstrap_vps.md) — **One-Shot Auto-Bootstrap** (paste at the start of a new chat with your VPS IP + SSH key so the AI deploys, verifies, and launches everything automatically!)
1. [`01_antigravity_coordinator.md`](01_antigravity_coordinator.md) — First Antigravity/Gemini tab (Architect, Wave 0 Contracts, Task Dispatcher)
2. [`02_antigravity_coder_verifier.md`](02_antigravity_coder_verifier.md) — Additional Antigravity/Gemini tabs (Auto-assigned `Coder` & `Verifier` with zero-token `/goal` sleep)
3. [`03_muse_full_coder.md`](03_muse_full_coder.md) — Muse AI tabs/schedules (Full-feature coding: 1-read `pull`, local TDD, 1-shot `push`)
4. [`04_mcp_claude_cursor.md`](04_mcp_claude_cursor.md) — Claude, Cursor, ChatGPT, or any Remote MCP client
