"""Sessoria universal MCP server (Phase 3).

Stdio-first FastMCP server reusing Phase-1 core (src ro/bounds/redact/fts/search)
and Phase-2 gates (src curate). Live database access stays read-only
(immutable handle plus SELECT guard); edits flow only through the serve bridge
(dry_run preview, fork with new UUID, skip-if-unchanged update, explicit hash).
"""

TOOL_VERSION = "3.0.0"
