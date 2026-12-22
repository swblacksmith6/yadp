from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def ril_xbrl() -> bytes:
    return (FIXTURES / "nse_xbrl_reliance_q3fy25_standalone.xml").read_bytes()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("YADP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("YADP_RATE", "1000")
    from yadp.config import Settings
    return Settings()
