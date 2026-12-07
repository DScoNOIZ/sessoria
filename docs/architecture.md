# Architecture

Read-only search over the host application's session history, plus a small gated
curation surface. One Python core in `src/` is shared by two delivery surfaces:
an in-process OpenCode plugin and a standalone MCP server.

## Surfaces

| Surface | Path | Runtime | Role |
| --- | --- | --- | --- |
| Core library | `src/` | Python 3 | SQLite read-only access, bounds, redaction, FTS5 sidecar, unified search, curation gates |
| OpenCode plugin | `plugin/` | TypeScript, loaded in-process by the host | 14 `opencode_session_*` tools; reads through the SDK and the core CLI, writes through the bound SDK client |
| MCP server | `mcp/sessoria/` | Python, FastMCP over stdio | The same 14 tools; reads the database directly, writes only through the serve HTTP bridge |

The plugin is a real plugin rather than a custom tool file because writes need
the host-bound `input.client` (SDK loopback), not only a tool context. MCP has
no tool context, so the current session is passed explicitly as `current_sid`.

## Core modules

| Module | Responsibility |
| --- | --- |
| `src/ro.py` | Opens the database read-only, enforces SELECT-only SQL, maps the v2 tables (`session_v2`, `session_message`, `session_part`) and normalises inline parts |
| `src/bounds.py` | Every knob and cap: limits, snippet length, per-session cap, output cap, sidecar TTL, scope table |
| `src/redact.py` | Secret redaction applied to every snippet and payload |
| `src/fts.py` | FTS5 sidecar build and query, per-database sidecar path, freshness check |
| `src/search.py` | Unified `search()` entry: title, FTS, LIKE, auto; scope prefixes; per-session grouping |
| `src/curate.py` | Pure gate logic: tiers, `confirmHash`, dry-run preview, backup builder, busy check |
| `src/cli_search.py` | CLI wrapper used by the plugin to run core search out of process |

## Data flow

Three storage and transport elements:

1. **SQLite read-only.** The host application owns the database; this repo only
   reads it.
2. **FTS5 sidecar.** A derived, disposable index stored outside the application
   database.
3. **Serve HTTP bridge.** The only write path, loopback-only.

### Read path

- **Plugin.** `list`, `info`, `read` and `transcript` use SDK GET calls.
  `search` spawns `python3 src/cli_search.py` with a 20 s timeout and an 8 MiB
  output buffer.
- **MCP.** Every read tool runs guarded SQL through `ro.open_ro` in-process;
  `search` calls the same `src.search.search()`.
- **CLI.** `python3 -m src.cli_search "<query>"` prints the capped JSON payload.

The unified search pipeline (`src/search.py`):

1. Parse a scope prefix (`user:`, `assistant:`, `thought:`, `patch:`, `tool:`)
   and clamp `limit`, `per_session` and snippet length.
2. `title` mode queries the title index; `fts` and `auto` ensure the sidecar is
   fresh (rebuild when older than the TTL), run a BM25 query, then fill the
   remaining slots with title matches.
3. When `auto` yields nothing, fall back to `like`, which scans the newest
   12000 messages and walks their embedded parts.
4. Every hit is redacted, bounded, grouped under the per-session cap, and the
   serialized payload is capped at 20000 characters.

### FTS5 sidecar

- Default path: `$HOME/.cache/sessoria/search_sidecar.db`. A custom
  `db_path` gets its own file, `search_sidecar_<sha1[:12]>.db`, in the same
  directory, so a foreign database never pollutes the shared index.
- Schema: `meta(k, v)`, `part_fts(id, sid, mid, role, scope, ts, text)` and
  `title_fts(id, sid, title)`. Both FTS tables prefer the `trigram` tokenizer
  and fall back to plain FTS5 when it is unavailable. The title index stores
  `title :: directory`.
- Indexed part types: text, reasoning, tool (name, input summary up to 300
  chars, output up to 500 chars), patch (file names), file (name). Step
  markers, compaction and shell output are skipped.
- Query: the first 10 tokens are quoted and ANDed; `highlight()` inserts
  `\u2039`/`\u203a` markers and a 300-char window is cut with `substr`; results
  are ordered by `bm25()`.
