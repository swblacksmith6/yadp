"""Exchange adapters. Each one isolates an unofficial API so a change is a one-file fix."""

from dataclasses import dataclass, field


@dataclass
class Listing:
    """A company as one exchange knows it."""

    name: str
    isin: str | None = None
    nse_symbol: str | None = None
    bse_code: str | None = None
    bse_symbol: str | None = None


@dataclass
class Announcement:
    """One row from an exchange's announcement feed, normalised."""

    exchange: str
    source_id: str
    filed_at: str
    category: str | None
    subcategory: str | None
    subject: str
    source_url: str | None
    raw: dict = field(repr=False)
    isin: str | None = None


@dataclass
class ResultFiling:
    """A financial-results filing that carries an XBRL instance."""

    exchange: str
    source_id: str
    filed_at: str
    period_start: str | None
    period_end: str | None
    consolidated: bool | None
    audited: str | None
    xbrl_url: str | None
    pdf_url: str | None
    raw: dict = field(repr=False)
