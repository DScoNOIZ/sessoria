"""Stdio entrypoint for the Sessoria MCP server.

Run: python3 /abs/path/mcp/__main__.py [--dump-tools]
Cwd-independent: the script locates its own directory, puts it on sys.path
(so the sessoria package resolves), and defaults SESSORIA_CORE to the repo
root (CHATOP_CORE stays a deprecated fallback).
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
os.environ.setdefault("SESSORIA_CORE",
                     os.environ.get("CHATOP_CORE") or os.path.dirname(_HERE))

from sessoria.server import manifest, mcp


def main(argv):
    if len(argv) > 1 and argv[1] == "--dump-tools":
        import json

        print(json.dumps(manifest(), ensure_ascii=False, indent=1))
    else:
        mcp.run()


if __name__ == "__main__":
    main(sys.argv)
