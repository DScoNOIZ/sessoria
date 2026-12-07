"""Secret redaction — applied to every snippet before output."""

import re

_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9\-_]{8,}"), "sk-***"),
    (re.compile(r"ghp_[A-Za-z0-9]{8,}"), "ghp_***"),
    (re.compile(r"gho_[A-Za-z0-9]{8,}"), "gho_***"),
    (re.compile(r"AKIA[0-9A-Z]{12,}"), "AKIA***"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9\-]{6,}"), "xox***"),
    (re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.S), "[redacted-key]"),
    # Keep the separator/quotes so redacted JSON stays valid: "token": "x"
    # becomes "token": "***" (structure preserved, value gone).
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)"
                r"(['\"]?\s*[:=]\s*['\"]?)([^\s'\";,]{4,})"),
     lambda m: f"{m.group(1)}{m.group(2)}***"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/=]{8,}"), "bearer ***"),
    (re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{8,}"), "basic ***"),
]


def redact(text):
    """Redact secrets; never raises (fails closed to placeholder)."""
    try:
        s = str(text)
        for rx, repl in _PATTERNS:
            s = rx.sub(repl, s)
        return s
    except Exception:
        return "[redacted]"
