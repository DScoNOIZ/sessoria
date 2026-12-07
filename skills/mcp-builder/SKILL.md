---
name: mcp-builder
description: "Build spec-pinned MCP servers (stdio-first, paginated, bounded, FTS5) that pass mcpproxy quarantine. Use when creating or extending an MCP server. Triggers: mcp build, mcp server, mcp create, mcp extend, mcp server build, mcp spec, mcp stdio, mcp FTS5, mcp pagination, mcp quarantine."
metadata:
  related_skills: [mcp-auditor]
  triggers: [mcp build, mcp server, mcp create, mcp extend, mcp server build, mcp spec, mcp stdio, mcp FTS5, mcp pagination, mcp quarantine, mcp server create, zero-deps]
---

# MCP Builder

Build quality MCP servers pinned to spec `2026-07-28` (current stable; compatibility floor `2025-11-25`).
After building, hand off to `mcp-auditor` for red-team audit.

## Language Priority (Zero-Dependency)

Default order for a native MCP server:

1. **Zig** — zero-dep std (`std.json`, `std.fs`, `std.process`), tiny static binaries, first-class cross-compilation. Cost: pre-1.0 std churn; pin the compiler version. No official MCP SDK: hand-roll the JSON-RPC stdio subset.
2. **Rust** — std-only next: stable `std::io/fs/process`, compile-time memory safety, tooling (`clippy`, `miri`, `rust-analyzer`). No JSON in std: vendor a small parser or use an external crate only when justified. `rmcp` is the official SDK when dependencies are allowed.
3. **C / C++** — only for an existing ABI, kernel-adjacent code, or a library that must be reused.
4. **Python / TypeScript** — prototyping, glue, or the MCP surface when an official SDK is mandatory. Never the final native artifact without a dependency justification.

Rules: no dependency for glue code; no prototype modules in production; no size or speed claim without measurements.

Safety note: Rust catches memory-safety and data-race bugs at compile time, not logic bugs. Zig checks bounds/overflow/null only in Debug and ReleaseSafe; use ReleaseSafe for production unless a measured reason forbids it.

## Spec Target

| Version | Status | Action |
|---|---|---|
| `2024-11-05` | Legacy SSE | Fallback only, never new builds |
| `2025-03-26` | Streamable HTTP `/mcp` | Remote option only |
| `2025-06-18` | Stable baseline | Pin minimum compatibility here |
| `2025-11-25` | Previous stable | Compatibility floor; keep its feature set working |
| `2026-07-28` | **Build target** | Current stable: stateless `_meta`, `server/discover`, MRTR retry, `subscriptions/listen`; removes `ping`, `setLevel`, `roots_list_changed`; deprecates roots and sampling. Stay MRTR-ready (max 8 rounds), no server-initiated RPC |

See `references/spec-target.md`.

## Transport: stdio Primary

Same-machine server: stdio. No ports, no auth, `stdout` carries RPC only, `stderr` carries logs. HTTP only for a shared remote server, then localhost + Origin check + OAuth 2.1 PKCE + HTTPS. Never start new SSE. See `references/transport.md`.

## Capabilities

| Capability | Methods | Notes |
|---|---|---|
| Tools | `tools/list`, `tools/call` | `listChanged:true`, deterministic order, strict input/output schemas |
| Resources | `resources/list`, `resources/read` | Subscribe only when live data needs it |
| Prompts | `prompts/list`, `prompts/get` | String args, `list_changed` |
| Completion | `completion/complete` | Argument autocompletion |
| Progress / cancel | `progress`, `cancelled`, `message` | Long calls report progress, honor cancellation |
| Elicitation | `elicitation/create` | Form + URL modes for user input |
| Sampling | `sampling/*` | Opt-in only, requires human approval |
| Roots | `roots/list` | Project scope; do not depend on `roots_list_changed` |
| Skills (extension) | `skills/list`, `skills/get` (+ `resources/directory/read` when `directoryRead:true`) | Beta `io.modelcontextprotocol/skills`; requires `resources`; declared in `server/discover` `extensions` |

See `references/capabilities.md`.

## Pagination and Output Bounds (Verbatim, Never Compress)

| Knob | Value | Knob | Value |
|---|---|---|---|
| `limit` default / max | `10` / `50` (tools: `20` max) | `page_size` | `20` |
| `max_per_session` | `3-5` | `snippet` | `160-300` chars |
| `maxPartChars` | `4000` | `maxOutputChars` | `20000-30000` |
| Raw-match cap | `200` | Cache TTL | `300` s |
| Regex query | `<=300` chars | Literal query | `<=1000` chars |

Cursors are opaque: pass through verbatim, never persist; absent `nextCursor` means end; invalid cursor returns `-32602`.
FastMCP: set `list_page_size` when exposing 100+ tools, `cache_ttl` per SEP-2549.
See `references/pagination-bounds.md`.

## Search: FTS5 Now, Hybrid Opt-in Later

