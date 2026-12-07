# FTS5 Search Patterns (Ship This Now)

FTS5-only is the default: offline, zero API key, 30-40 ms warm.
Precedent: `part_fts` plus trigram cut 15.5 s to 30 ms at +12-15% disk.

## Schema

```sql
CREATE VIRTUAL TABLE part_fts USING fts5(
  session_id UNINDEXED,
  part_index UNINDEXED,
  text,
  tokenize = 'unicode61'
);

CREATE VIRTUAL TABLE part_fts_tri USING fts5(
  text,
  tokenize = 'trigram'
);

CREATE TRIGGER part_ai AFTER INSERT ON parts BEGIN
  INSERT INTO part_fts(session_id, part_index, text)
  VALUES (new.session_id, new.part_index, new.text);
  INSERT INTO part_fts_tri(text) VALUES (new.text);
END;
```

- Guard every inserted row with `json_valid(...)` checks at the boundary.
- Track a watermark row plus rollback logic so a failed rebuild never
  leaves a half-built index.
- Parsed-row dedup: index parsed `TextMessage` rows, not raw JSON blobs.

## Query modes

| Mode | Implementation | Notes |
|---|---|---|
| keyword | `part_fts MATCH '"term1" AND "term2"'` | Multi-term AND at session level |
| fuzzy | trigram table + threshold `0.4` | Typos and near-matches |
| regex | Separate opt-in path, never FTS | Cap `300` chars, reject ReDoS shapes |
| file-trace | Metadata column filter + FTS | e.g. `file_path MATCH path` then rank |
| scoped | Directory filter first, then global fallback | Project scope wins |

## Read-only sidecar for live databases

- Open the live database read-only (`mode=ro`) or copy to a sidecar file.
- Apply a 5-minute TTL on sidecar copies; never write to the live file
  (WAL hazard: a write locks or corrupts the host application).

## Hybrid (opt-in later, BYOK only)

- sqlite-vec KNN plus FTS5 BM25 merged with RRF `k=60` (rank-only fusion).
- Measured gain is small for exact recall (88.9 to 91.7 in one ADR) at ~50x
  latency plus an Ollama or OpenAI key, so keep it behind an explicit flag.
- Graceful fallback: when the vector side is unavailable, return lexical
  results with a `matched_by` field instead of failing.
