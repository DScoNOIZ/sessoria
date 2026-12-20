# MCP server

`mcp/sessoria/server.py` exposes 14 `opencode_session_*` tools through FastMCP.
The transport is stdio (spec target 2025-11-25), the server name is
`sessoria`, and the entry point is `python3 mcp/__main__.py`.
The `mcp/` directory is a script directory, not a Python package - the code
lives in `mcp/sessoria/` - and the entry point is cwd-independent: it puts its own
directory on `sys.path` and defaults `SESSORIA_CORE` to the repo root.

Every tool returns a single string: JSON text on success, `error: <message>` on
failure, always redacted, control-stripped and capped at 20000 characters.
`python3 mcp/__main__.py --dump-tools` prints the tool manifest as JSON.

## Tools

Legend: `?` = optional, `=x` = default. `intent*` is shorthand for
`intent_reason` plus `intent_data_sensitivity` (`public`, `internal`, `private`
or `unknown`; default `private`). `preview` is
`{tool, sid, target, confirmHash, order}`.

| Tool | Tier | Args | Returns | Notes |
| --- | --- | --- | --- | --- |
| `opencode_session_list` | read | `search?`, `limit=10`, `cursor?`, `db_path?` | `{hits:[{sid,title,ts,dir}], ms, fresh, nextCursor?}` | Newest first; title LIKE filter; page `min(limit,20)` |
| `opencode_session_search` | read | `query`, `mode=auto`, `limit=10`, `per_session=3`, `cursor?`, `db_path?` | `{hits:[{sid,mid,ts,role,snip}], mode, ms, fresh, ttl, db_path, nextCursor?}` | Modes `auto`, `fts`, `like`, `title`; scope prefixes `user:`, `assistant:`, `thought:`, `patch:`, `tool:` |
| `opencode_session_read` | read | `sid?`, `messageID?`, `force=false`, `current_sid?`, `db_path?` | `{sid, mid, role, ts, parts:[{id, ordinal, type, text}]}` | Part text capped at 4000 chars; compaction skipped unless `force` |
| `opencode_session_info` | read | `sid?`, `current_sid?`, `db_path?` | `{sid, title, dir, parentID, revert, ts}` | `revert` is truncated to 300 chars |
| `opencode_session_transcript` | read | `sid?`, `limit=10`, `cursor?`, `force=false`, `current_sid?`, `db_path?` | `{sid, messages:[{sid,mid,ts,role,parts:[{ordinal,type,text}]}], nextCursor?}` | Newest first; part text capped at 160 chars; compaction skipped unless `force` |
| `opencode_session_fork` | ask | `sid?`, `messageID?`, `confirm=false`, `current_sid?`, `intent*` | `preview`, or `{forked:{sid,title}, from}` | `POST /session/{sid}/fork`; the body carries `messageID` only; busy check |
| `opencode_session_rename` | ask | `sid?`, `title`, `confirm=false`, `current_sid?`, `intent*` | `preview`, or `{renamed:{sid,title}}`, or `{skipped:"unchanged", sid}` | `PATCH /session/{sid}`; empty title rejected; skip-if-unchanged |
| `opencode_session_part_update` | ask | `sid?`, `messageID?`, `partID?`, `text`, `confirm=false`, `current_sid?`, `intent*` | `preview`, or `{updated:{sid,partID}}`, or `{skipped:"unchanged", ...}` | Requires materialised `session_part` rows; text parts only; PATCHes the full part |
| `opencode_session_todo_update` | ask | `sid?`, `todos="[]"`, `confirm=false`, `current_sid?`, `intent*` | `preview`, or `{approved:true, note, sid, todos}` | The serve surface has GET only, so confirm returns an approved payload for the builtin todo tool |
| `opencode_session_message_remove` | deny | `sid?`, `messageID?`, `confirmHash?`, `current_sid?`, `intent*` | `preview`, or `{executed, target, result, export_backup, order}` | `DELETE /session/{sid}/message/{messageID}`; backup is a message GET |
| `opencode_session_part_remove` | deny | `sid?`, `messageID?`, `partID?`, `confirmHash?`, `current_sid?`, `intent*` | `preview`, or `{executed, target, result, export_backup, order}` | `DELETE .../part/{partID}`; requires materialised `session_part` rows |
| `opencode_session_revert` | deny | `sid?`, `messageID?`, `partID?`, `confirmHash?`, `current_sid?`, `intent*` | `preview`, or `{executed, target, result, export_backup, order}` | `POST /session/{sid}/revert`; backup is a message GET |
| `opencode_session_unrevert` | deny | `sid?`, `confirmHash?`, `current_sid?`, `intent*` | `preview`, or `{executed, target, result, export_backup, order}` | `POST /session/{sid}/unrevert`; backup is a session GET |
| `opencode_session_remove` | deny | `sid?`, `confirmHash?`, `current_sid?`, `intent*` | `preview`, or `{executed, target, result, export_backup, order}` | `DELETE /session/{sid}`; refuses the current session when `current_sid` matches; backup is the last 20 messages |

