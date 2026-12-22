"""Parse exchange XBRL (instance documents and inline XBRL) into facts and quarterly metrics.

Indian results XBRL (BSE/NSE taxonomy `in-bse-fin`) has a quirk: the year-to-date
context (id prefix "Four") often carries the *quarter's* start and end dates.
Its values are year-to-date all the same. So the context id prefix decides the
period kind when it is a known one, and the dates only decide otherwise.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date

NS_XBRLI = "http://www.xbrl.org/2003/instance"
NS_XBRLDI = "http://xbrl.org/2006/xbrldi"
NS_LINK = "http://www.xbrl.org/2003/linkbase"
NS_IX = ("http://www.xbrl.org/2013/inlineXBRL", "http://www.xbrl.org/2008/inlineXBRL")
SKIP_NS = {NS_XBRLI, NS_LINK, "http://www.w3.org/1999/xlink"}

# Context id prefixes used by the BSE/NSE results taxonomy.
PREFIX_KIND = (("One", "Q"), ("Four", "YTD"))


@dataclass
class Context:
    id: str
    start: str | None = None
    end: str | None = None
    instant: str | None = None
    dims: dict[str, str] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        if self.instant:
            return "I"
        for prefix, kind in PREFIX_KIND:
            if self.id.startswith(prefix) and (len(self.id) == len(prefix) or self.id[len(prefix)].isupper()):
                return kind
        if self.start and self.end:
            days = (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days
            if days <= 100:
                return "Q"
            if days >= 360:
                return "FY"
            return "YTD"
        return "?"


@dataclass
class Fact:
    concept: str          # local name, e.g. RevenueFromOperations
    namespace: str
    context: Context
    unit: str | None
    decimals: str | None
    value_num: float | None
    value_text: str | None

    @property
    def dims_key(self) -> str:
        return json.dumps(self.context.dims, sort_keys=True) if self.context.dims else ""


def _split(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, local = tag[1:].split("}", 1)
        return ns, local
    return "", tag


def _date(text: str | None) -> str | None:
    if not text:
        return None
    return text.strip()[:10]


def _parse_contexts(root: ET.Element) -> dict[str, Context]:
    out = {}
    for el in root.iter(f"{{{NS_XBRLI}}}context"):
        ctx = Context(id=el.get("id", ""))
        period = el.find(f"{{{NS_XBRLI}}}period")
        if period is not None:
            ctx.start = _date(period.findtext(f"{{{NS_XBRLI}}}startDate"))
            ctx.end = _date(period.findtext(f"{{{NS_XBRLI}}}endDate"))
            ctx.instant = _date(period.findtext(f"{{{NS_XBRLI}}}instant"))
        for member in el.iter(f"{{{NS_XBRLDI}}}explicitMember"):
            ctx.dims[member.get("dimension", "")] = (member.text or "").strip()
        for member in el.iter(f"{{{NS_XBRLDI}}}typedMember"):
            ctx.dims[member.get("dimension", "")] = "".join(member.itertext()).strip()
        out[ctx.id] = ctx
    return out


def _to_num(text: str | None) -> float | None:
    if text is None:
        return None
    t = text.strip().replace(",", "")
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def parse(content: bytes) -> list[Fact]:
    """Parse an XBRL instance or an inline XBRL (XHTML) document."""
    root = ET.fromstring(content)
    contexts = _parse_contexts(root)
    facts: list[Fact] = []
    ns_root, local_root = _split(root.tag)

    if local_root == "xbrl":
        for el in root:
            ns, local = _split(el.tag)
            if ns in SKIP_NS or not ns:
                continue
            ref = el.get("contextRef")
            if not ref or ref not in contexts:
                continue
            if el.get(f"{{{'http://www.w3.org/2001/XMLSchema-instance'}}}nil") == "true":
                continue
            text = (el.text or "").strip()
            unit = el.get("unitRef")
            facts.append(Fact(local, ns, contexts[ref], unit, el.get("decimals"),
                              _to_num(text) if unit else None, None if unit else text))
        return facts

    # Inline XBRL: facts are ix:nonFraction / ix:nonNumeric elements anywhere in the page.
    nsmap = _collect_prefixes(content)
    for ix in NS_IX:
        for tag, numeric in (("nonFraction", True), ("nonNumeric", False)):
            for el in root.iter(f"{{{ix}}}{tag}"):
                ref = el.get("contextRef")
                if ref not in contexts:
                    continue
                prefix, _, local = (el.get("name") or "").rpartition(":")
                text = "".join(el.itertext()).strip()
                if numeric:
                    v = _to_num(text)
                    if v is not None:
                        v *= 10 ** int(el.get("scale") or 0)
                        if el.get("sign") == "-":
                            v = -v
                    facts.append(Fact(local, nsmap.get(prefix, prefix), contexts[ref], el.get("unitRef"),
                                      el.get("decimals"), v, None))
                else:
                    facts.append(Fact(local, nsmap.get(prefix, prefix), contexts[ref], None, None, None, text))
    return facts


def _collect_prefixes(content: bytes) -> dict[str, str]:
    return {m.group(1).decode(): m.group(2).decode()
            for m in re.finditer(rb'xmlns:([A-Za-z0-9_\-]+)="([^"]+)"', content)}


# --- quarterly metrics ------------------------------------------------------

# Column -> candidate concepts (first one present wins). Manufacturing/services
# Ind-AS names first; banking and NBFC names after.
METRICS: dict[str, tuple[str, ...]] = {
    "revenue": ("RevenueFromOperations", "InterestEarned", "TotalRevenueFromOperations"),
    "other_income": ("OtherIncome",),
    "total_income": ("Income", "TotalIncome"),
    "total_expenses": ("Expenses", "TotalExpenses"),
    "material_cost": ("CostOfMaterialsConsumed",),
    "employee_cost": ("EmployeeBenefitExpense", "EmployeesCost"),
    "finance_costs": ("FinanceCosts", "InterestExpended"),
    "depreciation": ("DepreciationDepletionAndAmortisationExpense",),
    "exceptional": ("ExceptionalItemsBeforeTax", "ExceptionalItems"),
    "pbt": ("ProfitBeforeTax", "ProfitLossFromOrdinaryActivitiesBeforeTax"),
    "tax": ("TaxExpense",),
    "pat": ("ProfitLossForPeriod", "ProfitLossForThePeriod", "NetProfitLossForThePeriod"),
    "pat_owners": ("ProfitOrLossAttributableToOwnersOfParent", "ProfitLossAttributableToOwnersOfParent"),
    "eps_basic": ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                  "BasicEarningsLossPerShareFromContinuingOperations",
                  "BasicEarningsPerShareAfterExtraordinaryItems"),
    "eps_diluted": ("DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                    "DilutedEarningsLossPerShareFromContinuingOperations",
                    "DilutedEarningsPerShareAfterExtraordinaryItems"),
}
PBT_BEFORE_EXCEPTIONAL = ("ProfitBeforeExceptionalItemsAndTax",)


@dataclass
class QuarterMetrics:
    period_start: str | None
    period_end: str | None
    consolidated: bool | None
    audited: str | None
    values: dict[str, float | None]


def quarter_metrics(facts: list[Fact]) -> QuarterMetrics | None:
    """Pull the current quarter's headline numbers (no dimensions, kind Q)."""
    q = [f for f in facts if f.context.kind == "Q" and not f.context.dims]
    if not q:
        return None
    by_concept: dict[str, Fact] = {}
    for f in q:
        by_concept.setdefault(f.concept, f)

    def num(*names: str) -> float | None:
        for n in names:
            f = by_concept.get(n)
            if f is not None and f.value_num is not None:
                return f.value_num
        return None

    def text(name: str) -> str | None:
        f = by_concept.get(name)
        return f.value_text if f is not None else None

    values = {col: num(*names) for col, names in METRICS.items()}

    # EBITDA = profit before exceptional items and tax + finance costs + D&A - other income.
    pbt_pre = num(*PBT_BEFORE_EXCEPTIONAL)
    if pbt_pre is None and values["pbt"] is not None:
        pbt_pre = values["pbt"] - (values["exceptional"] or 0.0)
    parts = (values["finance_costs"], values["depreciation"])
    values["ebitda"] = (
        pbt_pre + sum(p or 0.0 for p in parts) - (values["other_income"] or 0.0)
        if pbt_pre is not None and values["depreciation"] is not None else None
    )

    nature = (text("NatureOfReportStandaloneConsolidated") or "").lower()
    consolidated = True if nature.startswith("cons") else False if nature.startswith("stand") else None
    start = text("DateOfStartOfReportingPeriod")
    end = text("DateOfEndOfReportingPeriod")
    ctx = q[0].context
    return QuarterMetrics(
        period_start=_date(start) if start and len(start) >= 10 and start[4] == "-" else ctx.start,
        period_end=_date(end) if end and len(end) >= 10 and end[4] == "-" else ctx.end,
        consolidated=consolidated,
        audited=text("WhetherResultsAreAuditedOrUnaudited"),
        values=values,
    )