- TTL: 300 seconds. A stale or missing sidecar is rebuilt on demand; a rebuild
  failure is swallowed and search falls back to LIKE.
- Note: the `fts.py` docstring describes `docs(id) + part_fts`; the code
  creates `meta`, `part_fts` and `title_fts`.

### Write path

Both surfaces follow the same order:
`dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite`.

- **Plugin.** Writes go through the bound `input.client`: SDK methods for
  fork, update, revert, unrevert and delete; the underlying bound hey-api
  client for message DELETE, part DELETE and part PATCH, which the SDK does not
  expose. There is no `serverUrl` and no global `fetch`.
- **MCP.** Writes go through `mcp/sessoria/bridge.py`: fixed path templates,
  validated identifiers, loopback allowlist, 20 s step timeout and a capped
  response body. The MCP process itself never writes to the database.

## Diagram

```
                    SURFACES
  plugin/index.ts                   mcp/sessoria/server.py
  (14 tools, in-process)            (14 tools, stdio)
    | reads        | writes           | reads        | writes
    | host API +   | host-bound       | core SQL     | bridge HTTP
    | core CLI     | SDK client       | (read-only)  |
    v              |                  v              v
  +----------------------------------------------------------+
  | CORE  src/  ro bounds redact fts search curate            |
  +----------------------------+-----------------------------+
                               | read-only SQL
                               v
  +----------------------------+-----------------------------+
  | opencode.db (SQLite)  +  FTS5 sidecar (cache, TTL 300 s) |
  +----------------------------------------------------------+

  Both write paths end at the host application's serve HTTP API
  on loopback; the host application is the only database writer.
```

## Read-only guarantees

- Every handle comes from `open_ro()`: first `file:<path>?mode=ro` (WAL-aware,
  so uncheckpointed rows of the live app are visible), then
  `file:<path>?immutable=1` only as a fallback for read-only media. The
  database is never opened read-write. `immutable=1` makes SQLite ignore
  `-wal`, so a live database read through it is a stale snapshot.
- `assert_select_only()` runs before every statement this repo executes. The
  statement must match `SELECT` / `EXPLAIN` (optionally behind a `WITH`), and
  after string literals are stripped, the keywords `INSERT`, `UPDATE`,
  `DELETE`, `REPLACE`, `DROP`, `ALTER`, `CREATE`, `ATTACH`, `DETACH`, `VACUUM`,
  `REINDEX` and `PRAGMA name=` are rejected.
- The sidecar is a separate cache database owned by the tool. It is never
  attached to the application database and can be deleted at any time.
- `src/curate.py` imports no SQLite module and performs no filesystem writes;
  it only decides whether a mutation may proceed.
- The MCP write path uses fixed serve templates and validated ids - no shell,
  no string-built commands. The plugin write path uses the host-bound client,
  never raw SQL.

## Redaction and bounds

| Constant | Value | Source |
| --- | --- | --- |
| Limit min / default / max | 1 / 10 / 50 | `bounds.py` |
| Snippet default, clamp | 160, 20-500 | `bounds.py` |
| Per-session min / default / max | 1 / 3 / 5 | `bounds.py` |
| Max output payload | 20000 chars | `bounds.py` |
| Max query length | 200 chars | `bounds.py` |
| Sidecar TTL | 300 s | `bounds.py` |
| MCP text-tool limit | 20 | `server.py` |
| MCP other-tool limit | 50 | `server.py` |
| Part text, `read` | 4000 chars | `server.py` |
| Bridge step timeout | 20 s | `bridge.py` |
| Bridge body cap | 20001 bytes | `bridge.py` |
| Literal query cap | 1000 chars (300 with group syntax) | `bridge.py` |

Scopes map to part types and roles: `user` (text, user), `assistant` (text,
assistant), `thought` (reasoning), `patch` (patch), `tool` (tool). The bridge
accepts literal queries up to 1000 chars; the core then truncates to 200.

Redaction covers `sk-`, `ghp_`, `gho_`, `AKIA`, `xox[baprs]-` tokens, private
key blocks, `api_key` / `token` / `secret` / `password` assignments and bearer
tokens. It never raises: on an internal error it fails closed to
`[redacted]`. MCP outputs additionally strip control characters (newline and
tab are kept).

## Serve port discovery

