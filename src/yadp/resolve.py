"""Resolve a company name, symbol, BSE code or ISIN to one ISIN with both exchange ids."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import asdict, dataclass, field

from .sources import Listing
from .sources.bse import BSE
from .sources.nse import NSE

log = logging.getLogger(__name__)

ISIN_RE = re.compile(r"^IN[A-Z0-9]{10}$")


@dataclass
class Candidate:
    isin: str
    name: str
    nse_symbol: str | None = None
    bse_code: str | None = None
    exact: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Resolution:
    query: str
    candidates: list[Candidate]
    warnings: list[str] = field(default_factory=list)

    @property
    def best(self) -> Candidate | None:
        """The unambiguous match, if there is one."""
        exact = [c for c in self.candidates if c.exact]
        if len(exact) == 1:
            return exact[0]
        return self.candidates[0] if len(self.candidates) == 1 else None


def _norm(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"\b(limited|ltd|the|inc|corporation|corp|co)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def merge(query: str, bse: list[Listing], nse: list[Listing]) -> list[Candidate]:
    by_isin: dict[str, Candidate] = {}
    for l in bse + nse:
        if not l.isin:
            continue
        c = by_isin.setdefault(l.isin, Candidate(isin=l.isin, name=l.name))
        c.bse_code = c.bse_code or l.bse_code
        c.nse_symbol = c.nse_symbol or l.nse_symbol
        if l.nse_symbol and len(l.name) > len(c.name):
            c.name = l.name  # NSE gives the full legal name
    q = query.strip()
    qn = _norm(q)
    for c in by_isin.values():
        c.exact = (
            q.upper() in (c.isin, (c.nse_symbol or "").upper())
            or q == c.bse_code
            or (qn and qn == _norm(c.name))
        )
    # Exact first, then listed on both exchanges, then by name.
    return sorted(by_isin.values(), key=lambda c: (not c.exact, not (c.bse_code and c.nse_symbol), c.name))


async def _safe(coro, label: str, warnings: list[str]):
    try:
        return await coro
    except Exception as exc:  # one exchange failing must not sink the other
        log.warning("%s failed: %s", label, exc)
        warnings.append(f"{label}: {exc}")
        return []


async def resolve(query: str, bse: BSE, nse: NSE) -> Resolution:
    q = query.strip()
    warnings: list[str] = []
    if ISIN_RE.match(q.upper()):
        q = q.upper()
        bse_hits = [l for l in await _safe(bse.lookup(q), "BSE lookup", warnings) if l.isin == q]
        nse_hits = await _nse_by_isin(q, bse_hits, nse, warnings)
        return Resolution(q, merge(q, bse_hits, nse_hits), warnings)

    bse_hits, nse_hits = await asyncio.gather(
        _safe(bse.lookup(q), "BSE lookup", warnings),
        _safe(nse.lookup(q), "NSE lookup", warnings),
    )
    # NSE search can miss a company BSE found; try BSE's symbol on NSE for the top few.
    nse_isins = {l.isin for l in nse_hits}
    for b in [b for b in bse_hits if b.isin not in nse_isins][:3]:
        nse_hits += await _nse_by_isin(b.isin, [b], nse, warnings, search=False)
    return Resolution(q, merge(q, bse_hits, nse_hits), warnings)


async def _nse_meta(symbol: str, nse: NSE, warnings: list[str]) -> Listing | None:
    try:
        meta = await nse.meta(symbol)
    except Exception as exc:
        warnings.append(f"NSE meta {symbol}: {exc}")
        return None
    if meta.get("isin"):
        return Listing(name=meta.get("companyName") or symbol, isin=meta["isin"], nse_symbol=symbol)
    return None


async def _nse_by_isin(isin: str, bse_hits: list[Listing], nse: NSE, warnings: list[str],
                       search: bool = True) -> list[Listing]:
    """Find the NSE listing for an ISIN: BSE's symbol first (one call), then a name search."""
    for b in bse_hits:
        if b.bse_symbol:
            hit = await _nse_meta(b.bse_symbol, nse, warnings)
            if hit and hit.isin == isin:
                return [hit]
    if not search:
        return []
    for term in [b.name for b in bse_hits] or [isin]:
        for l in await _safe(nse.lookup(term), "NSE lookup", warnings):
            if l.isin == isin:
                return [l]
    return []
