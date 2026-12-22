import pytest

from yadp.classify import classify

CASES = [
    # (category, subcategory, subject, expected doc_type, kept)
    ("Company Update", "Earnings Call Transcript", "Transcript of Q2 FY26 earnings call", "concall_transcript", True),
    ("Analysts/Institutional Investor Meet/Con. Call Updates", None, "Investor Presentation for Q2 FY26", "investor_presentation", True),
    ("Credit Rating", None, "CRISIL reaffirms rating on bank facilities", "credit_rating", True),
    ("AGM/EGM", "Annual Report", "Annual Report for FY 2024-25", "annual_report", True),
    ("Result", "Financial Results", "Unaudited Financial Results for the quarter ended 30 Sep 2025", "results", True),
    ("Board Meeting", "Outcome of Board Meeting", "Outcome of Board Meeting held on 12 Nov 2025", "board_outcome", True),
    ("Company Update", None, "Acquisition of 51% stake in XYZ Pvt Ltd", "material_event", True),
    ("Company Update", None, "Receipt of order worth Rs 450 crore from NHAI", "material_event", True),
    ("Insider Trading / SAST", None, "Closure of Trading Window", "noise", False),
    ("Company Update", None, "Newspaper publication of financial results", "noise", False),
    ("Company Update", None, "Intimation of Analyst / Investor Meet on 14 Nov", "noise", False),
    ("Compliances", "Reg. 39 (3) - Details of Loss of Certificate", "Issue of duplicate share certificate", "noise", False),
    ("Company Update", None, "Allotment of equity shares under ESOP scheme", "noise", False),
    ("Company Update", None, "General update on research facility", "other", False),
]


@pytest.mark.parametrize("cat,sub,subject,doc_type,keep", CASES)
def test_classify(cat, sub, subject, doc_type, keep):
    c = classify(cat, sub, subject)
    assert (c.doc_type, c.keep) == (doc_type, keep)


def test_notice_about_a_presentation_is_not_the_presentation():
    c = classify("Company Update", None, "Newspaper advertisement regarding investor presentation")
    assert c.keep is False
