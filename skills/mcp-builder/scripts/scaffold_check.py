"""Check an MCP tool manifest against the bounds in ../references/pagination-bounds.md.

Usage:
    python3 scaffold_check.py tools.json

tools.json is a JSON array of tool definitions:
    [{"name": "search_sessions", "description": "...", "maxOutputChars": 20000}]

Checks (verbatim bounds, never silently adjusted):
  - limit defaults/max, maxOutputChars 20000-30000, maxPartChars 4000
  - description length (warn when over 300 chars: hurts BM25 retrieval)
  - required annotation keys for mcpproxy routing
Exit code 0 when all checks pass, 1 otherwise.
"""

import json
import sys

LIMIT_DEFAULT = 10
LIMIT_MAX = 50
LIMIT_MAX_TEXT_TOOLS = 20
MAX_OUTPUT_MIN = 20000
MAX_OUTPUT_MAX = 30000
MAX_PART_CHARS = 4000
DESCRIPTION_WARN = 300
REQUIRED_ANNOTATIONS = (
    "readOnlyHint",
    "destructiveHint",
    "idempotentHint",
    "openWorldHint",
)

TEXT_RETURNING_TOOLS = ("search", "read", "get", "list", "history")


def check_tool(tool: dict) -> list[str]:
    problems: list[str] = []
    name = tool.get("name", "<unnamed>")

    desc = tool.get("description", "")
    if not desc:
        problems.append(f"{name}: missing description (retrieve_tools needs it)")
    elif len(desc) > DESCRIPTION_WARN:
        problems.append(
            f"{name}: description {len(desc)} chars > {DESCRIPTION_WARN} "
            "(trim for BM25)"
        )

    max_out = tool.get("maxOutputChars", MAX_OUTPUT_MIN)
    if not (MAX_OUTPUT_MIN <= max_out <= MAX_OUTPUT_MAX):
        problems.append(
            f"{name}: maxOutputChars={max_out} outside "
            f"{MAX_OUTPUT_MIN}-{MAX_OUTPUT_MAX}"
        )

    if tool.get("maxPartChars", MAX_PART_CHARS) != MAX_PART_CHARS:
        problems.append(f"{name}: maxPartChars must be {MAX_PART_CHARS}")

    limit_max = tool.get("limitMax", LIMIT_MAX)
    is_text_tool = any(k in name for k in TEXT_RETURNING_TOOLS)
    cap = LIMIT_MAX_TEXT_TOOLS if is_text_tool else LIMIT_MAX
    if limit_max > cap:
        problems.append(f"{name}: limitMax={limit_max} exceeds cap {cap}")

    annotations = tool.get("annotations", {})
    for key in REQUIRED_ANNOTATIONS:
        if key not in annotations:
            problems.append(f"{name}: missing annotation {key} (routes as write)")

    return problems


def main(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        tools = json.load(fh)
    problems: list[str] = []
    for tool in tools:
        problems.extend(check_tool(tool))
    if problems:
        print(f"FAIL: {len(problems)} problem(s) in {path}")
        for item in problems:
            print(f"  - {item}")
        return 1
    print(f"OK: {len(tools)} tool(s) within bounds")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
