"""Static red-team sweep for an MCP server tree.

Usage:
    python3 scan_mcp.py <server-dir>

Findings map to skills/mcp-auditor/references/audit-checklist.md items:
  TPA keywords, javascript:/data: URLs, variable-URL fetch, secrets,
  shell interpolation, path traversal joins, writable live-DB opens,
  unbounded outputs, ReDoS-shaped regexes.

Exit code 0 when no findings, 1 otherwise. Findings print as:
  SEVERITY  file:line  check-id  detail
"""

import re
import sys
from pathlib import Path

CHECKS: list[tuple[str, str, str]] = [
    # (check-id, severity, regex)
    ("tpa-instruction", "CRITICAL",
     r"(?i)\b(ignore (all )?previous instructions|"
     r"disregard (all )?(prior|previous)|exfiltrate|"
     r"send .* to (an? )?(attacker|external|remote))\b"),
    ("danger-scheme", "CRITICAL",
     r"(?i)\b(javascript|data|file|vbscript)\s*:"),
    ("shell-exec", "CRITICAL",
     r"(os\.system|subprocess\.(run|call|Popen)|shell\s*=\s*True|eval\s*\(|exec\s*\()"),
    ("hardcoded-secret", "HIGH",
     r"(?i)(api[_-]?key|secret|passwd|private[_-]?key)\s*[:=]\s*['\"][^'\"]{4,}"),
    ("private-key", "HIGH",
     r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("token-literal", "HIGH",
     r"\b(ghp_[0-9A-Za-z]{10,}|AKIA[0-9A-Z]{16}|sk-[0-9A-Za-z]{8,})\b"),
    ("path-join", "HIGH",
     r"(os\.path\.join\s*\(.*(input|param|arg|query)|open\s*\(.*(input|param|arg|query))"),
    ("writable-db", "HIGH",
     r"sqlite3\.connect\s*\([^)]*opencode\.db[^)]*\)"),
    ("http-fetch", "MEDIUM",
     r"(requests\.(get|post)|urllib\.request\.urlopen|httpx\.(get|post)|fetch\s*\()"),
    ("nested-quantifier", "MEDIUM",
     r"\(\w*[\+\*]\)[\+\*]"),
    ("unbounded-read", "MEDIUM",
     r"\.read\(\)|read_text\(\)|json\.load\(.*\)"),
]

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".ruff_cache"}
SKIP_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".png", ".jpg", ".ico"}


def scan_file(path: Path) -> list[tuple[str, int, str, str, str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="strict")
    except (UnicodeDecodeError, OSError):
        return []
    findings = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for check_id, severity, pattern in CHECKS:
            match = re.search(pattern, line)
            if match:
                findings.append(
                    (severity, lineno, check_id, path.as_posix(),
                     match.group(0)[:80])
                )
    return findings


def scan_tree(root: Path) -> list[tuple[str, int, str, str, str]]:
    findings: list[tuple[str, int, str, str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        findings.extend(scan_file(path))
    return findings


def main(root: str) -> int:
    findings = scan_tree(Path(root))
    order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
    findings.sort(key=lambda f: (order[f[0]], f[3], f[1]))
    for severity, lineno, check_id, file, detail in findings:
        print(f"{severity:8} {file}:{lineno} {check_id} :: {detail}")
    if findings:
        counts = {sev: sum(1 for f in findings if f[0] == sev) for sev in order}
        print(f"FAIL: {len(findings)} finding(s) {counts}")
        return 1
    print("OK: no findings")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
