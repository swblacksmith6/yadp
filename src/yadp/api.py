"""REST API on 127.0.0.1, with the MCP server mounted at /mcp (streamable HTTP)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query

from . import service
from .config import Settings, get_settings
from .mcp_server import build_mcp
from .sync import Yadp


def create_app(settings: Settings | None = None, yadp: Yadp | None = None) -> FastAPI:
    state: dict[str, Yadp] = {}

    def app_() -> Yadp:
        return state["yadp"]

    mcp = build_mcp(app_)
    mcp_http = mcp.streamable_http_app(streamable_http_path="/", host=(settings or get_settings()).host)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        state["yadp"] = yadp or Yadp(settings or get_settings())
        async with mcp.session_manager.run():
            yield
        await state["yadp"].aclose()

    api = FastAPI(title="Yadp", version="0.1.0", lifespan=lifespan,
                  description="Local repository of BSE/NSE mandatory filings for agents.")

    def need_company(isin: str) -> dict:
        row = service.company(app_().db, isin)
        if not row:
            raise HTTPException(404, f"Unknown ISIN {isin}; call /companies/resolve first")
        return row

    @api.get("/health")
    async def health():
        return {"ok": True}

    @api.get("/companies")
    async def companies():
        return service.list_companies(app_().db)

    @api.get("/companies/resolve")
    async def resolve(q: str = Query(..., min_length=2), refresh: bool = False):
        res = await app_().resolve(q, refresh=refresh)
        best = res.best
        return {"query": res.query, "best": best.to_dict() if best else None,
                "candidates": [c.to_dict() for c in res.candidates], "warnings": res.warnings}

    @api.get("/companies/{isin}")
    async def company(isin: str):
        return need_company(isin)

    @api.post("/companies/{isin}/sync", status_code=202)
    async def sync(isin: str, years: int = 3, full: bool = False):
        need_company(isin)
        return {"job_id": app_().start_sync(isin, years=years, full=full)}

    @api.get("/jobs/{job_id}")
    async def job(job_id: str):
        row = app_().job(job_id)
        if not row:
            raise HTTPException(404, "no such job")
        return row

    @api.get("/companies/{isin}/filings")
    async def filings(isin: str, doc_type: str | None = None, date_from: str | None = Query(None, alias="from"),
                      date_to: str | None = Query(None, alias="to"), include_skipped: bool = False,
                      limit: int = 200, offset: int = 0):
        need_company(isin)
        return service.list_filings(app_().db, isin, doc_type, date_from, date_to, include_skipped, limit, offset)

    @api.get("/filings/{filing_id}")
    async def filing(filing_id: int):
        row = service.get_filing(app_().db, filing_id)
        if not row:
            raise HTTPException(404, "no such filing")
        return row

    @api.get("/companies/{isin}/quarters")
    async def quarters(isin: str, basis: str = "both", date_from: str | None = Query(None, alias="from"),
                       date_to: str | None = Query(None, alias="to"), unit: str = "crore"):
        need_company(isin)
        return service.quarters(app_().db, isin, date_from, date_to, basis, unit)

    @api.get("/companies/{isin}/facts")
    async def facts(isin: str, concept: str | None = None, period_end: str | None = None,
                    filing_id: int | None = None, limit: int = 500):
        need_company(isin)
        return service.facts(app_().db, isin, concept, period_end, filing_id, limit)

    api.mount("/mcp", mcp_http)
    return api
