# Connect a service

For anything that already has a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server you can reach over HTTP: note apps, home automation, issue trackers, your own server. No code, and nothing in Rory changes.

## Add one

```bash
python3 -m voicepilot.integrations.mcp_remote add notes https://mcp.example.com/mcp        # signs in with OAuth
python3 -m voicepilot.integrations.mcp_remote login notes                                 # opens your browser
python3 -m voicepilot.integrations.mcp_remote tools notes                                 # what it offers
systemctl --user restart voice-pilot
```

Use `--auth none` for a server that needs no sign-in, and `--auth bearer` for one that takes a token. The token is read from the environment variable you name in `token_env`, never from the file.

| Command | Does |
|---|---|
| `list` | the services you added, and whether you're signed in |
| `logout NAME` | forgets the sign-in |
| `remove NAME` | removes the service and its sign-in |

The list is kept in `~/.config/voice-pilot/mcp_servers.json`, sign-ins in `~/.local/share/voice-pilot/mcp-auth/`, readable only by you. Remote servers have to use https.

## What it may do

- A tool that the server marks as read-only runs straight away.
- Every other tool asks you first, every time. If you trust one, list it under `"reversible"` in the server's entry:

```json
[{"name": "notes", "url": "https://mcp.example.com/mcp", "auth": "oauth", "enabled": true,
  "reversible": ["create_page"]}]
```

- The marks come from the server, so only connect services you trust.
- For each request, Rory offers the model at most 8 tools of all connected services: the ones whose names fit your words. Tools with plain names work best.
- What you ask is sent to a service only when one of its tools is used.

## Write your own connector

If your service has no MCP server, you have two choices:

- **Only for Rory:** [write a tool](write-a-tool.md). That is the shorter way.
- **For any assistant:** write an MCP server with one of the [official SDKs](https://modelcontextprotocol.io/docs/sdk), mark the tools that only read as read-only, and add it as above. Rory's own [Steam](../voicepilot/integrations/steam_mcp/server.py) and [Gamescope](../voicepilot/integrations/gamescope_mcp/server.py) servers are examples, and also run on their own for other MCP clients.
