# Testing

Test layout, how to run it, the live-database dependency, and the quality
gates for this repository. Counts and statuses are from the current tree.

## Layout

| File | Cases | Scope |
| --- | --- | --- |
| `tests/test_stage1.py` | 13 | Core: bounds, redaction, read-only guard, FTS sidecar, scoped-search regression |
| `tests/test_stage2.py` | 18 | Curator tiers and tripwires, guard invariants |
| `tests/test_stage3.py` | 16 | MCP cursors, bridge guards, manifest/annotation parity, gate parity |
| `plugin/guards.test.ts` | 11 | TypeScript permission mirrors under Bun |

Total Python: 47 cases (verified with `pytest --collect-only`). The tests are
plain `unittest.TestCase` classes; there is no `conftest.py` and no fixture
layer. Each file puts the repository root on `sys.path`.

The 2026-09-23 stage reports recorded 46 Python cases. The tree now has 47
(one extra stage-1 regression case), so per-stage numbers in old reports may
be stale.

## How to run

```bash
pytest -q                                   # whole suite from <repo>
pytest tests/test_stage1.py -q              # one stage
pytest tests/test_stage1.py::TestBounds -q  # one class
bun test plugin/                            # TypeScript guards
```

Requirements: Python 3.10+ (the code uses `str | None` union annotations),
`pytest`, and `fastmcp` importable for stage 3. The live tests need a local
`opencode.db` (next section). There is no pytest configuration beyond the
ruff entry in `pyproject.toml`.

Verified on the current tree: `47 passed` with a live database;
`40 passed, 7 skipped` with `$HOME` pointing at an empty directory.

## What each stage tests

### Stage 1 - core (`test_stage1.py`)

- `TestBounds`: limit and per-session clamps, scope parsing, output cap.
- `TestRedact`: secret patterns and PEM blocks.
- `TestROGuard`: SELECT passes; DELETE/UPDATE/INSERT/DROP/PRAGMA/ATTACH raise.
- `TestFTS`: build the FTS5 sidecar from the live database and query it; the
  SDK fallback stub raises `NotImplementedError`.
- `TestScopedSearchRegression`: a scoped query with zero FTS body rows still
  returns the title hit, against a temporary SQLite database.
- `TestLiveRO`: title LIKE, inline part types, title-mode search on the live
  database.

### Stage 2 - curator (`test_stage2.py`)

- `TestTiers`: allow/ask/deny classification and unknown-tool rejection.
- `TestTripwires`: ask without confirm; confirm allowed; compaction without
  force; busy session; destructive without hash; correct hash; wrong hash.
- `TestGuards`: no SQL in `curate.py`, `current` alias, fork payload keeps
  server-side ids, preview is bounded and redacted, backup is capped, hash is
  stable.
- `TestLiveRO`: live list/search/title-mode read.

### Stage 3 - MCP (`test_stage3.py`)

- `TestCursors`: round-trip, invalid cursor is `-32602`, page slicing.
- `TestBridge`: origin allowlist, id shape, query caps and ReDoS rejection.
- `TestManifest`: 14 unique tools, annotation routing split, name parity with
  `mcp/tools.json`.
- `TestGateParity`: fork dry-run preview, reason required to execute,
  destructive preview then wrong hash raises, current-session refusal, no
  direct sqlite/subprocess in the MCP package.
- `TestLiveRO`: list/search/info/read/transcript on the live database, each
  under 20000 characters; flat search hit keys.

## Live-database dependency

All three test files hardcode:

```python
DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
```

and guard live tests with `@unittest.skipUnless(os.path.exists(DB), ...)`.
There is no environment variable or fixture that overrides it, even though
the MCP read tools accept a per-call `db_path`.

To point the suite at a temporary copy without editing the tests:

```bash
TMP_HOME=$(mktemp -d)
mkdir -p "$TMP_HOME/.local/share/opencode"
cp ~/.local/share/opencode/opencode.db "$TMP_HOME/.local/share/opencode/opencode.db"
HOME="$TMP_HOME" pytest -q
```

`os.path.expanduser` honours `$HOME`, so the copied database is used, and the
default search sidecar (`~/.cache/sessoria/search_sidecar.db`) also
lands under the temporary home. The mechanism is verified by the empty-HOME
run (tests skip); a full run against a copied database was not executed here
(UNVERIFIED).

The tests do not write to `opencode.db`: reads go through the read-only
handle and the SELECT-only guard. `test_stage1` does build an FTS sidecar at
a fixed path under the system temp directory, and the suite may rebuild the
default cache sidecar.

## Quality gates

| Gate | Command | Exit criteria | Current status |
| --- | --- | --- | --- |
| Pytest, live DB | `pytest -q` | exit 0, all pass | 47 passed |
| Pytest, no DB | `HOME=<empty> pytest -q` | exit 0, live tests skipped | 40 passed, 7 skipped |
| ruff F | `ruff check src/ mcp/sessoria/ mcp/__main__.py tests/ --select F` | no findings | 1 finding: F401 unused import |
| ruff E | same, `--select E` | no findings | pass |
| ruff full | `ruff check .` | no findings | 121 style findings (not gated) |
| mypy (optional) | `mypy src/ mcp/sessoria/ mcp/__main__.py tests/` | exit 0 | pass: 16 files, no issues; no mypy config committed |
| Plugin typecheck | `bunx tsc --noEmit --strict -p plugin/.check/tsconfig.json` | exit 0 | pass |
| Plugin tests | `bun test plugin/` | exit 0, all pass | 11 passed |
| Scaffold check | `python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json` | exit 0, within bounds | `OK: 14 tool(s) within bounds` |
| Scan MCP | `python3 skills/mcp-auditor/scripts/scan_mcp.py ./mcp` | exit 0, no findings | FAIL: 2 MEDIUM `unbounded-read` |
| Manifest dump | `SESSORIA_CORE=<repo> python3 mcp/__main__.py --dump-tools` | 14 tools | 14; description drift vs `mcp/tools.json` |
| Live smoke | stdio `initialize` -> `tools/list` -> `tools/call opencode_session_list` | 14 tools, read call succeeds | pass (14 tools, 1 hit); mutation paths not exercised |

Notes:

- The full ruff run is a style backlog, not a release gate. `ruff --select F`
  is the correctness gate and currently fails on one unused import.
- `scan_mcp` needs triage: `bridge.py:82` is a log-tail read bounded to
  64 KiB on the normal path but unbounded if `seek` fails; `bridge.py:121`
  reads the kernel `/proc/net/tcp` pseudo-files. No code was changed here.
- `mypy` is available on the host but has no committed configuration; treat
  the command above as an ad-hoc check, not a pinned gate.
- Historical stage reports (folded into `docs/` for the public release)
  recorded a clean `scan_mcp` and zero ruff F findings. Those results are not
  reproducible on the current tree, so trust the current run.

## Fresh checkout without a database

With no `opencode.db`:

- 7 live tests skip (4 in stage 1, 1 in stage 2, 2 in stage 3).
- 40 tests pass.
- UNVERIFIED: live read-only SQL against the real schema, FTS sidecar build
  and query over real data, title/scoped search on live rows, and MCP read
  tools end to end against the live database.
- Mutation paths (fork/rename/update/remove/revert) additionally need a
  running `opencode serve` and are never exercised by the automated suite;
  only dry-run and deny previews are covered offline.
