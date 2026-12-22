"""End-to-end: resolve, sync and query one company against mocked exchange endpoints."""

from datetime import date

import httpx
import pytest
import respx

from yadp import service
from yadp.dates import parse_dt
from yadp.sources.bse import parse_lookup
from yadp.sync import Yadp

ISIN = "INE002A01018"
TODAY = date(2025, 12, 31)
XBRL_URL = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_117298_1348254_16012025082021.xml"

BSE_LOOKUP_HTML = (
    "<ul><li class='quotemenu'><a href='#'><span>RELIANCE INDUSTRIES LTD</span>&nbsp;&nbsp;"
    "<span><strong>RELIANCE</strong>&nbsp;&nbsp;&nbsp;INE002A01018&nbsp;&nbsp;&nbsp;500325</span></a></li>"
    "<li><a href='#'><span>RELIANCE INFRASTRUCTURE LTD.</span>&nbsp;<span><strong>RELIANCE</strong>INFRA"
    "&nbsp;&nbsp;INE036A01016&nbsp;&nbsp;500390</span></a></li></ul>"
)


def bse_row(i, cat, sub, headline, when):
    return {"NEWSID": f"n{i}", "SCRIP_CD": 500325, "NEWSSUB": f"Reliance Industries Ltd - 500325 - {sub or cat}",
            "NEWS_DT": when, "HEADLINE": headline, "CATEGORYNAME": cat, "SUBCATNAME": sub,
            "ATTACHMENTNAME": f"file{i}.pdf"}


BSE_PAGE_1 = {"Table": [
    bse_row(1, "Result", "Financial Results", "Unaudited financial results for quarter ended 31 Dec 2024", "2025-01-16T20:20:00.1"),
    bse_row(2, "Insider Trading / SAST", None, "Closure of Trading Window", "2025-03-25T18:00:00"),
], "Table1": [{"ROWCNT": 3}]}
BSE_PAGE_2 = {"Table": [
    bse_row(3, "Company Update", "Earnings Call Transcript", "Transcript of Q3 FY25 earnings call", "2025-01-20T10:00:00"),
], "Table1": [{"ROWCNT": 3}]}

NSE_ANN = [
    {"symbol": "RELIANCE", "desc": "Analysts/Institutional Investor Meet/Con. Call Updates",
     "attchmntText": "Reliance has informed the Exchange about the investor presentation for Q3 FY25",
     "attchmntFile": "https://nsearchives.nseindia.com/corporate/RELIANCE_ppt.pdf", "sm_isin": ISIN,
     "sort_date": "2025-01-16 21:00:00", "seq_id": "900001"},
    {"symbol": "RELIANCE", "desc": "Credit Rating",
     "attchmntText": "CRISIL reaffirmed the rating", "attchmntFile": "https://nsearchives.nseindia.com/corporate/r.pdf",
     "sm_isin": ISIN, "sort_date": "2025-06-02 11:00:00", "seq_id": "900002"},
]
NSE_RESULTS = [{
    "seqNumber": "1189823", "broadCastDate": "16-Jan-2025 20:20:21", "fromDate": "01-Oct-2024",
    "toDate": "31-Dec-2024", "consolidated": "Non-Consolidated", "audited": "Un-Audited",
    "isin": ISIN, "symbol": "RELIANCE", "xbrl": XBRL_URL,
}]
NSE_AR = {"data": [{"companyName": "Reliance Industries Limited", "fromYr": "2024", "toYr": "2025",
                    "broadcast_dttm": "05-AUG-2025 18:00:00",
                    "fileName": "https://nsearchives.nseindia.com/annual_reports/AR_RIL_2024_2025.pdf"},
                   {"companyName": "Reliance Industries Limited", "fromYr": "2015", "toYr": "2016",
                    "fileName": "https://nsearchives.nseindia.com/annual_reports/AR_RIL_2015_2016.pdf"}]}


def test_bse_lookup_parser_splits_rows_and_strips_highlight():
    rows = parse_lookup(BSE_LOOKUP_HTML)
    assert [(r.name, r.bse_symbol, r.isin, r.bse_code) for r in rows] == [
        ("RELIANCE INDUSTRIES LTD", "RELIANCE", "INE002A01018", "500325"),
        ("RELIANCE INFRASTRUCTURE LTD.", "RELIANCEINFRA", "INE036A01016", "500390"),
    ]


