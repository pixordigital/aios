---
type: "query"
date: "2026-12-24T18:33:19.629479+00:00"
question: "OpenCode server session.create HTTP API: path, auth, body"
contributor: "graphify"
outcome: "useful"
source_nodes: ["opencode", "http_request", "session.create"]
---

# Q: OpenCode server session.create HTTP API: path, auth, body

## Answer

OpenCode background server exposes OpenAPI at GET /openapi.json. session.create = POST /api/session, body {title: ...} (id optional, idempotent). Auth: HTTP Basic base64('opencode:<password>') where password = service password in ~/.config/opencode/service.json (or env OPENCODE_PASSWORD). Server on 127.0.0.1:49374 (opencode v2.6.6). Verified: curl POST /api/session with Basic auth returned session JSON. aios http_request tool supports auth_type=basic (auth_value='user:pass'), so no new aios code needed; URL must be reachable from aios runtime, localhost may need allow_private operator opt-in.

## Outcome

- Signal: useful

## Source Nodes

- opencode
- http_request
- session.create