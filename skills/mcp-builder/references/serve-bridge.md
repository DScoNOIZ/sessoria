# Serve-Bridge Edits (MCP Stays Read-Only)

## Policy

The MCP server is read-only. All mutations go through the
`opencode serve` OpenAPI surface, reached via a bridge:

- OpenAPI root: `opencode serve /doc`
- Session prompt: `/session/{id}/prompt_async`
- Files: `/file/*` (`/file/read`, `/file/write`, `/file/diff`, `/file/revert`)
- Jobs: `/api/pty`, `/api/event` (cursor polling, kill, extend)

Known bridges: `nmt3325/opencode-mcp-bridge` (55 s cap, job plus cursor,
pty/v2/legacy, deny/allow lists) and `Dheerax/opencode_mcp`
(SSE fan-out, contracts, checkpoints, server manager).
Do NOT cite `dmdboi`: no such repository was found.

## Conflict order (verbatim)

```
dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite
```

- `dry_run` is the default: preview the diff first.
- `fork` creates a new session UUID instead of mutating in place.
- `update` skips when content is unchanged.
- `overwrite` requires an explicit flag.
- Always expose `revert` / `unrevert` and a diff summary.

## Contract enforcement

Every bridge job declares: maximum duration, path scope, file-count limit,
and forbidden commands. Violations kill the job; long jobs poll the cursor
and may extend the deadline explicitly.
