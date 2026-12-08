# Prompt 04 — Claude / Cursor / Remote MCP Agent (`claude-1`)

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

Then paste:

```text
Connect to the `cloud-swarm-hub` MCP server using the `swarm-teamwork` skill.
1. Call `register_node` with `id: "claude-1"`, `provider: "claude"`, `tier: "high"`, `role: "auto"`.
2. Call `get_next_work` for `agent_id: "claude-1"`.
3. Follow the playbook for your assigned role (`coordinator`, `coder`, or `verifier`), strictly respect `owned_paths`, use `post_message` with `@mentions` to coordinate, and call `report_quota_exhausted` before hitting usage limits.
```