@pytest.fixture
def exchange(ril_xbrl):
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.bseindia.com/BseIndiaAPI/api/PeerSmartSearch/w").respond(text=BSE_LOOKUP_HTML)

        def bse_ann(request):
            page = request.url.params["pageno"]
            if request.url.params["strPrevDate"] < "20250101":
                return httpx.Response(200, json={"Table": [], "Table1": [{"ROWCNT": 0}]})
            return httpx.Response(200, json=BSE_PAGE_1 if page == "1" else BSE_PAGE_2)

        mock.get("https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w").mock(side_effect=bse_ann)
        mock.get("https://www.nseindia.in/").respond(text="<html></html>")
        mock.get("https://www.nseindia.in/api/NextApi/globalSearch/equity").respond(
            json={"data": [{"symbol": "RELIANCE", "companyName": "Reliance Industries Limited"}]})

        def meta(request):
            sym = request.url.params["symbol"]
            isin = {"RELIANCE": ISIN, "RELINFRA": "INE036A01016"}.get(sym)
            return httpx.Response(200, json={"symbol": sym, "isin": isin,
                                             "companyName": "Reliance Industries Limited"} if isin else {})

        mock.get("https://www.nseindia.in/api/NextApi/apiClient/GetQuoteApi").mock(side_effect=meta)

        def window(request):
            p = request.url.params
            return parse_dt(p["from_date"]), parse_dt(p["to_date"] + " 23:59:59")

        def nse_ann(request):
            lo, hi = window(request)
            return httpx.Response(200, json=[r for r in NSE_ANN if lo <= parse_dt(r["sort_date"]) <= hi])

        mock.get("https://www.nseindia.in/api/corporate-announcements").mock(side_effect=nse_ann)

        def legacy(request):
            lo, hi = window(request)
            return httpx.Response(200, json=[r for r in NSE_RESULTS if lo <= parse_dt(r["broadCastDate"]) <= hi])

        mock.get("https://www.nseindia.in/api/corporates-financial-results").mock(side_effect=legacy)
        mock.get("https://www.nseindia.in/api/integrated-filing-results").respond(
            json={"data": [], "totalCount": 0, "page": 1, "size": 20})
        mock.get("https://www.nseindia.in/api/annual-reports").respond(json=NSE_AR)
        mock.get(XBRL_URL).respond(content=ril_xbrl)
        yield mock


async def test_resolve_sync_and_query(settings, exchange):
    app = Yadp(settings)
    try:
        res = await app.resolve("Reliance Industries")
        best = res.best
        assert best is not None and best.isin == ISIN
        assert (best.nse_symbol, best.bse_code) == ("RELIANCE", "500325")
        # A second resolve is served from the local registry.
        assert (await app.resolve("reliance industries")).best.isin == ISIN

        report = await app.sync(ISIN, today=TODAY)
        assert report.announcements == {"BSE": 3, "NSE": 2}
        assert report.skipped == 1
        assert report.kept_by_type == {"results": 1, "concall_transcript": 1, "investor_presentation": 1,
                                       "credit_rating": 1, "annual_report": 1}
        assert (report.results_filings, report.xbrl_parsed, report.xbrl_failed) == (1, 1, 0)

        rows = service.quarters(app.db, ISIN)
        assert len(rows) == 1
        q = rows[0]
        assert (q["period_end"], q["basis"], q["revenue"], q["pat"], q["eps_basic"]) == (
            "2024-12-31", "standalone", 128260.0, 8721.0, 6.44)

        filings = service.list_filings(app.db, ISIN)
        assert {f["doc_type"] for f in filings} == {
            "results", "results_xbrl", "concall_transcript", "investor_presentation", "credit_rating", "annual_report"}
        assert service.facts(app.db, ISIN, concept="Segment*", period_end="2024-12-31")

        # Second run is incremental and does not duplicate anything.
        again = await app.sync(ISIN, today=TODAY)
        assert again.xbrl_parsed == 0
        assert len(service.list_filings(app.db, ISIN, include_skipped=True)) == len(
            service.list_filings(app.db, ISIN)) + 1
        assert len(service.quarters(app.db, ISIN)) == 1
    finally:
        await app.aclose()


async def test_one_exchange_blocked_does_not_stop_the_other(settings, exchange):
    exchange.get("https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w").respond(403, text="Access Denied")
    app = Yadp(settings)
    try:
        await app.resolve(ISIN)
        report = await app.sync(ISIN, today=TODAY)
        assert "BSE" not in report.announcements and report.announcements["NSE"] == 2
        assert any("BSE announcements" in w for w in report.warnings)
        assert report.xbrl_parsed == 1
    finally:
        await app.aclose()
