# Troubleshooting

Entries describe real fixed issues. Placeholders: `<repo-root>`,
`<runtime-dir>`, `<hub-config>`, `<plugins-dir>`, `<cache-dir>`.

## Writes fail with ECONNREFUSED

**Symptom:** read tools work, but every write (fork, rename, part update,
remove) fails with `ECONNREFUSED`; the plugin appears to target the wrong port.

**Cause:** writes used `serverUrl ?? http://127.0.0.1:4096` with a raw fetch.
When the host does not expose `Server.url`, the client is an in-process
loopback (`app.fetch`) and the `serverUrl` getter falls back to 4096; the real
serve port is ephemeral. The plugin also hardcoded the port.

**Fix:** route all writes through the provided client (`input.client`) loopback:

- `fork` -> `client.session.fork`; message read -> `session.message`; todo
  preview -> `session.todo`.
- `DELETE message` and `DELETE/PATCH part` are absent from the SDK codegen but
  present on the server: use the same bound hey-api client
  (`client._client.delete/patch`), which carries the loopback base URL, fetch
  and headers.
- Remove `serverUrl`, the raw serve fetch, the global `fetch` and every `4096`
  literal from the plugin.

**Verify:** restart the host, call `opencode_session_fork` without confirm
(preview), then `opencode_session_rename` with dry-run on a scratch session.
`ECONNREFUSED` is gone, and a poisoned global `fetch` is never called.

## MCP bridge cannot reach the host serve port

**Symptom:** bridge calls fail with connection refused or 401, especially
after a host restart; the configured fixed port no longer answers.

**Cause:** the host rotates its serve port on start. A hardcoded port (4096) or
a stale `OPENCODE_SERVE_URL` points at nothing.

**Fix:** runtime discovery in `mcp/sessoria/bridge.py`:

- an explicit `OPENCODE_SERVE_URL` wins;
- otherwise scan the desktop log and loopback listeners for the live port;
- probe with a 2 s timeout; only HTTP 200 + JSON from the session endpoint counts as alive (a 401 is retried once with Basic auth for evidence-backed candidates), loopback only;
- use Basic auth from `OPENCODE_SERVER_USERNAME`/`OPENCODE_SERVER_PASSWORD`;
- cache for the process lifetime;
- fail with a clear error naming how to set the environment variable.

Keep 4096 as a fallback only. Set `OPENCODE_SERVE_URL=http://127.0.0.1:<port>`
to pin a port.

**Verify:** query a session list through the bridge (`GET /session?limit=1`)
and get HTTP 200; set a dead `OPENCODE_SERVE_URL` and confirm it falls through
to discovery.

## Write tools return "opencode serve unreachable"

**Symptom:** read tools still work, but every write tool (fork, rename, part
update, todo update, message/part remove, revert/unrevert, session remove)
fails with `opencode serve unreachable (tried ...)`; nothing listens on the
port configured in `OPENCODE_SERVE_URL`.

**Cause:** writes go through the serve bridge, which needs a reachable serve
that answers `GET /session?limit=1` with HTTP 200 and a serve JSON marker. A
dead port (for example the hub default `http://127.0.0.1:4096` with no
listener and no discoverable alternative), or an OpenCode v2 desktop serve -
rooted at `/api`, Basic auth required, answering HTML at `/session?limit=1` -
fails that probe, so writes fail closed by design.

**Fix:** find the live serve port (desktop log or `ss -ltn`) and set the
environment for the MCP server process:

- `OPENCODE_SERVE_URL=http://127.0.0.1:<port>` (loopback only);
- `OPENCODE_SERVER_USERNAME` and `OPENCODE_SERVER_PASSWORD` when the serve
  requires Basic auth (both are needed; the header is sent only when both
  are set).

**Verify:** probe the base and require HTTP 200 with a JSON content type
(add `-u <user>:<password>` when the serve requires Basic auth):

```bash
curl -s -o /dev/null -w '%{http_code} %{content_type}\n' \
  http://127.0.0.1:<port>/session?limit=1
```

