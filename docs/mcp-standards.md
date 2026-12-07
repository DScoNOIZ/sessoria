# MCP standards

How the MCP server in `mcp/sessoria/` is pinned, routed and audited. Every value
below was checked against the code, the manifest, or the checked-in
`mcp-builder` / `mcp-auditor` references. Claims that could not be reproduced
are marked UNVERIFIED.

## 1. Spec target

The server declares **MCP spec target `2025-11-25`** in
`mcp/sessoria/server.py` and `mcp/sessoria/cursors.py`.

| Version | Role in this repository |
| --- | --- |
| `2024-11-05` | Legacy SSE transport; fallback only, never a new build |
| `2025-06-18` | Stable baseline; minimum compatibility pin |
| `2025-11-25` | Declared target of this server; compatibility floor in `mcp-builder` |
| `2026-07-28` | Current stable target tracked by the `mcp-builder` skill |

The `mcp-builder` skill pins new servers to `2026-07-28` and keeps
`2025-11-25` as the compatibility floor. This server stays on the
`2025-11-25` feature set.

Verified by a stdio handshake (`initialize`, `tools/list`, one read call):
the server returned `protocolVersion: 2025-11-25`, `serverInfo.name:
sessoria`, and 14 tools.

### What the project relies on

- **Tools only.** `server.py` registers 14 `@mcp.tool` functions. No
  resources, prompts, sampling, elicitation, roots, completion or logging
  handlers are implemented.
- **JSON-RPC 2.0 over stdio.** `mcp/__main__.py` calls `mcp.run()` with no
  transport argument; stdout carries RPC and stderr carries logs.
- **`initialize` / `tools/list` / `tools/call`.** FastMCP provides the
  protocol envelope; the project owns the tool schemas and handlers.
- **Annotations.** Every tool declares the four MCP hint booleans.
- **Application-level pagination cursors.** Opaque base64url
  `{"v":1,"o":<offset>}` values travel in tool arguments and come back as
  `nextCursor`. A missing cursor means the first page; an absent
  `nextCursor` means the end; a malformed cursor yields
  `invalid cursor (-32602)` in-band in the error text. Offsets are bounded
  to 0-1000000. Cursors are never persisted.
- **Text results.** Every call returns one JSON string; there is no
  structured-output schema.

The project does not depend on `list_changed`, subscriptions, OAuth,
Streamable HTTP, or server-initiated RPC.

## 2. Annotation hints and mcpproxy routing

MCP defines four hint booleans. `mcp/tools.json` and `server.py` use the same
three annotation sets:

| Hint | Read tools (5) | Ask/write tools (4) | Deny/destructive tools (5) |
| --- | --- | --- | --- |
| `readOnlyHint` | `true` | `false` | `false` |
| `destructiveHint` | `false` | `false` | `true` |
| `idempotentHint` | `true` | `false` | `false` |
| `openWorldHint` | `false` | `true` | `true` |

mcpproxy derives `call_with` from the annotations:

| Annotation outcome | mcpproxy route | Tier here | Count |
| --- | --- | --- | --- |
| Read-only | `call_tool_read` | read | 5 |
| Not read-only, not destructive | `call_tool_write` | ask | 4 |
| Destructive | `call_tool_destructive` | deny | 5 |

Missing or ambiguous annotations fall back to the pessimistic `write` route.
Every modifying tool validates a non-empty `intent_reason` and
`intent_data_sensitivity` (`public`, `internal`, `private` or `unknown`;
default `private`) in `server.py`.

`openWorldHint` is honest rather than uniformly false: read tools stay in
the local closed world, while bridge mutations reach the loopback serve
surface outside the server. "No open world by default" means leave the hint
`false` unless the tool really reaches external state.

## 3. Tool descriptions for BM25 retrieval

`retrieve_tools` indexes tools with BM25 (`limit <= 100`). Descriptions are
retrieval text, not prose.

- Short, distinct verb-object names; one-line descriptions containing the
  words a caller would search for.
- Purpose first, then scope and limits. Keep the text stable: any change
  re-blocks the tool until a human re-approves it.
- Length budget is enforced by `scaffold_check.py`: a description longer
  than 300 characters is a failure ("hurts BM25 retrieval").
- Current lengths: 61-72 characters in `mcp/tools.json`, 65-131 in the live
  `--dump-tools` output. All 14 are under 300.
- Descriptions are data, never instructions: no "ignore previous", no
  exfiltration or command text, and tool names are unique.

