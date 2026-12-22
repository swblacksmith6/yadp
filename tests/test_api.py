"""REST routes and MCP tools share one service layer; check both surfaces."""


from fastapi.testclient import TestClient

from yadp.api import create_app
from yadp.mcp_server import build_mcp
from yadp.sync import Yadp

from .test_sync import ISIN, TODAY  # noqa: F401  (reuses the mocked exchange fixture)
from .test_sync import exchange  # noqa: F401


def test_rest_flow(settings, exchange):  # noqa: F811
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json() == {"ok": True}
        res = client.get("/companies/resolve", params={"q": "Reliance Industries"}).json()
        assert res["best"]["isin"] == ISIN
        assert client.get("/companies/INE000000000/quarters").status_code == 404

        job = client.post(f"/companies/{ISIN}/sync").json()
        state = None
        for _ in range(200):
            state = client.get(f"/jobs/{job['job_id']}").json()
            if state["state"] in ("done", "failed"):
                break
        assert state["state"] == "done", state
        quarters = client.get(f"/companies/{ISIN}/quarters", params={"basis": "standalone"}).json()
        assert quarters and quarters[-1]["revenue"] == 128260.0
        filings = client.get(f"/companies/{ISIN}/filings", params={"doc_type": "results_xbrl"}).json()
        assert len(filings) == 1 and filings[0]["status"] == "parsed"
        assert client.get(f"/filings/{filings[0]['id']}").json()["xbrl_url"].endswith(".xml")


async def test_mcp_tools(settings, exchange):  # noqa: F811
    app = Yadp(settings)
    try:
        mcp = build_mcp(lambda: app)
        names = {t.name for t in await mcp.list_tools()}
        assert {"resolve_company", "sync_company", "job_status", "get_company", "list_companies",
                "list_filings", "get_quarterly_metrics", "get_xbrl_facts"} <= names
        await mcp.call_tool("resolve_company", {"query": ISIN})
        result = await mcp.call_tool("get_company", {"isin": ISIN})
        assert ISIN in str(result)
    finally:
        await app.aclose()
