"""Bounded outputs — every knob has a cap (TOON-friendly, short keys)."""

import json
import os


def _env_int(name, default):
    """Non-negative int from env, else default (missing/invalid/negative)."""
    try:
        v = int(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default
    return v if v >= 0 else default


LIMIT_MIN, LIMIT_DEF, LIMIT_MAX = 1, 10, 50
SNIPPET_LEN = 160
PER_SESSION_MIN, PER_SESSION_DEF, PER_SESSION_MAX = 1, 3, 5
MAX_OUTPUT_CHARS = 20000  # maxOutput cap for a whole result payload
MAX_QUERY_CHARS = 200
SIDECAR_TTL_SEC = _env_int("SESSORIA_SIDECAR_TTL", 300)  # 5 min, crottolo pattern
SIDECAR_MAX_AGE_SEC = _env_int("SESSORIA_SIDECAR_MAX_AGE", 86400)  # prune age

# telescope-style scopes: prefix -> (part.type set, message.role filter)
# role None = any role
SCOPES = {
    "user": ({"text"}, "user"),
    "assistant": ({"text"}, "assistant"),
    "thought": ({"reasoning"}, None),
    "patch": ({"patch"}, None),
    "tool": ({"tool"}, None),
}


def clamp_limit(v, default=LIMIT_DEF):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(LIMIT_MIN, min(LIMIT_MAX, v))


def clamp_snippet(v, default=SNIPPET_LEN):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(20, min(500, v))


def clamp_per_session(v, default=PER_SESSION_DEF):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(PER_SESSION_MIN, min(PER_SESSION_MAX, v))


def cap_output(text):
    """Hard-cap a serialized payload to MAX_OUTPUT_CHARS (suffix included)."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    suffix = "\n[truncated:output-cap]"
    return text[:MAX_OUTPUT_CHARS - len(suffix)] + suffix


def cap_json_output(text):
    """Hard-cap serialized JSON while keeping every result parseable.

    An over-long payload becomes a valid JSON envelope
    {"truncated": true, "text": "<prefix>"} so json.loads() always succeeds.
    The envelope never exceeds MAX_OUTPUT_CHARS.
    """
    text = str(text)
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    marker = "\n[truncated:output-cap]"
    lo, hi, best = 0, len(text), None
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = json.dumps({"truncated": True,
                                "text": text[:mid] + marker},
                               ensure_ascii=False)
        if len(candidate) <= MAX_OUTPUT_CHARS:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best if best is not None else json.dumps({"truncated": True, "text": ""})


def parse_scope(query):
    """Split 'scope:rest' prefix. Returns (scope|None, rest)."""
    if ":" in query:
        head, rest = query.split(":", 1)
        head = head.strip().lower()
        if head in SCOPES and rest.strip():
            return head, rest.strip()
    return None, query.strip()


def snippet(text, length=SNIPPET_LEN):
    t = " ".join(str(text).split())
    if len(t) <= length:
        return t
    return t[:length] + "…"
