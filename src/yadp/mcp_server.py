"""MCP tools. They call the same service layer as the REST API."""

from __future__ import annotations

import asyncio
from typing import Callable

from mcp.server.mcpserver import MCPServer

from . import service
from .sync import Yadp

INSTRUCTIONS = """\
Yadp is a local repository of Indian listed companies' mandatory BSE/NSE filings.
Typical flow: resolve_company -> sync_company (first time, or to refresh) ->
get_quarterly_metrics / list_filings / get_xbrl_facts. Amounts are INR crore
unless unit="inr". Filings cover the last 3 years."""


def build_mcp(get_app: Callable[[], Yadp]) -> MCPServer:
    mcp = MCPServer("yadp", instructions=INSTRUCTIONS)

    @mcp.tool()
    async def resolve_company(query: str, refresh: bool = False) -> dict:
        """Find a company by name, NSE symbol, BSE scrip code or ISIN.

        Returns candidates with ISIN, NSE symbol and BSE code. Use the ISIN in every other tool.
        """
        app = get_app()
        res = await app.resolve(query, refresh=refresh)
        best = res.best
        return {
            "query": res.query,
            "best": best.to_dict() if best else None,
            "candidates": [c.to_dict() for c in res.candidates],
            "warnings": res.warnings,
        }

    @mcp.tool()
    async def sync_company(isin: str, years: int = 3, full: bool = False, wait_seconds: int = 120) -> dict:
        """Index the company's filings from BSE and NSE and parse its results XBRL.

        Runs incrementally after the first time (full=True re-scans the whole window).
        Waits up to wait_seconds for the job, then returns its status; poll job_status after that.
        """
        app = get_app()
        if not app.db.get_company(isin):
            return {"error": f"Unknown ISIN {isin}. Call resolve_company first."}
        job_id = app.start_sync(isin, years=years, full=full)
        deadline = asyncio.get_running_loop().time() + max(0, wait_seconds)
        while asyncio.get_running_loop().time() < deadline:
            job = app.job(job_id)
            if job and job["state"] in ("done", "failed"):
                return job
            await asyncio.sleep(1)
        return app.job(job_id) or {"id": job_id}

    @mcp.tool()
    async def job_status(job_id: str) -> dict:
        """Status and report of a sync job."""
        return get_app().job(job_id) or {"error": "no such job"}

    @mcp.tool()
    async def get_company(isin: str) -> dict:
        """Company identifiers, last sync time, and filing counts by document type."""
        return service.company(get_app().db, isin) or {"error": "unknown ISIN"}

    @mcp.tool()
    async def list_companies() -> list[dict]:
        """Every company already in the repository."""
        return service.list_companies(get_app().db)

    @mcp.tool()
    async def list_filings(isin: str, doc_type: str | None = None, date_from: str | None = None,
                           date_to: str | None = None, include_skipped: bool = False,
                           limit: int = 100) -> list[dict]:
        """Filing index, newest first. doc_type is one of results_xbrl, results, annual_report,
        concall_transcript, investor_presentation, credit_rating, board_outcome, material_event.
        Dates are YYYY-MM-DD."""
        return service.list_filings(get_app().db, isin, doc_type, date_from, date_to, include_skipped, limit)

    @mcp.tool()
    async def get_quarterly_metrics(isin: str, basis: str = "both", date_from: str | None = None,
                                    date_to: str | None = None, unit: str = "crore") -> list[dict]:
        """Quarterly P&L from XBRL: revenue, other income, expenses, EBITDA, PBT, tax, PAT, EPS.

        basis: standalone, consolidated or both. unit: crore (default) or inr."""
        return service.quarters(get_app().db, isin, date_from, date_to, basis, unit)

    @mcp.tool()
    async def get_xbrl_facts(isin: str, concept: str | None = None, period_end: str | None = None,
                             filing_id: int | None = None, limit: int = 200) -> list[dict]:
        """Raw XBRL facts (segments, ratios, anything beyond the quarterly view).

        concept accepts * as a wildcard, e.g. Segment*. Values are in INR as filed."""
        return service.facts(get_app().db, isin, concept, period_end, filing_id, limit)

    return mcp