Ship FTS5-only (offline, zero API key, 30-40 ms warm): `part_fts` table + trigram index, `json_valid` guards, single-term and multi-term AND, regex as a separate opt-in mode, parsed-row dedup.
Hybrid (sqlite-vec + FTS5, RRF `k=60`) only as opt-in BYOK for paraphrase queries; it costs ~50x latency plus an embedding key.
See `references/fts-patterns.md`.

## Edits: MCP Stays Read-Only

Mutations go through the `opencode serve` OpenAPI bridge (`/doc`, `/session/{id}/prompt_async`, `/file/*`, `/api/pty`, `/api/event`), never through direct DB writes. Conflict order: `dry_run` -> `fork` (new UUID) -> `update` (skip-if-unchanged) -> explicit `overwrite`. Always expose `revert` and `diff`. Enforce duration, path scope, file count, and forbidden-command contracts, with kill/extend on the job cursor.
See `references/serve-bridge.md`.

## mcpproxy Fit

| mcpproxy surface | Builder obligation |
|---|---|
| `retrieve_tools` BM25, `limit<=100` | Short distinct tool names + one-line descriptions; quarantined servers are excluded from discovery |
| Annotation routing `read\|write\|destructive` | Set all 5 annotations honestly; pessimistic default is `write` |
| Profiles + agent tokens, `intent_*` fields | Declare least-privilege scope so tokens can confine the server |
| Quarantine + `trust_mode auto\|scan\|manual` | Expect auto-quarantine; pin version + hash; any def change re-blocks until approved |
| `read_cache` truncation paging | Emit bounded outputs so results rarely truncate |
| `code_execution` batched `call_tools` | Keep tools independent and idempotent for sync fan-out |
| TOON | Return uniform arrays (TOON-friendly flat keys); keep schemas and call args as JSON |

See `references/mcpproxy-fit.md`.

## Registry and Versioning

Publish semver versions through the MCP registry (`server.json`, camelCase changelog); semver ranges are rejected, latest-marking applies.
See `references/registry-versioning.md`.

## Workflow

1. Scaffold stdio-first server in the highest-priority viable language (see Language Priority), pin `2026-07-28`.
2. Declare tools/resources/prompts with strict schemas and honest annotations.
3. Implement opaque-cursor pagination and the bounds table above.
4. Add FTS5 search per `references/fts-patterns.md`; keep MCP read-only.
5. Run `scripts/scaffold_check.py` against the tool manifest.
6. Hand off to `mcp-auditor` for audit before registry publish.

## References

- `references/spec-target.md` — version pin and feature matrix
- `references/transport.md` — stdio vs Streamable HTTP decision
- `references/capabilities.md` — methods, elicitation, sampling, roots
- `references/pagination-bounds.md` — cursors, caps, FastMCP knobs
- `references/fts-patterns.md` — FTS5 schema, triggers, query modes
- `references/serve-bridge.md` — read-only MCP plus serve-bridge edits
- `references/mcpproxy-fit.md` — annotations, quarantine, TOON output shape
- `references/mcpfs-mount-fit.md` — read-only FS projection, catalog budget, argv/tool constraints
- `references/prompt-craft.md` — tool/description/instructions/error text rules, eval prompts
- `references/registry-versioning.md` — server.json, semver, publish

Related skill: `mcp-auditor` (audit, fix, and optimize this server).

## When to Use
- Use when creating or extending an MCP server; triggers as listed; hand off to `mcp-auditor` after building.
- Build spec-pinned servers (stdio-first, paginated, bounded, FTS5) that pass mcpproxy quarantine.

## Prerequisites
- Pin spec `2026-07-28` (compatibility floor `2025-11-25`); use Language Priority; no dependency for glue; no prototype in production.
- Require strict schemas, honest annotations, least-privilege scope; keep MCP read-only; edits via serve bridge per `references/serve-bridge.md`.

## How to Run
- Follow `## Workflow`; scaffold stdio-first, implement bounded outputs + FTS5, run `scripts/scaffold_check.py`, then `mcp-auditor`.
- Command names shown are existing; no new command is invented.

## Quick Reference
- Spec Target `2026-07-28`; Transport stdio primary; Pagination and Output Bounds verbatim; FTS5-only; mcpproxy fit; read-only edits.
- Safety: no unsafe claims; no size/speed claim without measurements; no server-initiated RPC; quarantine expectations per `references/mcpproxy-fit.md`.

## Procedure
- Follow `## Workflow`; this section adds no steps and does not duplicate it.

## Pitfalls
- Follow hard rules; no `ctx`-style exceptions invented; no SSE; no roots_list_changed dependence; invalid cursor `-32602`; honor cancellation; no secret leakage.
- No dependency for glue; no prototype in production; no size/speed claim without measurements; keep MCP read-only; conflict order `dry_run`→`fork`→`update`→`overwrite`.

## Verification
- Not verified by this edit; no build/scaffold/audit test run is claimed.
- Run `scripts/scaffold_check.py` + `mcp-auditor` handoff; require actual output + exit codes; mark UNVERIFIED.