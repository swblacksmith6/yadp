"""Command line: run the server, the stdio MCP server, or a one-off sync."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from . import service
from .config import get_settings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="yadp", description="Local BSE/NSE filings repository")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="REST API + MCP (streamable HTTP at /mcp) on 127.0.0.1")
    sub.add_parser("mcp", help="MCP server over stdio, for Claude Code / Claude Desktop")
    r = sub.add_parser("resolve", help="Resolve a company name, symbol, BSE code or ISIN")
    r.add_argument("query")
    s = sub.add_parser("sync", help="Resolve and sync one company, then print a summary")
    s.add_argument("query")
    s.add_argument("--years", type=int, default=None)
    s.add_argument("--full", action="store_true", help="Ignore watermarks and re-scan the window")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    settings = get_settings()

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
        return 0

    if args.cmd == "mcp":
        from .mcp_server import build_mcp
        from .sync import Yadp

        app = Yadp(settings)
        build_mcp(lambda: app).run("stdio")
        return 0

    return asyncio.run(_oneoff(args, settings))


async def _oneoff(args, settings) -> int:
    from .sync import Yadp

    app = Yadp(settings)
    try:
        res = await app.resolve(args.query, refresh=args.cmd == "resolve")
        if args.cmd == "resolve":
            print(json.dumps({"best": res.best.to_dict() if res.best else None,
                              "candidates": [c.to_dict() for c in res.candidates],
                              "warnings": res.warnings}, indent=2))
            return 0 if res.candidates else 1
        best = res.best
        if not best:
            reason = ("exchanges unreachable" if not res.candidates and res.warnings
                      else "not found" if not res.candidates else "ambiguous: pick one and pass its ISIN")
            print(json.dumps({"error": reason,
                              "candidates": [c.to_dict() for c in res.candidates],
                              "warnings": res.warnings}, indent=2))
            return 1
        report = await app.sync(best.isin, years=args.years, full=args.full)
        print(json.dumps({"company": service.company(app.db, best.isin), "report": report.to_dict()},
                         indent=2, default=str))
        return 0
    finally:
        await app.aclose()


if __name__ == "__main__":
    raise SystemExit(main())
