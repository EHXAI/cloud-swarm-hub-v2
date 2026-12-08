# Prompt 04 — Claude / Cursor / Remote MCP Agent (Auto-ID)

First configure your MCP client to connect to the Hub endpoint:

```json
{
  "mcpServers": {
    "cloud-swarm-hub": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "X-Swarm-Token": "<SWARM_API_TOKEN>"
      }
    }
  }
}
```

Then paste the exact same prompt into as many clients as you want — `id: "auto"` allocates a unique sequential ID per session, so the swarm scales to any agent count with zero manual numbering:

```text
Connect to the `cloud-swarm-hub` MCP server using the `swarm-teamwork` skill.
1. Call `register_node` with `id: "auto"`, `provider: "claude"`, `tier: "high"`, `role: "auto"`, and remember the returned agent ID.
2. Loop: call `get_next_work` for your agent ID; start claimed tasks automatically without asking the owner, ask only @coordinator via `post_message` if blocked, check the shared blackboard (`get_context`) before coding, and report completion to @coordinator.
3. Follow the playbook for your assigned role (`coordinator`, `coder`, or `verifier`), strictly respect `owned_paths`, ack deliveries when a `delivery_id` is present, and call `report_quota_exhausted` before hitting usage limits. When idle, keep waiting for the coordinator instead of exiting.
```
