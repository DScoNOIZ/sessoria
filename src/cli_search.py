"""CLI: python3 -m src.cli_search "query" [--mode auto|fts|like|title] ..."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.search import search, to_json


def main(argv=None):
    ap = argparse.ArgumentParser(description="universal session search (stage1 RO)")
    ap.add_argument(
        "query",
        help="query, optional scope prefix user:/assistant:/thought:/patch:/tool:")
    ap.add_argument("--mode", default="auto", choices=["auto", "fts", "like", "title"])
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--per-session", type=int, default=3)
    ap.add_argument("--snip", type=int, default=160)
    ap.add_argument("--scope", default=None)
    ap.add_argument("--no-sidecar", action="store_true")
    args = ap.parse_args(argv)
    res = search(args.query, limit=args.limit, mode=args.mode, scope=args.scope,
                 snip_len=args.snip, per_session=args.per_session,
                 ensure_sidecar=not args.no_sidecar)
    print(to_json(res))


if __name__ == "__main__":
    main()