Then run a write preview (for example `opencode_session_fork` without
confirm) and check that it no longer returns `opencode serve unreachable`.

**Note:** v2 serve is not a drop-in replacement. Even with the right URL and
auth, its API is rooted at `/api`, it has no per-part PATCH/DELETE, and it
exposes revert/stage, revert/commit and DELETE revert instead of the legacy
revert/unrevert endpoints, so part update/remove and revert/unrevert cannot
work against it.

## Search fails with "$ is not a function"

**Symptom:** every `opencode_session_search` mode fails with
`$ is not a function`; a query containing shell syntax is dangerous.

**Cause:** the plugin used Bun's `$` (`input.$`), which the host passes as
undefined outside Bun, and interpolated the query into a shell string.

**Fix:** use `execFile` from `node:child_process` (promisified) with an
argument array: `["python3", policy, query, "--mode", mode, "--limit", N]`,
`timeout: 20000`, `encoding: "utf8"`. A non-zero exit returns stderr text.
No shell, no `$`.

**Verify:** `bun test` and `npx --yes -p typescript@6.0.3 tsc -p plugin/.check/tsconfig.json --noEmit`; a live query returns hits; a
hostile query (`"; echo PWNED; "`) returns 0 hits and executes nothing; grep
the bundle for zero `$` template calls and zero `Bun.` references.

## Stale SESSORIA_CORE after the repository moved

**Symptom:** plugin search cannot find the Phase-1 core, or the MCP server
imports old modules, while running from the current checkout works.

**Cause:** `SESSORIA_CORE` was exported once (shell profile or host global
environment) pointing at a previous checkout location. The server trusts it
over self-location; the installed plugin bundle cannot resolve `../src`
relative to `<plugins-dir>` at all.

**Fix:** update `SESSORIA_CORE` to the current `<repo-root>` (or `<runtime-dir>`
for a deployed MCP copy) in the shell profile and the host environment. For an
in-repo MCP run, unsetting it lets `mcp/__main__.py` default to its own
repository root. If a symlink fallback is used, repoint it at the current tree.

**Verify:** `echo "$SESSORIA_CORE"` resolves to an existing directory;
`python3 <repo-root>/mcp/__main__.py --dump-tools` prints 14 tools;
`python3 <repo-root>/src/cli_search.py "<query>" --limit 5` returns hits.

## Tools re-blocked after a docstring edit (manifest pin mismatch)

**Symptom:** after updating the server, some or all tools disappear from
discovery or are marked blocked/quarantined; the parity test fails; the
sha256 no longer matches the pin.

**Cause:** tool descriptions and schemas come from the code (docstrings and
the manifest). Editing them changes the manifest hash while the hub still
holds the old approved pin. Re-approval is intentional rug-pull defense.

**Fix:** regenerate `mcp/tools.json` with
`python3 <repo-root>/mcp/__main__.py --dump-tools`, review the diff, update the
pin and `TOOL_VERSION` in `mcp/quarantine-note.md`, and re-approve the tools
manually in the hub UI. Never auto-approve.

**Verify:** `--dump-tools` output equals `mcp/tools.json`; the parity test
passes; approved tools are visible again in `retrieve_tools`.

## Stale FTS sidecar (missing recent sessions)

**Symptom:** search misses recently created or edited sessions and returns
old snippets; responses carry a stale `fresh`/TTL state.

**Cause:** the FTS5 sidecar (`<cache-dir>/search_sidecar.db`) is a derived
cache with a TTL. It is not rebuilt while considered fresh, and an old sidecar
can outlive a database change. A custom database gets its own sidecar file.

**Fix:** force a rebuild. Delete `<cache-dir>/search_sidecar.db` (or call
`fts.build(force=True)`); the next search with `ensure_sidecar` rebuilds it
from the read-only session database. Do not point a custom database at the
shared default index.

**Verify:** create or edit a session, then search for its unique text; it
appears. Check that the sidecar `meta.built_at` timestamp and document count
changed.
