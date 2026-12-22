"""Runtime settings, read from environment variables with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("YADP_DATA_DIR", "~/.yadp")).expanduser())
    host: str = field(default_factory=lambda: _env("YADP_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("YADP_PORT", "8765")))
    years: int = field(default_factory=lambda: int(_env("YADP_YEARS", "3")))
    # Requests per second per exchange. Both exchanges block aggressive clients.
    rate_per_sec: float = field(default_factory=lambda: float(_env("YADP_RATE", "2")))
    timeout: float = field(default_factory=lambda: float(_env("YADP_TIMEOUT", "30")))
    bse_api: str = field(default_factory=lambda: _env("YADP_BSE_API", "https://api.bseindia.com/BseIndiaAPI/api"))
    bse_site: str = field(default_factory=lambda: _env("YADP_BSE_SITE", "https://www.bseindia.com"))
    # NSE moved its site to nseindia.in; nseindia.com redirects there.
    nse_site: str = field(default_factory=lambda: _env("YADP_NSE_SITE", "https://www.nseindia.in"))
    nse_archives: str = field(default_factory=lambda: _env("YADP_NSE_ARCHIVES", "https://nsearchives.nseindia.com"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "yadp.sqlite"

    @property
    def blob_dir(self) -> Path:
        return self.data_dir / "blobs"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.blob_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    return Settings()
