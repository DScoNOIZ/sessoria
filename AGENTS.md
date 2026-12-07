# AGENTS.md

Instructions for AI coding agents working in this repository.

## Repo map

| Path | Role |
| --- | --- |
| `src/` | Python core: `ro.py` (read-only SQLite), `bounds.py` (caps), `redact.py` (secret removal), `fts.py` (FTS5 sidecar), `search.py` (search modes), `curate.py` (permission gates), `cli_search.py` (CLI). |
| `mcp/` | FastMCP stdio server: `__main__.py` entrypoint, `sessoria/server.py` (14 tools), `sessoria/bridge.py` (loopback serve client), `sessoria/cursors.py` (paging), `tools.json` manifest, hub registration JSONs, `quarantine-note.md`. |
| `plugin/` | opencode TypeScript plugin with the same 14 tools; `guards.ts` mirrors `src/curate.py`; `guards.test.ts` runs under Bun; `.check/` holds the typecheck config. |
| `tests/` | Stage gates: `test_stage1.py` core, `test_stage2.py` curator, `test_stage3.py` MCP + manifest parity. |
| `docs/` | Architecture, MCP server, MCP standards, testing, deployment, troubleshooting. |
| `skills/` | `mcp-builder` (scaffold check) and `mcp-auditor` (security scan) reference skills. |

Historical stage reports were folded into `docs/` before the public release.

## Commands

Run from the repository root:

```bash
pytest -q
ruff check .
mypy src mcp                    # config in pyproject.toml [tool.mypy]
npx tsc -p plugin/.check/tsconfig.json --noEmit
bun test plugin/guards.test.ts
python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json
python3 mcp/__main__.py --dump-tools
python3 -m src.cli_search "<query>" --mode auto --limit 5
```

## Conventions

- English only in code, comments, commit messages and docs. The single exception is `README.ru.md`.
- No local paths, hostnames, usernames, emails, real session IDs or personal data in committed files. Use placeholders such as `<session-id>`.
- Every fix needs a test. Run the gates before claiming success.
- Verify by execution: quote the exact command and its output. Never claim a check passed without running it.
- Never edit deployed runtime copies; the repository is the canonical source.
- Never write raw SQL to the opencode database. Reads use the read-only handle; mutations go through the loopback serve bridge only.
- Keep permission tiers in sync across `src/curate.py` and `plugin/guards.ts`; `confirmHash` vectors must match.
- `mcp/tools.json` is generated: refresh it with `python3 mcp/__main__.py --dump-tools`; `tests/test_stage3.py` fails on drift.
- Conventional commits: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`; scopes are allowed, e.g. `fix(schema): ...`.
- Environment naming: `SESSORIA_CORE` is the primary variable; `CHATOP_CORE` is a documented legacy fallback.
