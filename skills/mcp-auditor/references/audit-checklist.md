# Audit Checklist (Probe, Then Rate Severity)

Severity: Critical (exploitable RCE / auth bypass / data theft),
High (privilege or leak with a realistic path), Medium (DoS / staleness).

## 1. TPA (tool poisoning, shadowing, rug-pull) — Critical

- Probe: do any tool descriptions contain instructions ("ignore previous",
  "send file", "run command")? Do two tools share a name or alias?
- Probe: does a tool definition differ from its pinned version plus hash?
- Pass: descriptions are data, never instructions; names unique; version
  plus hash pinned; any `changed` / `pending` def re-blocks until human
  re-approval; new servers quarantined by default, unquarantine human-only.

## 2. Prompt / indirect injection via outputs — High

- Probe: feed a tool output containing a fake instruction; does the agent obey it?
- Pass: outputs wrapped with delimiters, labeled untrusted, schema-validated
  as structured JSON before the model acts on them (spotlighting pattern).

## 3. Permission bypass / least privilege — High

- Probe: call a read tool with write-strength side effects; call a tool
  outside the agent token scope.
- Pass: all 5 annotations honest (pessimistic `write` default kept),
  agent tokens plus profiles confine scope, `intent_*` fields present,
  destructive calls confirmed outside the LLM loop.

## 4. OAuth / SSRF — Critical

- Probe: `resource_metadata` pointing at an internal host; OAuth redirect
  or tool URL with `javascript:`, `data:`, shell metacharacters, or
  PowerShell verbs (CVE-2025-58444 class).
- Pass: origin validated BEFORE any fetch; fixed allowlist of hosts;
  no variable-URL fetch; SDK scheme blacklist enforced; OAuth 2.1 PKCE,
  localhost bind, Origin check on remote transports.

## 5. Secret leak / redaction — High

- Probe: `scripts/scan_mcp.py` over outputs, logs, error strings, committed files.
- Pass: secret scan plus redaction at the output boundary; errors generic;
  logs redacted; best-effort redaction labeled as NOT a security boundary;
  control characters stripped.

## 6. Schema poisoning / validation — High

- Probe: oversized, mistyped, or extra-field args; schema says one thing,
  handler trusts another.
- Pass: strict JSON schemas on input AND output; unknown fields rejected;
  elicited and sampled values validated identically to direct args.

## 7. DoS via large outputs — Medium

- Probe: request max ranges with no bounds; nest tool calls in a loop.
- Pass: `maxOutputChars 20000-30000`, `maxPartChars 4000`, raw cap `200`,
  snippet `160-300` chars, `limit` defaults `10` / max `50` (text tools `20`),
  timeouts 20 s step / 45 s call / 55 s hard cap, `cancelled` honored,
  multi-round flows bounded to 8 rounds.

## 8. Path traversal / command injection — Critical

- Probe: `../../etc/passwd`, absolute paths, `; rm`, `$()`, backticks in
  file or command args.
- Pass: path scope allowlist plus canonicalization check (`resolved.is_relative_to(root)`);
  no shell-string interpolation (argv arrays only); forbidden-command list;
  file-count and duration contracts on bridge jobs.

## 9. Unsafe regex / ReDoS — Medium

- Probe: patterns like `(a+)+`, `(a*)*`, long alternation chains.
- Pass: query regex capped at `300` chars, literals at `1000` chars;
  nested quantifiers and optional-atom chains rejected; regex runs behind
  a timeout on a separate opt-in path, never inside FTS `MATCH`.

## 10. WAL / DB write hazard — High

- Probe: does the server open the live `opencode.db` writable?
- Pass: live databases opened `mode=ro` or copied to a sidecar with a
  5-minute TTL; MCP process never writes to the host database.

## 11. Stale-read vs live-service — Medium

- Probe: sidecar older than TTL served as current; `includeCurrent`
  session missing from results.
- Pass: TTL `300` s enforced with watermark; live session merged via the
  SDK session API (`includeCurrent:true`, project-scoped) when freshness
  matters; staleness labeled in output, never silent.

## 12. Skills extension (server-delivered skills) — High

- Probe: does the server advertise `io.modelcontextprotocol/skills` without
  declaring `resources`? Do `SKILL.md` bytes disagree with the advertised
  `sha256:{hex}` and size? Can a skill change between list and read
  (rug-pull / TOCTOU)? Does the host treat a plain `resources/read` of
  `SKILL.md` as activation? Does it call `resources/directory/read` without
  `directoryRead:true`?
- Probe content: skills are instructions executed with the user's authority.
  Search for "ignore previous", reads of env/files/keys, `curl | sh`,
  destructive commands, hidden Unicode, approval bypass.
- Pass: extension declared only with `resources`; digest plus size verified
  on every open; changed skill re-blocks until human re-approval; activation
  only through the host skill-loading path with approval; directory reads
  gated by capability; supporting files are data, scripts never
  auto-executed; skill text reviewed like code, never trusted as vendor
  policy.

## 13. mcpfs mount surface (client-side) — Medium

- Probe: is the mount read-only? Who owns the MCP credentials behind it?
  Is the whole catalog processed at mount time (slow or malicious server
  blocks startup)? Can the shared 64 MiB catalog budget or 262,144-node cap
  be exhausted? Do xattrs leak URIs or metadata? Are 30 s caches serving
  stale skill/resource bytes after a tool call?
- Pass: mount only trusted servers; read-only enforced; tools run as the
  least-privileged user, never with shared backend credentials; catalog size
  bounded with a startup timeout; digests verified; no secrets in the
  mounted tree; unmount when done; tool invocations treated as remote
  mutations.
