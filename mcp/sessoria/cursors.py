"""Opaque cursor paging (spec 2025-11-25 utilities/pagination).

Cursors are opaque base64url blobs carrying an integer offset. Callers pass
them back verbatim; the server never persists them. A missing cursor means the
first page; an absent nextCursor means end of results. A malformed cursor is
reported as JSON-RPC invalid-params (-32602).
"""

import base64
import json

PAGE_SIZE = 20


def encode_cursor(offset):
    """Build an opaque cursor for a non-negative integer offset."""
    raw = json.dumps({"v": 1, "o": int(offset)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor):
    """Return the offset carried by cursor, or 0 for None/empty."""
    if cursor in (None, ""):
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        body = json.loads(raw)
        offset = int(body.get("o", 0))
    except Exception:
        raise ValueError("invalid cursor (-32602)") from None
    if offset < 0 or offset > 1000000:
        raise ValueError("invalid cursor (-32602)")
    return offset


def page_slice(rows, cursor, page_size=PAGE_SIZE):
    """Slice rows at the cursor offset; return (page, next_cursor_or_None)."""
    offset = decode_cursor(cursor)
    page = rows[offset:offset + page_size]
    end = offset + len(page)
    more = end < len(rows)
    return page, (encode_cursor(end) if more else None)
