# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

No release tag exists in the repository history yet, so version 1.0.0 is
marked Unreleased.

## [1.0.0] - Unreleased

First public release: universal session search over the session database,
exposed as both an MCP server and an OpenCode plugin.

### Added

- Universal session search core: read-only access to the session database
  with title LIKE and FTS5 sidecar search, scope filtering, bounded output and
  redaction (stage1).
- MCP standards research and linked `mcp-builder`/`mcp-auditor` skills
  (stage2).
- OpenCode plugin with session search and curator edit tools (stage3).
- Universal MCP server exposing 14 session tools (list, search, read, info,
  transcript, fork, rename, part update, todo update, message/part remove,
  revert, unrevert, remove) plus hub registration artifacts (stage4).
- Deployment payloads: hub add-server JSON, dedicated `sessions` profile
  patch, and quarantine note (stage8).
- FTS5 sidecar index outside the session database (never writes to it).
- Sidecar cache location, TTL and stale-file pruning are configurable via
  `SESSORIA_SIDECAR_DIR`, `SESSORIA_SIDECAR_TTL` and `SESSORIA_SIDECAR_MAX_AGE`.

### Changed

- Project renamed to **Sessoria** (package `sessoria`): the MCP server name is
  now `sessoria`, and `SESSORIA_CORE` is the primary environment variable
  (`CHATOP_CORE` remains a documented legacy fallback).
- Search snippets clamped to the 300-character budget; `match_count`, limit
  and per-session behavior unchanged (stage6).
- Ruff configuration added (line length 100) with minimal rewraps (stage6).
- Plugin writes routed through the `input.client` loopback; hardcoded serve
  port removed (stage10).
- MCP bridge discovers the live serve port at runtime; 4096 kept as fallback
  (stage11).
- Wake loop quieted: tick 60 s, trace disabled (stage11).
- `session_search` uses `spawnSync` arguments; shell interpolation removed
  (stage12).
- Session reads mapped to the current session database schema (v2 tables)
  for the public release.

### Fixed

- Deny-tier `NeedsConfirm` escaped the tool error wrapper; it now returns a
  clean error string (stage6).
- Stale `noqa` import marker removed after the bootstrap import cleanup
  (stage6).
- `ECONNREFUSED` on every plugin write, caused by the hardcoded port and raw
  fetch (stage10).
- `$ is not a function` in every search mode when the host runs without Bun
  (stage12).
- Bridge connection failures when the serve port rotated (stage11).

### Security

- The session database is opened read-only; writes go only to the derived FTS
  sidecar.
- All output is redacted, control-stripped and capped at 20000 characters.
- Destructive tools require `intent_reason`; gates, confirm hashes, busy
  guards and backups are enforced.
- Query hardening: ReDoS shape rejection, cursor validation, loopback-only
  bridge, path traversal checks, read-only SQL guard.
- MCP hub registration uses manual trust and quarantine; tool changes require
  re-approval (`auto_approve_tool_changes` stays false).
- Shell injection surface removed by spawning with an argument array
  (stage12).
- Secret scan clean; no credentials committed (stage5).
