"""Classify announcements into document types and decide which ones to keep.

Neither exchange tags concall transcripts or investor presentations with a
dedicated category, so classification reads the category, subcategory and the
free-text subject together. Rules run top to bottom; the first match wins.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Document types kept for the repository (agreed with the user, 21 Dec 2026).
KEPT_TYPES = (
    "results",
    "annual_report",
    "concall_transcript",
    "investor_presentation",
    "credit_rating",
    "board_outcome",
    "material_event",
)
# Results filings that carry XBRL come from the results APIs, not announcements.
RESULTS_XBRL = "results_xbrl"


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.IGNORECASE)


# Routine notices that never carry analysable content. Checked after the priority
# rules and before the rest, so "newspaper publication of financial results" is not kept.
NOISE = _rx(
    r"trading window",
    r"newspaper",
    r"advertisement",
    r"publication",
    r"loss of (share )?certificate",
    r"duplicate (share )?certificate",
    r"reg(ulation)?\.?\s*39\s*\(3\)",
    r"reg(ulation)?\.?\s*74\s*\(5\)",
    r"reg(ulation)?\.?\s*7\s*\(3\)",
    r"reg(ulation)?\.?\s*40\s*\(9\)",
    r"compliance certificate",
    r"esop|esos|employee stock option|allotment of equity shares under",
    r"record date",
    r"book closure",
    r"postal ballot",
    r"scrutini[sz]er",
    r"voting results",
    r"change in (registered|corporate) office address",
    r"(intimation|schedule) of (analyst|investor)",
    r"audio recording",
    r"press release.*(dividend|record)",
    r"certificate under",
    r"disclosures? under reg(ulation)?\.?\s*(29|31)",
    r"sebi \(sast\)|insider trading|\bpit\b",
)

# Documents worth keeping even when their category or wording looks routine.
PRIORITY_RULES: list[tuple[str, re.Pattern]] = [
    ("concall_transcript", _rx(r"transcript")),
    ("investor_presentation", _rx(r"investor presentation", r"earnings presentation",
                                  r"\bpresentation\b")),
    ("credit_rating", _rx(r"credit rating", r"\brating\b.*\b(crisil|icra|care|india ratings|acuite|brickwork|infomerics)",
                          r"\b(crisil|icra|care ratings|india ratings|acuite|brickwork|infomerics)\b")),
    ("annual_report", _rx(r"annual report", r"integrated report", r"business responsibility")),
]

RULES: list[tuple[str, re.Pattern]] = [
    ("results", _rx(r"financial results?", r"^result\b", r"financial result updates",
                    r"integrated filing", r"quarterly results?", r"audited results?",
                    r"unaudited results?")),
    ("board_outcome", _rx(r"outcome of (the )?board", r"board meeting outcome",
                          r"outcome of (the )?meeting")),
    ("material_event", _rx(
        r"acquisition", r"acquire", r"amalgamation", r"merger", r"demerger",
        r"scheme of arrangement", r"joint venture", r"divest", r"disinvest",
        r"sale of (business|undertaking|stake|division)", r"slump sale",
        r"fund rais", r"\bqip\b", r"qualified institutions placement", r"preferential issue",
        r"rights issue", r"buy-?back", r"delisting", r"open offer",
        r"bagging|receipt of (an? )?(order|contract)|order (win|received|inflow)|award of (contract|order)",
        r"insolvency", r"\bnclt\b", r"litigation", r"\bfraud\b", r"default",
        r"resignation of (the )?(statutory )?auditor", r"change in (statutory )?auditor",
        r"resignation of (the )?(managing director|ceo|cfo|chief)",
        r"appointment of (the )?(managing director|ceo|cfo|chief)",
        r"commencement of (commercial )?(production|operations)", r"capacity expansion",
        r"capex", r"strike", r"lock-?out", r"\bfire\b", r"cyber", r"penalt", r"show cause",
        r"\bsearch(es)? (operation|by)", r"survey by (income tax|it department)",
    )),
]


# Notices about a priority document that are not the document itself.
_PRIORITY_NOISE = _rx(r"newspaper", r"advertisement", r"(intimation|schedule) of (analyst|investor)",
                      r"audio recording", r"notice of (the )?(agm|annual general meeting)")


@dataclass(frozen=True)
class Classification:
    doc_type: str
    keep: bool


def classify(category: str | None, subcategory: str | None, subject: str | None) -> Classification:
    text = " | ".join(p for p in (category, subcategory, subject) if p)
    if not text:
        return Classification("other", False)
    for doc_type, pattern in PRIORITY_RULES:
        if pattern.search(text) and not _PRIORITY_NOISE.search(text):
            return Classification(doc_type, True)
    if NOISE.search(text):
        return Classification("noise", False)
    for doc_type, pattern in RULES:
        if pattern.search(text):
            return Classification(doc_type, True)
    return Classification("other", False)
