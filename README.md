# yadp

Yet Another Doc Parser: a local repository of Indian listed companies' mandatory BSE/NSE
filings, served to agents over a REST API and an MCP server on 127.0.0.1.

Give it a company name, symbol, BSE code or ISIN. It resolves the ISIN, indexes the last
3 years of announcements from both exchanges, and turns the results XBRL into quarterly
numbers, standalone and consolidated. Design: [Yadp design doc](https://claude.ai/artifact/UJNgFrPkNgAXp1yM5KqnCw).

## Status

Phase 1 (this code): company lookup, 3-year filing index with classification, results XBRL
into quarterly rows, REST + MCP. Phase 2 adds PDF download, cross-exchange dedupe and Docling
to Markdown. Phase 3 adds local-model extraction of per-quarter fields.

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

yadp resolve "Reliance Industries"     # name, symbol, BSE code or ISIN
yadp sync RELIANCE                     # index + XBRL, prints counts per document type
yadp serve                             # REST on http://127.0.0.1:8765, MCP at /mcp/
yadp mcp                               # MCP over stdio
```

Add it to Claude Code as an MCP server:

```bash
claude mcp add yadp -- /path/to/yadp/.venv/bin/yadp mcp
# or, with `yadp serve` running:
claude mcp add --transport http yadp http://127.0.0.1:8765/mcp/
```

The BSE and NSE endpoints sit behind Akamai and refuse most cloud/datacenter IPs, so run
it from a normal home or office connection. `nsearchives.nseindia.com` (the XBRL and PDF
files) is not blocked.

## REST API

| Route | Returns |
| --- | --- |
| `GET /companies/resolve?q=` | Candidates with ISIN, NSE symbol, BSE code |
| `POST /companies/{isin}/sync?years=3&full=false` | Starts a sync job; returns `job_id` |
| `GET /jobs/{job_id}` | Job state and the sync report |
| `GET /companies` / `GET /companies/{isin}` | Registry, filing counts by type |
| `GET /companies/{isin}/filings?doc_type=&from=&to=&include_skipped=` | Filing index, newest first |
| `GET /filings/{id}` | One filing with the exchange's raw record |
| `GET /companies/{isin}/quarters?basis=both&unit=crore` | Quarterly P&L from XBRL |
| `GET /companies/{isin}/facts?concept=Segment*&period_end=` | Raw XBRL facts |

OpenAPI docs at `/docs`. MCP tools mirror these: `resolve_company`, `sync_company`,
`job_status`, `get_company`, `list_companies`, `list_filings`, `get_quarterly_metrics`,
`get_xbrl_facts`.

## Document types

Kept: `results`, `annual_report`, `concall_transcript`, `investor_presentation`,
`credit_rating`, `board_outcome`, `material_event`, plus `results_xbrl` (the structured
results). Routine notices (trading window, newspaper ads, ESOP allotments, certificates)
are indexed as skipped so they can be audited but are never downloaded.

## Data

Everything lives under `YADP_DATA_DIR` (default `~/.yadp`): `yadp.sqlite` and
content-addressed files under `blobs/`. Other settings: `YADP_PORT`, `YADP_YEARS`,
`YADP_RATE` (requests per second per exchange, default 2).

## Tests

```bash
pytest                 # offline; exchange responses are mocked
pytest -m live -s      # real exchanges, from your own machine
```