Signature honesty: `sid` is genuinely optional because it can resolve from
`current_sid`, but `messageID` and `partID` are declared optional only for
schema uniformity - `check_id()` rejects empty values, so the tools that use
them require them in practice.

## Annotations and routing honesty

Each tool declares MCP annotations, and mcpproxy routes a call by them:

| Annotation set | Fields | Routed as | Tools |
| --- | --- | --- | --- |
| Read | `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`, `openWorldHint=false` | `call_tool_read` | list, search, read, info, transcript (5) |
| Write | `readOnlyHint=false`, `destructiveHint=false`, `idempotentHint=false`, `openWorldHint=true` | `call_tool_write` | fork, rename, part_update, todo_update (4) |
| Destructive | `readOnlyHint=false`, `destructiveHint=true`, `idempotentHint=false`, `openWorldHint=true` | `call_tool_destructive` | message_remove, part_remove, revert, unrevert, remove (5) |

The annotations match behaviour: read tools only read, ask tools mutate through
the serve bridge, and destructive tools delete or roll back state. Every
modifying tool also carries the routing gate: execution without a non-empty
`intent_reason` is refused, and `intent_data_sensitivity` is validated against
the four allowed values. `todo_update` is annotated as a write even though it
does not mutate through serve - it returns a payload for the builtin todo tool.

## `db_path` per-call override

`db_path` exists only on the five read tools. `None` means the default live
database (`$HOME/.local/share/opencode/opencode.db`). The value is passed to
`ro.open_ro()` and to `fts.sidecar_for()`, which derives a separate sidecar
file from the SHA-1 of the absolute path, so a foreign database never pollutes
the shared index. The override is always opened read-only and is never used by
a write tool.

## `current_sid` vs `sid`

- `sid` is optional. `None`, an empty string or the literal `current` resolves
  to `current_sid` through `curate.resolve_sid()`.
- MCP has no tool context, so `current_sid` must be supplied by the caller when
  `sid` is omitted. Otherwise the tool returns
  `error: pass sid or current_sid (MCP has no ToolContext)`.
- The resolved identifier is validated by `bridge.check_id()` against
  `^[A-Za-z0-9][A-Za-z0-9._\-]{0,120}$`.
- The plugin is the counterpart: it resolves `current` against
  `ctx.sessionID` automatically.

## Dry-run / confirm / confirmHash

- **Ask tier.** With `confirm=false` (the default) the tool returns a
  `preview` containing the `confirmHash` and the conflict order, and performs
  no mutation. With `confirm=true`, the gate requires `intent_reason`, a valid
  sensitivity, and an idle session; then it executes.
- **Deny tier.** Without `confirmHash` the tool returns the same `preview`.
  With a `confirmHash` it must equal the first 16 hex chars of the SHA-256 of
  the canonical target JSON (sorted keys, compact separators); a mismatch is
  an error. After the hash gate it requires `intent_reason`, a valid
  sensitivity and an idle session, attaches an export backup, then executes.
- Because the hash covers the exact target, any changed argument invalidates a
  previously previewed hash.
- Conflict order, verbatim:
  `dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite`.
  `rename` and `part_update` report `skipped: unchanged` when the value already
  matches.

## Output caps

| Cap | Value | Mechanism |
| --- | --- | --- |
| Whole payload | 20000 chars | `cap_output` appends `[truncated:output-cap]` |
| Part text in `read` | 4000 chars | `_snip(..., 4000)`; `maxPartChars` in the manifest |
| Part text in `transcript` | 160 chars | `_snip(..., 160)` |
| Search snippet | 300 chars | FTS highlight window, then `snippet()` |
| List title | 120 chars | `_snip(..., 120)` |
| Backup excerpt in output | 2000 chars | `export_backup[:2000]` |
| Bridge response body | 20001 bytes | `MAX_BODY` in `bridge.py` |

Every payload is redacted before it is capped, and control characters are
stripped (newline and tab are kept).

## Cursor paging

- Cursors are opaque base64url blobs of `{"v":1,"o":<offset>}`; the server
  never persists them.
- No cursor means the first page. No `nextCursor` in the response means the
  end of the results.
- `list` and `transcript` fetch `page_size + 1` rows, where
  `page_size = min(limit, 20)`, to detect whether another page exists.
- `search` slices the hit list with `page_slice()`; the page size is the
  effective limit (`PAGE_SIZE = 20` is the default constant).
- Offsets are bounded to 0-1000000. A malformed cursor raises
  `invalid cursor (-32602)`.

## Error model

Registered tools never let an exception escape: each wrapper catches
`Exception` and returns `_err(exc)`, a redacted and capped string of the form
`error: <message>`. The logic functions themselves raise:

