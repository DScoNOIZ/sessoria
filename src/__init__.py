"""Universal session search — stage 1 core (read-only, token-economic).

Read-only policy: raw SQL against opencode.db is SELECT-only (guarded in ro.py).
Writes are allowed ONLY to the FTS5 sidecar cache. Phase 2/3 will add
Service/serve write paths. Never add compaction/summary mutation here
(tripwire: compaction.ts PRUNE logic is read as reference only).
"""

from .bounds import cap_output, clamp_limit, clamp_per_session, clamp_snippet
from .redact import redact
from .ro import assert_select_only, default_db_path, open_ro
from .search import SearchHit, search, search_parts_like, search_title

__all__ = [
    "clamp_limit",
    "clamp_snippet",
    "clamp_per_session",
    "cap_output",
    "redact",
    "open_ro",
    "assert_select_only",
    "default_db_path",
    "search",
    "search_title",
    "search_parts_like",
    "SearchHit",
]