The desktop sidecar listens on an ephemeral loopback port that changes on
restart, so `bridge.resolve_serve_url()` discovers it:

1. `OPENCODE_SERVE_URL`, when set, is probed first. If it is dead, discovery
   continues and the final error names the explicit value.
2. The newest timestamped desktop log directory: `server.log`, then
   `main.log`, scanning the last 64 KiB for `127.0.0.1:<port>` or
   `localhost:<port>`, newest first.
3. The tail of `$HOME/.local/share/opencode/log/opencode.log`, same pattern.
4. Loopback LISTEN sockets from `/proc/net/tcp` and `/proc/net/tcp6`
   (state `0A`), ports 1025-65535.
5. Fallback `http://127.0.0.1:4096`.

A candidate is alive only when `GET /session?limit=1` answers within 2 seconds
with HTTP 200 and a serve-shaped JSON body. A 401 is retried once with Basic
auth, and only for candidates with serve-specific evidence (explicit env or a
desktop-log port). Credentials come from `OPENCODE_SERVER_USERNAME` and
`OPENCODE_SERVER_PASSWORD`. The working base is cached for the process lifetime
and dropped on a transport error. `check_origin()` allows only `127.0.0.1`,
`localhost` and `::1`, and runs before any roundtrip.

## Permission tiers

| Tier | Tools | Gate | Permission |
| --- | --- | --- | --- |
| allow (read) | list, search, read, info, transcript | None; bounded read-only output | - |
| ask (write) | fork, rename, part_update, todo_update | `confirm=true`; in MCP also `intent_reason`, sensitivity and busy check; plugin also calls `ask` | `session_edit` |
| deny (destructive) | message_remove, part_remove, revert, unrevert, remove | Matching `confirmHash`, `intent_reason`, sensitivity, busy check and an export backup; plugin also calls `ask` | `session_destroy` |

`remove` refuses to delete the current session: the plugin compares against
`ctx.sessionID`, and MCP compares against `current_sid` when it is supplied.
The full protocol is documented in `docs/mcp-server.md`.

## Pagination and cursors

- A cursor is an opaque base64url blob carrying `{"v":1,"o":<offset>}`.
- A missing cursor means the first page; a missing `nextCursor` means the end.
- Offsets are limited to 0-1000000; a malformed cursor raises
  `invalid cursor (-32602)`.
- `list` and `transcript` fetch `page_size + 1` rows to detect a next page,
  where `page_size = min(limit, 20)`.
- `search` fetches `offset + limit + 1` hits (capped at `LIMIT_MAX = 50`),
  slices at the cursor with the effective limit as page size, and emits
  `nextCursor` when more hits remain.
- Note: the phase-3 report says "page 20"; `search` pages at the effective
  limit, capped at 20.

## Failure modes

| Condition | Behaviour |
| --- | --- |
| Database file missing | `FileNotFoundError` from `open_ro` |
| Database unreadable or locked | `mode=ro` attempt fails, then `immutable=1`; otherwise `RuntimeError` |
| Non-SELECT SQL | `ValueError` from `assert_select_only` |
| Sidecar missing or stale | Rebuild; a rebuild error is swallowed and search falls back to LIKE |
| Sidecar absent or FTS error | `query_fts` returns an empty list |
| No FTS hits in `auto` | LIKE fallback over the newest 12000 messages |
| Malformed cursor | `ValueError` carrying `(-32602)`, returned in-band by the MCP tools |
| Serve unreachable | `ConnectionError` listing candidates and how to set `OPENCODE_SERVE_URL` |
| Non-loopback serve URL | `PermissionError` before any roundtrip |
| HTTP status >= 400 | `RuntimeError` with the status and a truncated body |
| Step timeout (20 s) | `ConnectionError`; the cached base is cleared |
| Bad id, over-long query or ReDoS shape | `ValueError` |
| Session busy | `BusyError` |
| Session, message or part not found | `ValueError` |
| Part-level edit with empty `session_part` | `ValueError` ("no parts stored for this message") |
| Compaction part in a read | Skipped unless `force=true` |
| Backup failure during a destructive call | Refused with an error; only `allowNoBackup=true` proceeds and records `backup-failed: ...` |
| Delete of the current session | Refused with an error |
