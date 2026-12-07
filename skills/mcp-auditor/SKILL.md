---
name: mcp-auditor
description: "Red-team audit MCP servers for poisoning, injection, leaks, DoS; fix and optimize. Use when reviewing, hardening, or tuning an MCP server. Triggers: mcp audit, mcp security, mcp hardening, mcp optimization, mcp poisoning, mcp injection, mcp leaks, mcp DoS, mcp security audit."
metadata:
  related_skills: [mcp-builder]
  triggers: [mcp audit, mcp security, mcp hardening, mcp optimization, mcp poisoning, mcp injection, mcp leaks, mcp DoS, mcp security audit, mcp red team, zero-deps]
---

# MCP Auditor

Red-team audit, fix, and optimization pass for an MCP server built with `mcp-builder`. Audit first, fix second, optimize third, verify last.

## Threat Matrix

| # | Threat | Severity | Fix Pointer |
|---|---|---|---|
| 1 | Tool poisoning (TPA) / shadowing / rug-pull | Critical | `references/audit-checklist.md` item 1 |
| 2 | Prompt / indirect injection via tool outputs | High | `references/audit-checklist.md` item 2 |
| 3 | Permission bypass / least-privilege violation | High | `references/audit-checklist.md` item 3 |
| 4 | OAuth / SSRF (`resource_metadata`, `javascript:` URLs, CVE-2025-58444) | Critical | `references/audit-checklist.md` item 4 |
| 5 | Secret leak in outputs, logs, or errors | High | `references/audit-checklist.md` item 5 |
| 6 | Schema poisoning / weak validation | High | `references/audit-checklist.md` item 6 |
| 7 | DoS via unbounded outputs (caps, timeouts) | Medium | `references/audit-checklist.md` item 7 |
| 8 | Path traversal / command injection | Critical | `references/audit-checklist.md` item 8 |
| 9 | Unsafe regex / ReDoS | Medium | `references/audit-checklist.md` item 9 |
| 10 | WAL / DB write hazard on live files | High | `references/audit-checklist.md` item 10 |
| 11 | Stale-read vs live-service confusion | Medium | `references/audit-checklist.md` item 11 |
| 12 | Server-delivered skills (MCP Skills extension) / skill rug-pull | High | `references/audit-checklist.md` item 12 |
| 13 | mcpfs mount surface (credentials, catalog DoS, stale cache) | Medium | `references/audit-checklist.md` item 13 |

Full checklist with probes: `references/audit-checklist.md`.
Fix snippets: `references/fix-patterns.md`.

## Optimization Levers

| Lever | Action | Target |
|---|---|---|
| Indexes | FTS5 `part_fts` + trigram, `json_valid` guards | 30-40 ms warm queries |
| Caching | Sidecar TTL `300` s, FastMCP `cache_ttl` (`ttlMs`) | Bounded staleness, fewer rebuilds |
| Batching | mcpproxy `code_execution` batched `call_tools` | One fan-out round-trip |
| Snippet budgets | `160-300` chars, `maxPartChars 4000`, `maxOutputChars 20000-30000` | Fewer `read_cache` pages |
| Hybrid RRF | sqlite-vec + FTS5, RRF `k=60`, opt-in BYOK only | Paraphrase recall only |
| TOON | Flat keys, uniform arrays at result boundary | ~40-59% fewer context tokens |

Details: `references/optimization.md`.

## Workflow

1. Run `scripts/scan_mcp.py <server-dir>` for automated findings.
2. Work the checklist top to bottom; record severity per finding.
3. Apply fix patterns; confirm destructive tools gate outside the LLM loop.
4. Apply optimization levers without weakening any fix.
5. Re-run the scanner plus `references/verify-commands.md` until green.
6. Send structural changes back to `mcp-builder`; publish only when green.

## References

- `references/audit-checklist.md` — 13 threats, probes, severity
- `references/fix-patterns.md` — copy-paste mitigations
- `references/optimization.md` — indexes, caching, batching, TOON
- `references/verify-commands.md` — scanner, tests, CI gates

Related skill: `mcp-builder` (rebuild or extend the server under audit).

## When to Use
- Use for red-team audit, hardening, poisoning/injection/leak/DoS review, fix, and optimization of an MCP server; triggers as listed.
- Audit first, fix second, optimize third, verify last; send structural changes back to `mcp-builder`.

## Prerequisites
- Requires an MCP server under audit, preferably built with `mcp-builder`.
- Requires `references/audit-checklist.md`, `references/fix-patterns.md`, `references/verify-commands.md`, and `scripts/scan_mcp.py`; confirm destructive tools gate outside the LLM loop.

## How to Run
- Run `scripts/scan_mcp.py <server-dir>`, then work the checklist; apply fix patterns and optimization levers without weakening fixes.
- Re-run scanner + verification per Workflow; command name shown is existing, not newly invented.

## Quick Reference
- Threat Matrix: 13 threats; full checklist `references/audit-checklist.md`; fixes `references/fix-patterns.md`.
- Optimization Levers: indexes, caching, batching, snippet budgets, hybrid RRF, TOON; details `references/optimization.md`.

## Procedure
- Follow `## Workflow`; this section adds no steps and does not duplicate it.

## Pitfalls
- Do not weaken any fix while optimizing; do not add dependencies for glue; keep destructive gating outside the LLM loop.
- Check TPA/shadowing, injection, privilege, OAuth/SSRF, secrets, schema, DoS, traversal, ReDoS, WAL, stale-read, server-delivered skills, mcpfs mount surface as in Threat Matrix.

## Verification
- Not verified by this edit; no scanner/test run is claimed.
- Re-run scanner + `references/verify-commands.md` until green; require actual output + exit codes; mark UNVERIFIED.