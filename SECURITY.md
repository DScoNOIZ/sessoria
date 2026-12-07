# Security Policy

## Supported versions

Only the latest state of the default branch is supported. This project does not maintain LTS branches. The MCP tool manifest is versioned separately (`TOOL_VERSION` in `mcp/sessoria/__init__.py`, currently 3.0.0).

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Security contact: use GitHub private vulnerability reporting at
https://github.com/DScoNOIZ/sessoria/security/advisories/new
(Security -> Report a vulnerability). If it is unavailable, open a minimal
issue at https://github.com/DScoNOIZ/sessoria/issues without exploit details
and ask for a private channel.

Include: affected component (`src/`, `mcp/` or `plugin/`), version or commit, reproduction steps, impact, and any suggested fix. Reports are acknowledged as soon as the maintainer has a working channel.

## Scope

In scope:

- The Python core, MCP server and opencode plugin in this repository.
- The serve-bridge client, identifier validation, permission gates and output bounds/redaction.

Out of scope:

- The opencode host application and its serve API.
- FastMCP and other third-party dependencies (report those upstream).
- Attacks that require an already-compromised machine or a malicious local user with equivalent access.

## Threat model (brief)

- **Read path:** the opencode database is opened read-only (`immutable=1`, fallback `mode=ro`) behind a SELECT-only guard. The FTS5 sidecar is a separate cache and is never written into the live database.
- **Write path:** mutations go only through the loopback `opencode serve` HTTP bridge. The loopback allowlist is checked before any request, identifiers must match a strict shape, paths are fixed templates (no shell), requests are time-limited and responses bounded, and Basic auth is supported.
- **Output:** secrets are redacted, control characters stripped, and payloads capped (20,000 characters per result, 4,000 per part).
- **Destructive tools:** deny-by-default. They require the `confirmHash` from a dry-run preview plus an automatically attached export backup, refuse while the session is busy, and never remove the current session.
- **MCP surface:** tools carry routing annotations (read-only / write / destructive). The hub quarantines a new server until a human reviews and approves its tool definitions; approval is never delegated to an LLM.

## Safe use

Keep the serve bridge on loopback, run the server on a trusted machine, avoid pasting secrets into session titles or todo payloads, and review the dry-run preview before confirming a destructive call.
