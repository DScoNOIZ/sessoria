# Spec Target: 2026-07-28 (current stable; floor 2025-11-25)

## Version table

| Version | What changed | Builder stance |
|---|---|---|
| `2024-11-05` | SSE two-endpoint transport | Legacy fallback only |
| `2025-03-26` | Streamable HTTP single `/mcp`, `Mcp-Session-Id`, `Last-Event-ID` | Remote option; stateless default, stateful only via Redis plus sticky routing |
| `2025-06-18` | Tools, Resources, Prompts, Sampling stable | Pin minimum compatibility here |
| `2025-11-25` | `tools/list_changed`, subscribe, `sampling+tools`, elicitation form plus URL, OAuth 2.1, `ping`, registry cursor and semver, `ttlMs` (SEP-2549) | Compatibility floor |
| `2026-07-28` | Stateless `_meta`, `server/discover`, MRTR retry, `subscriptions/listen`; removes `ping`, `setLevel`, `roots_list_changed`; deprecates roots and sampling | **Build here**: `listChanged:true`, deterministic order, opaque cursor, keepalive, MRTR-ready (max 8 rounds), no server-initiated RPC |

## Method set to implement

```
tools/list, tools/call
resources/list, resources/read
prompts/list, prompts/get
completion/complete
notifications: progress, cancelled, message
roots/list
elicitation/create
sampling/* (opt-in, human approval required)
```

## Forward-compat rules

- Never call server-initiated RPC (removed in 2026-07-28).
- Keep sampling usage behind an explicit opt-in flag plus approval gate,
  since 2026-07-28 deprecates it.
- Do not depend on `ping`, `setLevel`, or `roots_list_changed`; treat them
  as unavailable.
- Keep multi-round tool flows bounded (max 8 rounds) so an MRTR-style
  retry can wrap them later without redesign.
