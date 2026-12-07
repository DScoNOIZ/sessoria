# Fix Patterns (Copy-Paste Mitigations)

## TPA / rug-pull: pin and re-approve

```python
import hashlib, json

def tool_hash(defn: dict) -> str:
    canonical = json.dumps(defn, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()

PINNED = {"search_sessions": "b3c9…"}  # version + hash from last human review

def gate_tool(name: str, defn: dict) -> None:
    if tool_hash(defn) != PINNED[name]:
        raise PermissionError(f"tool {name} changed: human re-approval required")
```

## Injection: delimit and validate outputs

```python
def wrap_output(payload: dict) -> str:
    validated = OutputSchema.model_validate(payload)  # strict schema first
    return f"<tool-output source=\"untrusted\">\n{validated.model_dump_json()}\n</tool-output>"
```

## OAuth / SSRF: check origin before fetch

```python
from urllib.parse import urlparse

ALLOWLIST = {"modelcontextprotocol.io", "registry.example.com"}

def fetch_resource(url: str) -> bytes:
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme not in ("https",):
        raise ValueError("https only")
    if host not in ALLOWLIST:
        raise PermissionError(f"host not allowlisted: {host}")
    ...  # fetch only after both checks
```

Reject `javascript:`, `data:`, `file:` schemes and any URL containing
shell metacharacters before this function is reached.

## Secrets: redact at the boundary

```python
import re

SECRET_PATTERNS = [
    r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*\S+",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bghp_[0-9A-Za-z]{36,}\b",
]

def redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = re.sub(pattern, "[REDACTED]", text)
    return text
```

Errors returned to the model MUST pass through `redact()`; log the same.

## Traversal: canonicalize and confine

```python
from pathlib import Path

ROOT = Path("/data/sessions").resolve()

def safe_path(user_input: str) -> Path:
    resolved = (ROOT / user_input).resolve()
    if not resolved.is_relative_to(ROOT):
        raise PermissionError("path escapes project scope")
    return resolved
```

Commands: argv arrays only, plus a forbidden-command set
(`rm`, `curl`, `wget`, `powershell`, `cmd`, `sh`, ...).

## ReDoS: reject dangerous shapes

```python
import re

REDOS_SHAPES = [
    r"\(\w*[\+\*]\)[\+\*]",      # nested quantifier, e.g. (a+)+
    r"\(\w*\*\)\*",              # optional-atom chain, e.g. (a*)*
    r"(\(\w+\|){4,}",            # long alternation chain
]

def check_regex(pattern: str) -> None:
    if len(pattern) > 300:
        raise ValueError("regex over 300 chars")
    for shape in REDOS_SHAPES:
        if re.search(shape, pattern):
            raise ValueError(f"ReDoS shape rejected: {shape}")
```

## DoS: bound every output

```python
MAX_OUTPUT_CHARS = 20000
MAX_PART_CHARS = 4000
RAW_CAP = 200

def bound(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "…[truncated]"
```

Pair with timeouts (20 s step, 45 s call, 55 s hard cap) and honor
`cancelled` notifications in every long handler.

## Live DB: read-only sidecar

```python
import sqlite3

con = sqlite3.connect("file:opencode.db?mode=ro", uri=True)  # never writable
```

Sidecar copies expire after 300 s; rebuilds track a watermark with rollback.
