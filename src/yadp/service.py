"""Read-side queries shared by the REST API and the MCP server, so the two never drift."""

from __future__ import annotations

import json

from .db import Database
from .xbrl import METRICS

CRORE = 1e7
METRIC_COLUMNS = list(METRICS) + ["ebitda"]
PER_SHARE = {"eps_basic", "eps_diluted"}


def company(db: Database, isin: str) -> dict | None:
    row = db.get_company(isin)
    if not row:
        return None
    row["aliases"] = json.loads(row["aliases"])
    row["filings"] = {
        r["doc_type"]: r["n"]
        for r in db.query("SELECT doc_type, count(*) AS n FROM filing WHERE isin = ? AND keep = 1 "
                          "GROUP BY doc_type ORDER BY doc_type", (isin,))
    }
    row["skipped_filings"] = db.one("SELECT count(*) AS n FROM filing WHERE isin = ? AND keep = 0",
                                    (isin,))["n"]
    row["quarters"] = db.one("SELECT count(*) AS n FROM quarter_metric WHERE isin = ?", (isin,))["n"]
    return row


def list_companies(db: Database) -> list[dict]:
    return db.query("SELECT isin, name, nse_symbol, bse_code, last_synced_at FROM company ORDER BY name")


def list_filings(db: Database, isin: str, doc_type: str | None = None, date_from: str | None = None,
                 date_to: str | None = None, include_skipped: bool = False, limit: int = 200,
                 offset: int = 0) -> list[dict]:
    where, params = ["isin = ?"], [isin]
    if doc_type:
        where.append("doc_type = ?")
        params.append(doc_type)
    if not include_skipped:
        where.append("keep = 1")
    if date_from:
        where.append("filed_at >= ?")
        params.append(date_from)
    if date_to:
        where.append("filed_at <= ?")
        params.append(date_to + "T23:59:59" if len(date_to) == 10 else date_to)
    params += [max(1, min(limit, 1000)), max(0, offset)]
    return db.query(
        f"""SELECT id, exchange, filed_at, doc_type, category, subcategory, subject, source_url,
                   xbrl_url, period_end, consolidated, status
            FROM filing WHERE {' AND '.join(where)} ORDER BY filed_at DESC LIMIT ? OFFSET ?""",
        params,
    )


def get_filing(db: Database, filing_id: int) -> dict | None:
    row = db.one("SELECT * FROM filing WHERE id = ?", (filing_id,))
    if row:
        row["raw"] = json.loads(row["raw"])
    return row


def quarters(db: Database, isin: str, date_from: str | None = None, date_to: str | None = None,
             basis: str = "both", unit: str = "crore") -> list[dict]:
    """Quarterly headline numbers. Amounts in INR crore by default (EPS stays in INR)."""
    where, params = ["isin = ?"], [isin]
    if basis in ("standalone", "consolidated"):
        where.append("consolidated = ?")
        params.append(1 if basis == "consolidated" else 0)
    if date_from:
        where.append("period_end >= ?")
        params.append(date_from)
    if date_to:
        where.append("period_end <= ?")
        params.append(date_to)
    rows = db.query(f"SELECT * FROM quarter_metric WHERE {' AND '.join(where)} "
                    "ORDER BY period_end DESC, consolidated", params)
    for r in rows:
        r["basis"] = "consolidated" if r.pop("consolidated") else "standalone"
        if unit == "crore":
            for c in METRIC_COLUMNS:
                if c not in PER_SHARE and r.get(c) is not None:
                    r[c] = round(r[c] / CRORE, 2)
        r["unit"] = "INR crore (EPS in INR)" if unit == "crore" else "INR"
    return rows


def facts(db: Database, isin: str, concept: str | None = None, period_end: str | None = None,
          filing_id: int | None = None, limit: int = 500) -> list[dict]:
    """Raw XBRL facts, for anything the quarterly view does not carry (segments, ratios)."""
    where, params = ["isin = ?"], [isin]
    if concept:
        where.append("concept LIKE ?")
        params.append(concept.replace("*", "%"))
    if period_end:
        where.append("period_end = ?")
        params.append(period_end)
    if filing_id:
        where.append("filing_id = ?")
        params.append(filing_id)
    params.append(max(1, min(limit, 5000)))
    return db.query(
        f"""SELECT filing_id, concept, context_id, period_kind, period_start, period_end, dims, unit,
                   decimals, value_num, value_text
            FROM xbrl_fact WHERE {' AND '.join(where)} ORDER BY period_end DESC, concept LIMIT ?""",
        params,
    )
