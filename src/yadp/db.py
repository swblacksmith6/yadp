"""SQLite storage. One file holds the company registry, filing index and XBRL numbers."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS company (
    isin            TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    nse_symbol      TEXT,
    bse_code        TEXT,
    aliases         TEXT NOT NULL DEFAULT '[]',
    last_synced_at  TEXT
);
CREATE INDEX IF NOT EXISTS company_nse ON company(nse_symbol);
CREATE INDEX IF NOT EXISTS company_bse ON company(bse_code);

CREATE TABLE IF NOT EXISTS filing (
    id            INTEGER PRIMARY KEY,
    isin          TEXT NOT NULL REFERENCES company(isin),
    exchange      TEXT NOT NULL CHECK (exchange IN ('BSE', 'NSE')),
    source_id     TEXT NOT NULL,
    filed_at      TEXT NOT NULL,
    category      TEXT,
    subcategory   TEXT,
    subject       TEXT,
    doc_type      TEXT NOT NULL,
    keep          INTEGER NOT NULL,
    source_url    TEXT,
    xbrl_url      TEXT,
    period_end    TEXT,
    consolidated  INTEGER,
    status        TEXT NOT NULL DEFAULT 'indexed',
    sha256        TEXT,
    error         TEXT,
    raw           TEXT NOT NULL,
    UNIQUE (exchange, source_id)
);
CREATE INDEX IF NOT EXISTS filing_company ON filing(isin, filed_at);
CREATE INDEX IF NOT EXISTS filing_type ON filing(isin, doc_type);

CREATE TABLE IF NOT EXISTS blob (
    sha256  TEXT PRIMARY KEY,
    mime    TEXT,
    bytes   INTEGER NOT NULL,
    path    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS xbrl_fact (
    filing_id     INTEGER NOT NULL REFERENCES filing(id) ON DELETE CASCADE,
    isin          TEXT NOT NULL,
    concept       TEXT NOT NULL,
    context_id    TEXT NOT NULL,
    period_kind   TEXT NOT NULL,
    period_start  TEXT,
    period_end    TEXT,
    dims          TEXT NOT NULL DEFAULT '',
    unit          TEXT,
    decimals      TEXT,
    value_num     REAL,
    value_text    TEXT
);
CREATE INDEX IF NOT EXISTS fact_lookup ON xbrl_fact(isin, concept, period_end);
CREATE INDEX IF NOT EXISTS fact_filing ON xbrl_fact(filing_id);

CREATE TABLE IF NOT EXISTS quarter_metric (
    isin            TEXT NOT NULL,
    period_end      TEXT NOT NULL,
    consolidated    INTEGER NOT NULL,
    period_start    TEXT,
    revenue         REAL,
    other_income    REAL,
    total_income    REAL,
    total_expenses  REAL,
    material_cost   REAL,
    employee_cost   REAL,
    finance_costs   REAL,
    depreciation    REAL,
    ebitda          REAL,
    exceptional     REAL,
    pbt             REAL,
    tax             REAL,
    pat             REAL,
    pat_owners      REAL,
    eps_basic       REAL,
    eps_diluted     REAL,
    audited         TEXT,
    source_filing   INTEGER REFERENCES filing(id) ON DELETE SET NULL,
    filed_at        TEXT,
    PRIMARY KEY (isin, period_end, consolidated)
);

CREATE TABLE IF NOT EXISTS sync_state (
    isin       TEXT NOT NULL,
    source     TEXT NOT NULL,
    watermark  TEXT NOT NULL,
    PRIMARY KEY (isin, source)
);

CREATE TABLE IF NOT EXISTS job (
    id          TEXT PRIMARY KEY,
    isin        TEXT NOT NULL,
    state       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    progress    TEXT NOT NULL DEFAULT '{}',
    error       TEXT
);
"""


class Database:
    """Thin wrapper over sqlite3, safe to share across threads with a lock."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def execute(self, sql: str, params: Iterable[Any] | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Iterable[Any] | dict]) -> None:
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.executemany(sql, rows)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, params: Iterable[Any] | dict = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: Iterable[Any] | dict = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # --- company ---------------------------------------------------------

    def upsert_company(self, isin: str, name: str, nse_symbol: str | None, bse_code: str | None,
                       alias: str | None = None) -> None:
        existing = self.one("SELECT aliases FROM company WHERE isin = ?", (isin,))
        aliases = set(json.loads(existing["aliases"])) if existing else set()
        if alias:
            aliases.add(alias.strip().lower())
        self.execute(
            """
            INSERT INTO company (isin, name, nse_symbol, bse_code, aliases)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(isin) DO UPDATE SET
                name = excluded.name,
                nse_symbol = COALESCE(excluded.nse_symbol, company.nse_symbol),
                bse_code = COALESCE(excluded.bse_code, company.bse_code),
                aliases = excluded.aliases
            """,
            (isin, name, nse_symbol, bse_code, json.dumps(sorted(aliases))),
        )

    def get_company(self, isin: str) -> dict | None:
        return self.one("SELECT * FROM company WHERE isin = ?", (isin,))

    def find_company_local(self, query: str) -> dict | None:
        q = query.strip()
        row = self.one(
            "SELECT * FROM company WHERE isin = ? OR upper(nse_symbol) = upper(?) OR bse_code = ?",
            (q.upper(), q, q),
        )
        if row:
            return row
        needle = json.dumps(q.lower())
        return self.one("SELECT * FROM company WHERE instr(aliases, ?) > 0", (needle,))

    # --- sync state --------------------------------------------------------

    def get_watermark(self, isin: str, source: str) -> str | None:
        row = self.one("SELECT watermark FROM sync_state WHERE isin = ? AND source = ?", (isin, source))
        return row["watermark"] if row else None

    def set_watermark(self, isin: str, source: str, watermark: str) -> None:
        self.execute(
            "INSERT INTO sync_state (isin, source, watermark) VALUES (?, ?, ?) "
            "ON CONFLICT(isin, source) DO UPDATE SET watermark = excluded.watermark",
            (isin, source, watermark),
        )
