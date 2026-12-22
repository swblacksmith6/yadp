from yadp import xbrl

CR = 1e7


def test_parses_real_nse_results_xbrl(ril_xbrl):
    facts = xbrl.parse(ril_xbrl)
    assert len(facts) > 200
    kinds = {f.context.id: f.context.kind for f in facts}
    assert kinds["OneD"] == "Q"
    # The year-to-date context reuses the quarter's dates; its id prefix decides.
    assert kinds["FourD"] == "YTD"
    assert kinds["OneI"] == "I"


def test_quarter_metrics_match_the_filing(ril_xbrl):
    m = xbrl.quarter_metrics(xbrl.parse(ril_xbrl))
    assert (m.period_start, m.period_end) == ("2024-10-01", "2024-12-31")
    assert m.consolidated is False
    assert m.audited == "Unaudited"
    v = m.values
    assert v["revenue"] / CR == 128260
    assert v["pat"] / CR == 8721
    assert v["pbt"] / CR == 11597
    assert v["eps_basic"] == 6.44
    # EBITDA = PBT before exceptional + finance costs + D&A - other income
    assert round(v["ebitda"] / CR) == 11597 + 2371 + 4459 - 3214


def test_ytd_values_are_not_mixed_into_the_quarter(ril_xbrl):
    facts = xbrl.parse(ril_xbrl)
    ytd = [f for f in facts if f.concept == "RevenueFromOperations" and f.context.kind == "YTD"]
    assert ytd and ytd[0].value_num / CR == 396645


def test_inline_xbrl():
    doc = b"""<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
      xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:in-bse-fin="urn:x">
      <body><ix:header><ix:resources>
        <xbrli:context id="OneD"><xbrli:entity><xbrli:identifier scheme="s">X</xbrli:identifier></xbrli:entity>
          <xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2025-06-30</xbrli:endDate></xbrli:period></xbrli:context>
      </ix:resources></ix:header>
      <p><ix:nonFraction name="in-bse-fin:RevenueFromOperations" contextRef="OneD" unitRef="INR" scale="7" decimals="-7">1,234.5</ix:nonFraction></p>
      <p><ix:nonNumeric name="in-bse-fin:NatureOfReportStandaloneConsolidated" contextRef="OneD">Consolidated</ix:nonNumeric></p>
      </body></html>"""
    m = xbrl.quarter_metrics(xbrl.parse(doc))
    assert m.consolidated is True
    assert m.values["revenue"] == 1234.5e7