- `ValueError` - bad id shape, unknown mode, missing session/message/part,
  non-SELECT SQL, malformed cursor, part-level edit with an empty
  `session_part`, missing `current_sid`, invalid todos JSON.
- `PermissionError` - serve origin not in the loopback allowlist.
- `RuntimeError` - the serve bridge returned HTTP status >= 400.
- `ConnectionError` - no reachable serve base; the message lists the tried
  candidates and how to set `OPENCODE_SERVE_URL`.
- `NeedsConfirm` / `Denied` / `BusyError` - the curation gates.

The `(-32602)` marker is carried inside the error text; the tool wrapper
returns it in-band rather than as a JSON-RPC error.

## Serve compatibility

Read tools never touch serve: they open the database read-only. The write
bridge (`mcp/sessoria/bridge.py`) speaks the desktop v2 serve API rooted at
`/api/session...` (migrated 2026-12-16 from the legacy v1 `/session...`
paths: those now only answer the SPA with 200 `text/html`, which the probe
rejects). Discovery probes `GET /api/session?limit=1` and accepts only HTTP
200 with a serve JSON marker (a list of objects or an envelope carrying
`data`/`sessions`/`items`); an HTML page or an unauthenticated 401 is
rejected. Route names below were mirrored from the shipped desktop 2.5.1
cli strings.

| Tool group | v2 route (post-migration) | Status |
| --- | --- | --- |
| list, search, read, info, transcript (read) | not used - reads work on the read-only database | n/a |
| fork | `POST /api/session/{sid}/fork` | present in v2 |
| rename | `GET` / `PATCH /api/session/{sid}` | present in v2 |
| remove | `DELETE /api/session/{sid}`; backup `GET /api/session/{sid}/message?limit=20` | present in v2 |
| message_remove | `GET` / `DELETE /api/session/{sid}/message/{messageID}` | present in v2 |
| revert | `POST /api/session/{sid}/revert` | present in v2 (v2 also exposes revert/stage and revert/commit) |
| unrevert | no v2 route | fails closed (4xx) |
| part_update, part_remove | no per-part PATCH/DELETE route in v2 | fail closed (4xx) |
| todo_update | no `GET /api/session/{sid}/todo` in v2 | preview shows the fetch error; confirm still returns the approved payload (no serve write) |
| busy status | no `/api/session/status` route in v2 | degrades to `{}` - the guard never blocks on unknown status |

The v2 serve requires HTTP Basic auth: without credentials `GET /api/session`
answers 401 JSON, and discovery plus every write tool fail closed with
`opencode serve unreachable`. Credentials must be present in the MCP process
environment as `OPENCODE_SERVER_USERNAME`/`OPENCODE_SERVER_PASSWORD` (the hub
per-server env dict for `chat-operation-sessions` is the delivery channel).

Compatibility is endpoint-level, not just auth-level: a v1-to-v2 shim
against a read-only snapshot proved fork, rename, todo_update, remove (with
`allowNoBackup` after the 404 backup) and the current-session refusal, while
part_update failed (no text part endpoint). The message-list backup is
attempted first; if it 404s on a given snapshot, re-run with
`allowNoBackup=true` (flagged deviation: destructive op without a backup).

Configuration: point `OPENCODE_SERVE_URL` at the live serve (loopback only)
and set `OPENCODE_SERVER_USERNAME`/`OPENCODE_SERVER_PASSWORD` when it requires
Basic auth. A dead port (for example the default 4096 with nothing listening)
fails every write tool closed.

## Manifest pin

`mcp/tools.json` is the frozen tool-definition manifest:

1. Generate it with `python3 mcp/__main__.py --dump-tools` (the server's
   `manifest()` sorts tools by name and emits `name`, `description`,
   `maxOutputChars`, `maxPartChars`, `limitMax` and `annotations`).
2. The SHA-256 of the file is pinned in `mcp/quarantine-note.md` together with
   `TOOL_VERSION` (3.0.0). The current pin is
   `7c84b05f1204ed4b58ecb816176956248754afbf623aa48c5d3a7de47ceb2084`.
3. `tests/test_stage3.py::test_manifest_file_parity` fails when the on-disk
   tool names drift from the live manifest; `test_routing_annotations` checks
   the read/write/destructive split.
4. Any tool-surface change requires regenerating the manifest, updating the
   pin, and a new human approval in the proxy. New servers are auto-quarantined;
   unquarantine is human-only and `auto_approve_tool_changes` stays false, so a
   changed description or schema re-blocks the tool until re-approved.

Deployment is prepared but not applied by an agent: `mcp/hub_add_server.json`
declares the stdio command, `SESSORIA_CORE` and an optional `OPENCODE_SERVE_URL`,
and `mcp/profile_patch.json` adds the server to a dedicated profile. Both are
dry-run artifacts for the operator.
