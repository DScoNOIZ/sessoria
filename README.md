# Sessoria

**A safe, auditable MCP server for searching and editing opencode session history.**
Package: `sessoria`.

A stdio [Model Context Protocol](https://modelcontextprotocol.io) server that
gives an AI agent a safe, auditable way to search and edit opencode session
history: one read-only search core, one stdio MCP server, and one opencode
plugin exposing the same 14 `opencode_session_*` tools.

> **AI-generated code under human control.** This project was developed by
> artificial intelligence under human direction and review. It is provided
> "AS IS", without warranty of any kind. Read [DISCLAIMER.md](DISCLAIMER.md)
> before use.

**Languages:** [English](README.md) | [Русский](README.ru.md) |
[Español](docs/i18n/abstracts.md#espanol) |
[Deutsch](docs/i18n/abstracts.md#deutsch) |
[中文](docs/i18n/abstracts.md#chinese)

<!-- Badges: add CI/release badges here once public workflows exist. -->
`License: MIT-0` · `MCP spec target: 2025-11-25` · `Python >= 3.10`

## Features

- **One contract, three surfaces** - Python core (`src/`), FastMCP stdio server (`mcp/`), opencode plugin (`plugin/`).
- **Read-only search** - the opencode database is opened read-only with a WAL-aware `mode=ro` handle (`immutable=1` only as a fallback for read-only media, where it can read a stale WAL snapshot) behind a SELECT-only guard; the FTS5 index lives in a sidecar cache, never in the live database.
- **Safe edits** - every mutation goes through the loopback `opencode serve` HTTP bridge; no raw SQL writes.
- **Tiered tools** - 5 read-only, 4 ask-gated, 5 destructive deny-by-default (hash confirmation + export backup).
- **Bounded, redacted output** - secrets redacted, control characters stripped, 20,000-char payload cap, 4,000-char part cap.
- **Scope-aware FTS5** - `user:`, `assistant:`, `thought:`, `patch:`, `tool:` prefixes; `auto`, `fts`, `like` and `title` modes; opaque cursor paging.
- **MCP 2025-11-25 target** - stdio transport, routing annotations, bounded tool schemas.

## Architecture

Three surfaces share one core:

- `src/` - Python core: read-only SQLite access, bounds, redaction, FTS5 sidecar, search, curator gates.
- `mcp/` - FastMCP stdio server exposing the 14 tools; `bridge.py` is the only write path (loopback HTTP to `opencode serve`).
- `plugin/` - opencode TypeScript plugin exposing the same 14 tools; `guards.ts` mirrors the Python gates.

Reads go directly to the opencode database (read-only) and its search sidecar; writes go only through the serve bridge. See [docs/architecture.md](docs/architecture.md) for the data flow and module map.

## Tools

All 14 tools share the `opencode_session_` prefix. The MCP server and the plugin expose the same set.

| Tool | Tier | Purpose |
| --- | --- | --- |
| `opencode_session_list` | read | List sessions newest-first; title filter; cursor paging. |
| `opencode_session_search` | read | FTS5 search over history with scope prefixes. |
| `opencode_session_read` | read | Read one message with its parts. |
| `opencode_session_info` | read | Session metadata (title, timestamps, parent, revert state). |
| `opencode_session_transcript` | read | Bounded transcript, newest first; compaction only with `force`. |
| `opencode_session_fork` | ask | Fork a session at a message into a new session. |
| `opencode_session_rename` | ask | Rename a session (skip-if-unchanged). |
| `opencode_session_part_update` | ask | Update a text part (full part PATCH, ids preserved). |
| `opencode_session_todo_update` | ask | Todo change; returns an approved payload for the builtin todo tool. |
| `opencode_session_message_remove` | destructive | Delete a message; needs `confirmHash` + backup. |
| `opencode_session_part_remove` | destructive | Delete a part; needs `confirmHash` + backup. |
| `opencode_session_revert` | destructive | Revert a session to a message. |
| `opencode_session_unrevert` | destructive | Restore reverted messages. |
| `opencode_session_remove` | destructive | Delete a whole session (never the current one). |

## Install

Requirements: Python >= 3.10 and FastMCP >= 3 (`pip install fastmcp`). Node.js and Bun are only needed for plugin development and tests.

### MCP server (stdio)

1. Register the server with your MCP hub using the template in `mcp/hub_add_server.json` (stdio, `python3 -u mcp/__main__.py`, env `SESSORIA_CORE` and `OPENCODE_SERVE_URL`; `CHATOP_CORE` is the legacy fallback name).
2. New servers are auto-quarantined: a human reviews the 14 tool definitions and approves them. Approval is never performed by an LLM, and a later schema change re-blocks the tools until re-approved. See `mcp/quarantine-note.md`.
3. Optionally add the dedicated `sessions` profile from `mcp/profile_patch.json`.
4. Run it yourself: `python3 mcp/__main__.py` (add `--dump-tools` to print the manifest).

### opencode plugin

Add the `plugin/` directory to the `plugin` array in `opencode.json`. If you copy the plugin elsewhere, keep the `plugin/` + `src/` layout or set `SESSORIA_CORE` to the repository root.

## Usage

Search history with a scope prefix (JSON tool call):

```json
{"tool": "opencode_session_search", "args": {"query": "user:migration", "mode": "auto", "limit": 10}}
```

Read one message (the plugin resolves `sid: "current"`; the MCP server has no tool context, so pass `sid` or `current_sid` explicitly):

```json
{"tool": "opencode_session_read", "args": {"current_sid": "<session-id>", "messageID": "<message-id>"}}
```

Preview a destructive action (the preview returns the `confirmHash`), then execute:

```json
{"tool": "opencode_session_message_remove", "args": {"sid": "<session-id>", "messageID": "<message-id>", "confirmHash": "<hash from the preview>"}}
```

CLI search from the Python core:

```bash
python3 -m src.cli_search "assistant:flaky test" --mode auto --limit 5
```

## Configuration

| Variable | Used by | Meaning |
| --- | --- | --- |
| `SESSORIA_CORE` | plugin, MCP | Repository root that holds `src/` and `mcp/`. The MCP entrypoint defaults it to the repo root; set it when the plugin is copied elsewhere. `CHATOP_CORE` is accepted as a legacy fallback when `SESSORIA_CORE` is unset. |
| `OPENCODE_SERVE_URL` | MCP bridge | Loopback base URL of `opencode serve`, e.g. `http://127.0.0.1:4096`. When unset, the bridge discovers the live desktop sidecar port; pin it to override. Only loopback hosts are accepted. |
| `OPENCODE_SERVER_USERNAME` | MCP bridge | Basic-auth username for the desktop serve endpoint. |
| `OPENCODE_SERVER_PASSWORD` | MCP bridge | Basic-auth password; sent only when both username and password are set. |
| `SESSORIA_SIDECAR_DIR` | MCP | Directory for the FTS5 sidecar cache. Default: `$XDG_CACHE_HOME/sessoria` or `~/.cache/sessoria`. Point it at a tmpfs (e.g. `/dev/shm/sessoria`) to keep the derived index in RAM. |
| `SESSORIA_SIDECAR_TTL` | MCP | Seconds before the sidecar is considered stale and rebuilt on the next search. Default `300`. |
| `SESSORIA_SIDECAR_MAX_AGE` | MCP | Seconds after which unused per-database sidecars and leftover temp builds are pruned automatically. Default `86400`. |

### Serve compatibility

- Read-only tools (list, search, read, info, transcript) need no serve; they read the database directly.
- Write tools (fork, rename, part update, todo update, remove, revert/unrevert) need a reachable serve: set `OPENCODE_SERVE_URL` (loopback only) and `OPENCODE_SERVER_USERNAME`/`OPENCODE_SERVER_PASSWORD` when it requires Basic auth.
- The OpenCode v2 desktop serve (`/api` root, Basic auth) is not directly compatible: the bridge targets the legacy `/session...` API, so v2 is rejected and write tools fail closed with `opencode serve unreachable`.

## Development & Testing

See [docs/testing.md](docs/testing.md) for the full matrix. Quick gates:

```bash
pytest -q
ruff check .
npx --yes -p typescript@6.0.3 tsc -p plugin/.check/tsconfig.json --noEmit
bun test plugin/guards.test.ts
python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json
```

## Security

See [SECURITY.md](SECURITY.md). Short version: database access is read-only, the write bridge is loopback-only, every output is redacted and bounded, and destructive tools are deny-by-default with a hash confirmation and an export backup.

## License

Released under the MIT-0 (MIT No Attribution) license.

Copyright 2026 AliveDedSec in collaboration with AGI

Attribution is appreciated but not required; see [NOTICE](NOTICE).

Repository: https://github.com/DScoNOIZ/sessoria
