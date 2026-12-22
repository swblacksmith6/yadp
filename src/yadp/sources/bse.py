"""BSE adapter: scrip lookup and the corporate announcements feed.

Endpoints are the JSON calls bseindia.com makes from its own pages. They are
unofficial and sit behind Akamai, which blocks most cloud/datacenter IPs.
"""

from __future__ import annotations

import html
import re
from datetime import date

from ..dates import chunks, iso
from ..http import ExchangeClient
from . import Announcement, Listing

ISIN_RE = re.compile(r"\bIN[A-Z0-9]{10}\b")
_LOOKUP_ROW = re.compile(
    r"^(?P<name>.+?)\s+(?P<symbol>[A-Z0-9&.\-]+)\s+(?P<isin>IN[A-Z0-9]{10})\s+(?P<code>\d{6})\b"
)


def parse_lookup(markup: str) -> list[Listing]:
    """Parse the HTML list returned by PeerSmartSearch.

    Each <li> holds: company name, symbol, ISIN, 6-digit scrip code. The query
    match is wrapped in <strong>, which can split a word, so <strong> is removed
    without a space and every other tag becomes a space.
    """
    out: list[Listing] = []
    for item in re.split(r"(?i)<li\b[^>]*>", markup)[1:] or [markup]:
        text = re.sub(r"(?i)</?strong>", "", item)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text).replace("\xa0", " ")
        text = re.sub(r"\s+", " ", text).strip()
        m = _LOOKUP_ROW.search(text)
        if m:
            out.append(Listing(name=m["name"].strip(), isin=m["isin"], nse_symbol=None,
                               bse_code=m["code"], bse_symbol=m["symbol"]))
    return out


def attachment_urls(site: str, attachment: str) -> list[str]:
    """Candidate URLs for an announcement PDF. Recent files sit in AttachLive,
    older ones move to AttachHis."""
    base = site.rstrip("/") + "/xml-data/corpfiling"
    return [f"{base}/AttachLive/{attachment}", f"{base}/AttachHis/{attachment}"]


def to_announcement(row: dict, site: str) -> Announcement:
    attachment = (row.get("ATTACHMENTNAME") or "").strip()
    subject = (row.get("HEADLINE") or row.get("NEWSSUB") or "").strip()
    newssub = (row.get("NEWSSUB") or "").strip()
    if newssub and newssub not in subject:
        subject = f"{newssub} | {subject}" if subject else newssub
    return Announcement(
        exchange="BSE",
        source_id=str(row.get("NEWSID") or row.get("XML_NAME")),
        filed_at=iso(row.get("NEWS_DT") or row.get("DT_TM") or row.get("DissemDT")) or "",
        category=(row.get("CATEGORYNAME") or "").strip() or None,
        subcategory=(row.get("SUBCATNAME") or "").strip() or None,
        subject=subject,
        source_url=attachment_urls(site, attachment)[0] if attachment else None,
        raw=row,
    )


class BSE:
    def __init__(self, client: ExchangeClient, api: str, site: str):
        self.http = client
        self.api = api.rstrip("/")
        self.site = site.rstrip("/")

    async def lookup(self, text: str) -> list[Listing]:
        resp = await self.http.get(f"{self.api}/PeerSmartSearch/w", params={"Type": "SS", "text": text})
        return parse_lookup(resp.text)

    async def announcements(self, scrip_code: str, start: date, end: date) -> list[Announcement]:
        """All announcements for one scrip between two dates, every page."""
        rows: list[Announcement] = []
        # One-year windows keep each query's page count small.
        for lo, hi in chunks(start, end, 366):
            page, total, got = 1, None, 0
            while True:
                data = await self.http.get_json(
                    f"{self.api}/AnnSubCategoryGetData/w",
                    params={
                        "pageno": page,
                        "strCat": "-1",
                        "subcategory": "-1",
                        "strPrevDate": lo.strftime("%Y%m%d"),
                        "strToDate": hi.strftime("%Y%m%d"),
                        "strSearch": "P",
                        "strScrip": scrip_code,
                        "strType": "C",
                    },
                )
                table = data.get("Table") or []
                if total is None:
                    t1 = data.get("Table1") or [{}]
                    total = int(t1[0].get("ROWCNT") or 0)
                rows.extend(to_announcement(r, self.site) for r in table)
                got += len(table)
                if not table or got >= total or page >= 500:
                    break
                page += 1
        # A row can repeat across page boundaries when new filings land mid-scan.
        seen, unique = set(), []
        for a in rows:
            if a.source_id not in seen:
                seen.add(a.source_id)
                unique.append(a)
        return unique
