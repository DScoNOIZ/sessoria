# Contributing

Thanks for helping improve Sessoria. This project is a small, safety-focused tool, so changes are expected to be tested and bounded.

## Development setup

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install fastmcp pytest ruff
# optional: mypy for type checks, Node.js/npx for tsc, Bun for plugin tests
```

Run the server from the repository root:

```bash
python3 mcp/__main__.py --dump-tools   # print the tool manifest
python3 mcp/__main__.py                # start the stdio server
```

## Style

- Python: `ruff` with line length 100 (`pyproject.toml`); small typed modules; no raw SQL outside the read-only guard.
- TypeScript: 2-space indent, strict mode (`plugin/.check/tsconfig.json`).
- English only in code, comments and docs (`README.ru.md` is the only translation).
- No local paths, hostnames, usernames, emails or personal data in committed files; use placeholders.
- Any output that leaves a tool must stay bounded and redacted.

## Commit convention

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>(<scope>): <summary>
```

Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`. Example: `fix(schema): map reads to the current database tables`.

## Testing requirements

- Every bug fix ships with a regression test.
- `pytest -q` must pass; `ruff check .` must be clean for changed files.
- Plugin changes: `npx tsc -p plugin/.check` and `bun test plugin/guards.test.ts`.
- Tool surface changes: regenerate `mcp/tools.json`, run `python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json`, and keep the manifest parity test green.
- Live probes need a readable local opencode database; if one is unavailable, mark the check as skipped instead of pretending it ran.

## Pull request checklist

- [ ] Tests added or updated, and passing.
- [ ] Lint and typecheck clean.
- [ ] No secrets, local paths or personal data.
- [ ] Docs updated (`README.md`, `README.ru.md` when user-facing, `docs/`, `CHANGELOG.md`).
- [ ] `mcp/tools.json` matches `--dump-tools`.
- [ ] Permission tiers still match between `src/curate.py` and `plugin/guards.ts`.
- [ ] Conventional commit title.
