"""Live check against the real exchanges. Run on your own machine: pytest -m live -s

BSE and NSE sit behind Akamai, which blocks most cloud and datacenter IPs, so this
is skipped by default and is expected to fail from CI or a cloud sandbox.
"""

import json
import os

import pytest

from yadp import service
from yadp.sync import Yadp

COMPANIES = os.environ.get("YADP_LIVE_COMPANIES", "RELIANCE,INE467B01029,Dixon Technologies").split(",")


@pytest.mark.live
@pytest.mark.parametrize("query", COMPANIES)
async def test_live_sync(settings, query):
    app = Yadp(settings)
    try:
        res = await app.resolve(query)
        assert res.best, f"could not resolve {query}: {res.warnings}"
        report = await app.sync(res.best.isin)
        print(json.dumps({"query": query, "company": res.best.to_dict(), "report": report.to_dict()}, indent=2))
        assert report.announcements, report.warnings
        assert service.quarters(app.db, res.best.isin)
    finally:
        await app.aclose()
