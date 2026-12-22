"""Sync one company: index 3 years of filings from both exchanges, then pull and parse XBRL.

Only metadata is fetched for announcements in Phase 1. The only files downloaded
are the results XBRL instances, which are small (tens of KB) and replace the
results PDFs entirely.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import xbrl
from .classify import RESULTS_XBRL, classify
from .config import Settings
from .db import Database
from .dates import iso, years_ago
from .http import ExchangeClient
from .resolve import Resolution, resolve
from .sources import Announcement, ResultFiling
from .sources.bse import BSE
from .sources.nse import NSE

log = logging.getLogger(__name__)

# Re-scan a few days before the watermark: exchanges sometimes publish late.
OVERLAP_DAYS = 7


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class SyncReport:
    isin: str
    window: tuple[str, str]
    announcements: dict[str, int] = field(default_factory=dict)
    kept_by_type: dict[str, int] = field(default_factory=dict)
    skipped: int = 0
    results_filings: int = 0
    xbrl_parsed: int = 0
    xbrl_failed: int = 0
    quarters: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


class Yadp:
    """Holds the database and exchange clients; everything else calls into this."""

    def __init__(self, settings: Settings, db: Database | None = None,
                 transport=None):
        self.settings = settings
        settings.ensure_dirs()
        self.db = db or Database(settings.db_path)
        mk = lambda ref: ExchangeClient(referer=ref, rate_per_sec=settings.rate_per_sec,
                                        timeout=settings.timeout, transport=transport)
        self._bse_http = mk(settings.bse_site)
        self._nse_http = mk(settings.nse_site)
        self._archive_http = mk(settings.nse_site)
        self.bse = BSE(self._bse_http, settings.bse_api, settings.bse_site)
        self.nse = NSE(self._nse_http, settings.nse_site)
        self._tasks: dict[str, asyncio.Task] = {}

    async def aclose(self) -> None:
        for c in (self._bse_http, self._nse_http, self._archive_http):
            await c.aclose()

    # --- resolve ------------------------------------------------------------

    async def resolve(self, query: str, refresh: bool = False) -> Resolution:
        from .resolve import Candidate

        if not refresh:
            row = self.db.find_company_local(query)
            if row:
                return Resolution(query, [Candidate(row["isin"], row["name"], row["nse_symbol"],
                                                    row["bse_code"], exact=True)])
        res = await resolve(query, self.bse, self.nse)
        for c in res.candidates:
            self.db.upsert_company(c.isin, c.name, c.nse_symbol, c.bse_code,
                                   alias=query if c is res.best else None)
        return res

    # --- jobs ---------------------------------------------------------------

    def start_sync(self, isin: str, years: int | None = None, full: bool = False) -> str:
        job_id = uuid.uuid4().hex[:12]
        now = _now()
        self.db.execute("INSERT INTO job (id, isin, state, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?)",
                        (job_id, isin, now, now))
        self._tasks[job_id] = asyncio.create_task(self._run_job(job_id, isin, years, full))
        return job_id

    async def _run_job(self, job_id: str, isin: str, years: int | None, full: bool) -> None:
        self._job(job_id, "running")
        try:
            report = await self.sync(isin, years=years, full=full,
                                     progress=lambda p: self._job(job_id, "running", p))
            self._job(job_id, "done", report.to_dict())
        except Exception as exc:
            log.exception("sync %s failed", isin)
            self._job(job_id, "failed", error=str(exc))

    def _job(self, job_id: str, state: str, progress: dict | None = None, error: str | None = None) -> None:
        sets, params = ["state = ?", "updated_at = ?"], [state, _now()]
        if progress is not None:
            sets.append("progress = ?")
            params.append(json.dumps(progress))
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        self.db.execute(f"UPDATE job SET {', '.join(sets)} WHERE id = ?", (*params, job_id))

    def job(self, job_id: str) -> dict | None:
        row = self.db.one("SELECT * FROM job WHERE id = ?", (job_id,))
        if row:
            row["progress"] = json.loads(row["progress"] or "{}")
        return row

    # --- sync ---------------------------------------------------------------

    async def sync(self, isin: str, years: int | None = None, full: bool = False,
                   progress=None, today: date | None = None) -> SyncReport:
        company = self.db.get_company(isin)
        if not company:
            raise ValueError(f"unknown ISIN {isin}; resolve the company first")
        today = today or date.today()
        floor = years_ago(years or self.settings.years, today)
        report = SyncReport(isin, (floor.isoformat(), today.isoformat()))
        step = progress or (lambda p: None)

        def start_for(source: str) -> date:
            mark = None if full else self.db.get_watermark(isin, source)
            if mark:
                return max(floor, date.fromisoformat(mark[:10]) - timedelta(days=OVERLAP_DAYS))
            return floor

        async def guarded(label, coro):
            try:
                return await coro
            except Exception as exc:
                log.warning("%s failed for %s: %s", label, isin, exc)
                report.warnings.append(f"{label}: {exc}")
                return None

        # 1. Announcement index, both exchanges in parallel (each has its own rate limit).
        jobs = []
        if company["bse_code"]:
            jobs.append(("BSE announcements", "bse_ann",
                         self.bse.announcements(company["bse_code"], start_for("bse_ann"), today)))
        if company["nse_symbol"]:
            sym = company["nse_symbol"]
            jobs.append(("NSE announcements", "nse_ann",
                         self.nse.announcements(sym, start_for("nse_ann"), today)))
        step({"stage": "indexing", "sources": [j[0] for j in jobs]})
        results = await asyncio.gather(*(guarded(label, coro) for label, _, coro in jobs))
        for (label, source, _), anns in zip(jobs, results):
            if anns is None:
                continue
            report.announcements[label.split()[0]] = len(anns)
            self._store_announcements(isin, anns, report)
            self.db.set_watermark(isin, source, today.isoformat())

        # 2. Annual reports list (NSE gives a clean per-year list).
        if company["nse_symbol"]:
            ars = await guarded("NSE annual reports", self.nse.annual_reports(company["nse_symbol"]))
            if ars:
                self._store_annual_reports(isin, ars, floor, report)

        # 3. Results filings with XBRL links: the pre-2025 feed and the Integrated Filing feed.
        if company["nse_symbol"]:
            sym = company["nse_symbol"]
            lo = start_for("nse_results")
            step({"stage": "results", "announcements": report.announcements})
            legacy = await guarded("NSE results", self.nse.results_legacy(sym, lo, today)) or []
            integrated = await guarded("NSE integrated filings", self.nse.results_integrated(sym, lo, today)) or []
            filings = [r for r in legacy + integrated if r.period_end and r.period_end >= floor.isoformat()]
            report.results_filings = len(filings)
            self._store_results(isin, filings)
            if legacy or integrated:
                self.db.set_watermark(isin, "nse_results", today.isoformat())
        else:
            report.warnings.append("No NSE listing: results XBRL for BSE-only companies is not wired yet")

        # 4. Download and parse XBRL that is not parsed yet.
        step({"stage": "xbrl", "results_filings": report.results_filings})
        await self._parse_pending_xbrl(isin, report, step)

        report.quarters = self.db.one("SELECT count(*) AS n FROM quarter_metric WHERE isin = ?", (isin,))["n"]
        self.db.execute("UPDATE company SET last_synced_at = ? WHERE isin = ?", (_now(), isin))
        return report

    # --- storage helpers ------------------------------------------------------

    def _store_announcements(self, isin: str, anns: list[Announcement], report: SyncReport) -> None:
        rows = []
        for a in anns:
            c = classify(a.category, a.subcategory, a.subject)
            if c.keep:
                report.kept_by_type[c.doc_type] = report.kept_by_type.get(c.doc_type, 0) + 1
            else:
                report.skipped += 1
            rows.append((isin, a.exchange, a.source_id, a.filed_at, a.category, a.subcategory, a.subject,
                         c.doc_type, int(c.keep), a.source_url, "indexed" if c.keep else "skipped",
                         json.dumps(a.raw, default=str)))
        self.db.executemany(
            """INSERT INTO filing (isin, exchange, source_id, filed_at, category, subcategory, subject,
                                   doc_type, keep, source_url, status, raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(exchange, source_id) DO NOTHING""",
            rows,
        )

    def _store_annual_reports(self, isin: str, items: list[dict], floor: date, report: SyncReport) -> None:
        rows = []
        for it in items:
            url = it.get("fileName")
            to_year = str(it.get("toYr") or "")
            if not url or (to_year.isdigit() and int(to_year) < floor.year):
                continue
            filed = iso(it.get("broadcast_dttm") or it.get("disseminationDateTime")) or f"{to_year}-01-01T00:00:00"
            subject = f"Annual Report {it.get('fromYr')}-{to_year}"
            rows.append((isin, "NSE", f"ar:{url.rsplit('/', 1)[-1]}", filed, "Annual Report", None, subject,
                         "annual_report", 1, url, "indexed", json.dumps(it)))
        report.kept_by_type["annual_report"] = report.kept_by_type.get("annual_report", 0) + len(rows)
        self.db.executemany(
            """INSERT INTO filing (isin, exchange, source_id, filed_at, category, subcategory, subject,
                                   doc_type, keep, source_url, status, raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(exchange, source_id) DO NOTHING""",
            rows,
        )

    def _store_results(self, isin: str, filings: list[ResultFiling]) -> None:
        rows = []
        for r in filings:
            if not r.xbrl_url:
                continue
            kind = "Consolidated" if r.consolidated else "Standalone" if r.consolidated is False else ""
            subject = f"Financial results {kind} for period ended {r.period_end}".replace("  ", " ")
            rows.append((isin, r.exchange, r.source_id, r.filed_at, "Financial Results", None, subject,
                         RESULTS_XBRL, 1, r.pdf_url, r.xbrl_url, r.period_end,
                         None if r.consolidated is None else int(r.consolidated), "indexed",
                         json.dumps(r.raw, default=str)))
        self.db.executemany(
            """INSERT INTO filing (isin, exchange, source_id, filed_at, category, subcategory, subject,
                                   doc_type, keep, source_url, xbrl_url, period_end, consolidated, status, raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(exchange, source_id) DO NOTHING""",
            rows,
        )

    async def _parse_pending_xbrl(self, isin: str, report: SyncReport, step) -> None:
        pending = self.db.query(
            "SELECT * FROM filing WHERE isin = ? AND doc_type = ? AND xbrl_url IS NOT NULL "
            "AND status IN ('indexed', 'failed') ORDER BY filed_at",
            (isin, RESULTS_XBRL),
        )
        for i, f in enumerate(pending, 1):
            step({"stage": "xbrl", "done": i - 1, "total": len(pending)})
            try:
                resp = await self._archive_http.get(f["xbrl_url"])
                content = resp.content
                sha = self._store_blob(content, "application/xml", "xml")
                facts = xbrl.parse(content)
                self._store_facts(f, facts)
                self._store_quarter(f, facts)
                self.db.execute("UPDATE filing SET status = 'parsed', sha256 = ?, error = NULL WHERE id = ?",
                                (sha, f["id"]))
                report.xbrl_parsed += 1
            except Exception as exc:
                log.warning("XBRL %s failed: %s", f["xbrl_url"], exc)
                self.db.execute("UPDATE filing SET status = 'failed', error = ? WHERE id = ?", (str(exc), f["id"]))
                report.xbrl_failed += 1

    def _store_blob(self, content: bytes, mime: str, ext: str) -> str:
        sha = hashlib.sha256(content).hexdigest()
        path = self.settings.blob_dir / sha[:2] / sha[2:4] / f"{sha}.{ext}"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.db.execute("INSERT OR IGNORE INTO blob (sha256, mime, bytes, path) VALUES (?, ?, ?, ?)",
                        (sha, mime, len(content), str(path)))
        return sha

    def _store_facts(self, filing: dict, facts: list[xbrl.Fact]) -> None:
        self.db.execute("DELETE FROM xbrl_fact WHERE filing_id = ?", (filing["id"],))
        self.db.executemany(
            """INSERT INTO xbrl_fact (filing_id, isin, concept, context_id, period_kind, period_start,
                                      period_end, dims, unit, decimals, value_num, value_text)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(filing["id"], filing["isin"], f.concept, f.context.id, f.context.kind, f.context.start,
              f.context.end or f.context.instant, f.dims_key, f.unit, f.decimals, f.value_num, f.value_text)
             for f in facts],
        )

    def _store_quarter(self, filing: dict, facts: list[xbrl.Fact]) -> None:
        m = xbrl.quarter_metrics(facts)
        if not m or not m.period_end:
            return
        consolidated = m.consolidated if m.consolidated is not None else bool(filing["consolidated"])
        existing = self.db.one(
            "SELECT filed_at FROM quarter_metric WHERE isin = ? AND period_end = ? AND consolidated = ?",
            (filing["isin"], m.period_end, int(consolidated)),
        )
        # A revised filing replaces the original; an older one never overwrites a newer one.
        if existing and (existing["filed_at"] or "") > (filing["filed_at"] or ""):
            return
        cols = list(m.values)
        self.db.execute(
            f"""INSERT OR REPLACE INTO quarter_metric
                (isin, period_end, consolidated, period_start, audited, source_filing, filed_at, {", ".join(cols)})
                VALUES (?, ?, ?, ?, ?, ?, ?, {", ".join("?" for _ in cols)})""",
            (filing["isin"], m.period_end, int(consolidated), m.period_start, m.audited, filing["id"],
             filing["filed_at"], *[m.values[c] for c in cols]),
        )
