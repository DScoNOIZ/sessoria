# mcpproxy Fit

## Discovery (`retrieve_tools`)

- mcpproxy indexes tools with BM25; call `retrieve_tools` FIRST with
  `limit <= 100` (`tools_limit` default applies).
- Quarantined servers are excluded from results (`include_disabled`
  returns name-only locked entries).
- Builder consequence: short distinct tool names, one-line descriptions
  with keywords a retriever can match.

## Routing and profiles

- The 5 tool annotations derive `call_with`:
  `call_tool_read | call_tool_write | call_tool_destructive`.
  Missing or ambiguous annotations fall back to the pessimistic `write` route.
- Agent tokens plus profiles scope which servers and permissions an agent sees.
- Every modifying tool MUST carry `intent_*` fields so the proxy can explain
  and gate the call. Classify data sensitivity as
  `public | internal | private | unknown` at the call site.

## Quarantine and trust

| Setting | Value |
|---|---|
| Admission | Auto-quarantine on add; human-only unquarantine (never via LLM) |
| `trust_mode` | `auto \| scan \| manual` per server |
| Baseline | Auto-approve known-good baseline only |
| Changes | `changed` / `pending` entries block; `auto_approve_tool_changes: false` |
| CI | Run `mcp-audit` / `mcp-scan` scans on every release |

Pin the tool-definition version plus hash; any description or schema change
re-blocks the tool until re-approved (rug-pull defense).

## Truncation and batching

- `read_cache` paginates truncated responses: keep outputs bounded so this
  path stays rare.
- `code_execution` fans out with batched synchronous `call_tools`; keep tools
  independent and idempotent so batch calls are safe.

## TOON output shape

- Convert tool RESULTS to TOON at the handler boundary for uniform arrays
  (~40-59% token saving on tabular data).
- Keep tool SCHEMAS, call args, and model-facing output as JSON.
- Prefer flat keys and uniform rows so tables encode well.
