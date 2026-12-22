"""NSE adapter: symbol lookup, announcements and financial-results XBRL links.

NSE serves its JSON from www.nseindia.in (nseindia.com redirects there) and
expects the session cookies its home page sets, so the client warms up once and
again whenever a call is refused.
"""

from __future__ import annotations

import logging
from datetime import date

from ..dates import chunks, iso, iso_date
from ..http import BlockedError, ExchangeClient
from . import Announcement, Listing, ResultFiling

log = logging.getLogger(__name__)

NSE_DATE = "%d-%m-%Y"


def to_announcement(row: dict) -> Announcement:
    desc = (row.get("desc") or "").strip()
    text = (row.get("attchmntText") or "").strip()
    return Announcement(
        exchange="NSE",
        source_id=str(row.get("seq_id") or f"{row.get('symbol')}:{row.get('sort_date')}"),
        filed_at=iso(row.get("sort_date") or row.get("an_dt")) or "",
        category=desc or None,
        subcategory=None,
        subject=f"{desc} | {text}" if desc and text else (desc or text),
        source_url=(row.get("attchmntFile") or "").strip() or None,
        raw=row,
        isin=(row.get("sm_isin") or "").strip() or None,
    )


def _consolidated(value: str | None) -> bool | None:
    if not value:
        return None
    v = value.strip().lower()
    if v.startswith("non") or v.startswith("stand"):
        return False
    if v.startswith("cons"):
        return True
    return None


def to_result_legacy(row: dict) -> ResultFiling:
    """Row from corporates-financial-results (all years up to the integrated filing)."""
    return ResultFiling(
        exchange="NSE",
        source_id=f"res:{row.get('seqNumber')}",
        filed_at=iso(row.get("broadCastDate") or row.get("filingDate")) or "",
        period_start=iso_date(row.get("fromDate")),
        period_end=iso_date(row.get("toDate")),
        consolidated=_consolidated(row.get("consolidated")),
        audited=row.get("audited"),
        xbrl_url=_url(row.get("xbrl")),
        pdf_url=None,
        raw=row,
    )


def to_result_integrated(row: dict) -> ResultFiling:
    """Row from integrated-filing-results (SEBI Integrated Filing, 2025 onward)."""
    return ResultFiling(
        exchange="NSE",
        source_id=f"if:{row.get('seq_Id')}",
        filed_at=iso(row.get("broadcast_Date") or row.get("creation_Date")) or "",
        period_start=None,
        period_end=iso_date(row.get("qe_Date")),
        consolidated=_consolidated(row.get("consolidated")),
        audited=row.get("audited"),
        xbrl_url=_url(row.get("xbrl")),
        pdf_url=_url(row.get("pdf_attach")),
        raw=row,
    )


def _url(value) -> str | None:
    if not value or not isinstance(value, str) or value.strip() in ("-", "null"):
        return None
    v = value.strip()
    if v.startswith("/"):
        v = "https://nsearchives.nseindia.com" + v
    return v if v.startswith("http") else None


class NSE:
    def __init__(self, client: ExchangeClient, site: str):
        self.http = client
        self.site = site.rstrip("/")
        self.api = f"{self.site}/api"
        self._warm = False

    async def _warmup(self) -> None:
        # The home page sets the cookies the API checks for.
        await self.http.get(self.site + "/", headers={"Accept": "text/html,*/*"})
        self._warm = True

    async def _json(self, path: str, params: dict | None = None):
        if not self._warm:
            await self._warmup()
        try:
            return await self.http.get_json(f"{self.api}/{path}", params)
        except BlockedError:
            log.info("NSE refused %s, refreshing cookies once", path)
            self.http.client.cookies.clear()
            await self._warmup()
            return await self.http.get_json(f"{self.api}/{path}", params)

    async def search(self, query: str) -> list[dict]:
        data = await self._json("NextApi/globalSearch/equity", {"symbol": query})
        if isinstance(data, dict):
            return data.get("data") or []
        return data if isinstance(data, list) else []

    async def meta(self, symbol: str) -> dict:
        data = await self._json("NextApi/apiClient/GetQuoteApi",
                                {"functionName": "getMetaData", "symbol": symbol.upper()})
        return data if isinstance(data, dict) else {}

    async def lookup(self, query: str, limit: int = 5) -> list[Listing]:
        """Search by name or symbol, then fetch each hit's ISIN."""
        out = []
        for hit in (await self.search(query))[:limit]:
            symbol = hit.get("symbol")
            if not symbol:
                continue
            meta = await self.meta(symbol)
            out.append(Listing(name=meta.get("companyName") or hit.get("companyName") or symbol,
                               isin=meta.get("isin"), nse_symbol=symbol))
        return out

    async def announcements(self, symbol: str, start: date, end: date) -> list[Announcement]:
        rows: list[Announcement] = []
        # NSE answers large ranges slowly or truncates them; quarter-sized windows are safe.
        for lo, hi in chunks(start, end, 92):
            data = await self._json("corporate-announcements", {
                "index": "equities", "symbol": symbol.upper(),
                "from_date": lo.strftime(NSE_DATE), "to_date": hi.strftime(NSE_DATE),
            })
            items = data if isinstance(data, list) else (data.get("data") or [])
            rows.extend(to_announcement(r) for r in items)
        seen, unique = set(), []
        for a in rows:
            if a.source_id not in seen:
                seen.add(a.source_id)
                unique.append(a)
        return unique

    async def results_legacy(self, symbol: str, start: date, end: date) -> list[ResultFiling]:
        out = []
        for lo, hi in chunks(start, end, 366):
            data = await self._json("corporates-financial-results", {
                "index": "equities", "period": "Quarterly", "symbol": symbol.upper(),
                "from_date": lo.strftime(NSE_DATE), "to_date": hi.strftime(NSE_DATE),
            })
            items = data if isinstance(data, list) else (data.get("data") or [])
            out.extend(to_result_legacy(r) for r in items)
        return out

    async def results_integrated(self, symbol: str, start: date, end: date) -> list[ResultFiling]:
        out: list[ResultFiling] = []
        page = 1
        while True:
            data = await self._json("integrated-filing-results", {
                "index": "equities", "type": "Integrated Filing- Financials",
                "page": page, "size": 20, "period_ended": "all", "symbol": symbol.upper(),
                "from_date": start.strftime(NSE_DATE), "to_date": end.strftime(NSE_DATE),
            })
            items = (data.get("data") if isinstance(data, dict) else data) or []
            out.extend(to_result_integrated(r) for r in items)
            total = int(data.get("totalCount") or 0) if isinstance(data, dict) else 0
            if not items or len(out) >= total or page >= 100:
                break
            page += 1
        return out

    async def annual_reports(self, symbol: str) -> list[dict]:
        data = await self._json("annual-reports", {"index": "equities", "symbol": symbol.upper()})
        return (data.get("data") if isinstance(data, dict) else data) or []