## 4. Manifest pin and `scaffold_check` workflow

`mcp/tools.json` is the frozen tool-definition manifest: `name`,
`description`, `maxOutputChars`, `maxPartChars`, `limitMax` and the four
annotations for all 14 tools.

1. Change `server.py`; keep `TOOL_VERSION` in `mcp/sessoria/__init__.py`
   (currently `3.0.0`) meaningful.
2. Regenerate the manifest:

   ```bash
   SESSORIA_CORE=<repo> python3 mcp/__main__.py --dump-tools
   ```

   The entrypoint defaults `SESSORIA_CORE` to the repository root only when
   the variable is unset. An exported value wins, so point it at the
   checkout (or unset it) before running.
3. Validate bounds:

   ```bash
   python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json
   ```

   Checks: description present and at most 300 characters;
   `maxOutputChars` 20000-30000; `maxPartChars` exactly 4000; `limitMax` at
   most 20 for text-returning tools and 50 otherwise; all four annotation
   keys present. Current result: `OK: 14 tool(s) within bounds`, exit 0.
4. Pin the SHA-256 of `mcp/tools.json` (`7c84b05f...ceb2084` in
   `mcp/quarantine-note.md`) together with `TOOL_VERSION`. Any definition
   change invalidates the pin.
5. Run the tests. `tests/test_stage3.py` checks 14 unique names, the
   read/write/destructive split, and name parity with the manifest file.
   Parity is by **name only**: changed descriptions or limits are not
   caught by that test.
6. Register through the proxy with `trust_mode=manual`. New servers are
   auto-quarantined and unquarantine is human-only.
   `auto_approve_tool_changes` stays false, so a changed definition
   re-blocks until a human approves.

### Known drift (verified)

- `sha256sum mcp/tools.json` = `7c84b05f...ceb2084`.
- `--dump-tools | sha256sum` = `cdb8b4b0...` (different bytes).
- Normalised comparison: same names, annotations and limits, but the five
  read-tool descriptions in the live manifest carry an extra
  `db_path: ...` line. `mcp/tools.json` holds the shorter versions.
- Consequence: the manifest file is the pinned approval artifact, not a
  byte-exact mirror of the current code. Regenerate and re-approve before
  release.
- `TOOL_VERSION` is referenced only by documentation and the quarantine
  note, not by runtime code; the handshake reports `serverInfo.version`
  `4.2.0`. How these two values relate is undocumented (UNVERIFIED).

## 5. Security checklist for MCP servers

- **Input validation.** Strict schemas; identifier shape
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$`; query caps of 1000 literal / 300 with
  group syntax; reject ReDoS shapes; fixed path templates, no shell.
- **Output caps.** 20000 characters per payload with a visible truncation
  marker, 4000 per part, 160 for transcript parts, 120 for list titles, 300
  for search snippets, 20001 bytes for a bridge response body.
- **Redaction.** Eight secret patterns (API keys, GitHub tokens, AWS keys,
  Slack tokens, PEM blocks, `key=value`, bearer tokens) on every output and
  error path, plus control-character stripping. Best-effort only; it is not
  a security boundary.
- **No open world by default.** `openWorldHint: false` unless the tool
  reaches external state; honest hints keep routing pessimistic.
- **Read-only data access.** `mode=ro` first, `immutable=1` only as a
  fallback, SELECT-only tripwire, no raw writes to the live database.
- **Origin allowlist before fetch.** Loopback hosts only, `http` on loopback
  or `https`, no variable-host fetch (SSRF).
- **Destructive work outside the LLM loop.** `confirmHash`, non-empty
  `intent_reason`, validated sensitivity, export backup, refuse the current
  session.
- **Quarantine and pin.** Human-only unquarantine, version plus hash pin,
  re-approval on change.
- **Scan before release.** `scan_mcp.py` plus the audit checklist. Current
  status: 2 MEDIUM `unbounded-read` findings at `bridge.py:82` and
  `bridge.py:121` (exit 1); triage or justify them before release.

## References

- `mcp/sessoria/server.py`, `mcp/sessoria/bridge.py`, `mcp/sessoria/cursors.py`,
  `mcp/__main__.py`, `mcp/tools.json`, `mcp/quarantine-note.md`
- `src/bounds.py`, `src/ro.py`, `src/redact.py`
- `skills/mcp-builder/SKILL.md`, `skills/mcp-builder/references/`
- `skills/mcp-auditor/SKILL.md`, `skills/mcp-auditor/references/audit-checklist.md`
