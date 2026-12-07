# Optimization (Without Weakening Fixes)

Apply only after all Critical and High findings are fixed.

| Lever | Pattern | Target |
|---|---|---|
| FTS5 index | `part_fts` + trigram table, triggers, `json_valid` guards, watermark + rollback | 30-40 ms warm |
| Query shape | Multi-term AND at session level; parsed-row dedup; file-trace via metadata column | Fewer, better rows |
| Caching | Sidecar TTL `300` s; FastMCP `cache_ttl` (`ttlMs`, SEP-2549) | Bounded staleness |
| Batching | Independent idempotent tools; mcpproxy `code_execution` batched `call_tools` | One fan-out round-trip |
| Snippet budgets | Snippet `160-300` chars; `maxPartChars 4000`; `maxOutputChars 20000-30000`; raw cap `200` | Fewer `read_cache` pages |
| Hybrid RRF | sqlite-vec + FTS5, RRF `k=60` rank-only, opt-in BYOK flag, lexical fallback with `matched_by` | Paraphrase recall only |
| TOON | Uniform arrays, flat keys at the result boundary; schemas and call args stay JSON | ~40-59% fewer tokens |

## Rules

- Never raise a cap to "optimize": truncation in `read_cache` is cheaper
  than blowing the context window.
- Hybrid stays behind an explicit flag: it costs ~50x latency plus an
  embedding key for a small recall gain (88.9 to 91.7 in the reference ADR).
- Measure before and after with the same query set; keep the FTS5-only path
  as the fallback when the vector side is unavailable.
