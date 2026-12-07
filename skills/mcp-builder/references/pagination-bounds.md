# Pagination and Output Bounds

## Cursor protocol (verbatim)

- Cursor is an opaque string: pass it through verbatim, never parse or persist it.
- Server chooses page size; client MUST NOT assume one.
- Absent `nextCursor` means end of results.
- Invalid or expired cursor returns JSON-RPC error `-32602`.

## Bounds table (verbatim values)

| Knob | Value |
|---|---|
| `limit` default | `10` |
| `limit` max | `50` (tools that return session text: `20` max) |
| `page_size` (`get_session`-style row paging) | `20` |
| `max_per_session` | `3-5` |
| `maxSessions` | `25` |
| `maxMessagesPerSession` | `100` |
| `snippet` | `160-300` chars |
| `maxPartChars` | `4000` |
| `maxOutputChars` | `20000-30000` |
| Raw-match cap | `200` |
| Regex query max | `300` chars |
| Literal query max | `1000` chars |
| Cache TTL | `300` s |

## FastMCP knobs

```python
mcp = FastMCP("session-mcp", list_page_size=50, cache_ttl=300_000)  # ttlMs, SEP-2549
```

- Set `list_page_size` when exposing more than 100 tools.
- `cache_ttl` is milliseconds on the wire (`ttlMs`); 300 s default.
- Reject ReDoS shapes server-side: nested quantifiers such as `(a+)+`
  and optional-atom chains such as `(a*)*`; cap pattern length at 300 chars.

## Search-arg defaults

| Argument | Default | Max |
|---|---|---|
| `limit` | `10` | `50` |
| `includeToolCalls` | `false` | — |
| `caseSensitive` | `false` | — |
| `fuzzyThreshold` | `0.4` | — |
