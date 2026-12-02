"""Rules that turn a filing or a headline into catalyst types.

A type is emitted only when a form, an 8-K item code, or a verbatim phrase
supports it. Ambiguous filings (a bare 8-K item 7.01, a 10-K, a shelf whose
body merely discusses securities the company *might* issue) produce nothing.

Speculation language is judged only on headlines. Filing boilerplate says
"may" constantly; that does not make an accepted 8-K a rumor.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

_SHELF = {"S-3", "F-3", "S-3ASR", "F-3ASR", "S-3D", "F-3D", "S-3MEF", "F-3MEF"}
_REGISTRATION = {"S-1", "F-1", "S-1MEF", "F-1MEF"}
_S8 = {"S-8"}
_EFFECT = {"EFFECT"}
_FORM25 = {"25", "25-NSE"}
_MERGER_REG = {"S-4", "F-4", "DEFM14A"}
_TAKEDOWN = {"424B5"}
_FINAL = {"424B4"}
_RESALE = {"424B7"}
_SUPPLEMENT = {"424B1", "424B2", "424B3"}
_POS = {"POS AM", "POSASR", "POS ASR", "POS EX"}
_TEXT_FORMS = {"8-K"} | _POS | _TAKEDOWN | _FINAL | _RESALE | _SUPPLEMENT

# Item codes whose meaning is fixed by Regulation S-K. The item is the evidence.
_ITEM_TYPES = {
    "2.01": "ma",
    "2.02": "earnings",
    "2.03": "dilution.financial_obligation",
    "3.01": "delisting",
    "3.02": "offering.unregistered",
    "5.02": "management_change",
}

_OFFERING_TEXT = (
    ("offering.atm", re.compile(
        r"at[\s-]the[\s-]market|\batm (?:offering|program|facility)\b", re.I)),
    ("offering.registered_direct", re.compile(r"registered direct", re.I)),
    ("offering.underwritten", re.compile(
        r"underwritten (?:public )?offering|underwriting agreement|"
        r"firm commitment underwriting", re.I)),
    ("offering.pipe", re.compile(
        r"\bPIPE\b|private investment in public equity", re.I)),
    ("offering.private_placement", re.compile(r"private placement", re.I)),
)

_WARRANT = re.compile(
    r"warrants?\s+to\s+purchase|pre-funded\s+warrants?|"
    r"common\s+stock\s+(?:purchase\s+)?warrants?|purchase\s+warrants?|"
    r"issued\s+(?:and\s+sold\s+)?(?:pre-funded\s+)?warrants?|"
    r"exercise\s+price\s+of\s+the\s+warrants?|warrants?\s+exercisable",
    re.I)
_CONVERTIBLE = re.compile(
    r"convertible\s+(?:senior\s+)?(?:notes?|debentures?|preferred)|"
    r"conversion\s+price", re.I)
_AUTHORIZED = re.compile(
    r"increase\s+(?:the\s+)?(?:number\s+of\s+)?authorized|"
    r"increase\s+in\s+(?:the\s+)?(?:number\s+of\s+)?authorized\s+shares|"
    r"authorized\s+(?:number\s+of\s+)?shares\s+of\s+common\s+stock\s+"
    r"(?:from|be\s+increased|to)",
    re.I)
_REVERSE = re.compile(r"reverse\s+(?:stock|share)\s+split|\breverse\s+split\b", re.I)
_FDA_FILING = re.compile(
    r"\bFDA\b.{0,48}\b(?:approv|clear|grant|accept|reject|refus)|"
    r"\b(?:approv|clear|grant|received).{0,48}\bFDA\b|"
    r"complete response letter|\bPDUFA\b|"
    r"Food and Drug Administration.{0,48}\b(?:approv|clear|grant|accept)",
    re.I | re.S)
_FDA_NEWS = re.compile(
    r"\bFDA\b|Food and Drug Administration|complete response letter|\bPDUFA\b",
    re.I)
_MA_TEXT = re.compile(
    r"agreement and plan of merger|merger agreement|\bto acquire\b|"
    r"\bacquisition of\b|definitive agreement to (?:acquire|merge)",
    re.I)
_EARNINGS_NEWS = re.compile(
    r"\bearnings\b|quarterly results|financial results|"
    r"reports?\s+(?:q[1-4]|first|second|third|fourth)\s+quarter",
    re.I)
_DELIST_NEWS = re.compile(
    r"\bdelisting\b|form\s*25|nasdaq.{0,40}deficiency|"
    r"failure to (?:regain )?compliance",
    re.I)
_HALT_NEWS = re.compile(
    r"trading halt|\bhalted\b|shares?\s+(?:were|was|is|are)\s+halted", re.I)
_RESUME_NEWS = re.compile(
    r"trading resumed|resumption of trading|resumed trading", re.I)
_OFFERING_GENERIC = re.compile(
    r"\boffering\b|shelf registration|prospectus supplement", re.I)

# Headline hedges. "may" is ignored when it is a calendar month ("May 15").
_HEDGES = (
    ("reportedly", re.compile(r"\breportedly\b", re.I)),
    ("considering", re.compile(r"\bconsidering\b", re.I)),
    ("exploring", re.compile(r"\bexploring\b", re.I)),
    ("sources say", re.compile(r"\bsources?\s+say\b", re.I)),
    ("according to sources", re.compile(r"\baccording to sources\b", re.I)),
    ("people familiar", re.compile(r"\bpeople familiar\b", re.I)),
    ("in talks", re.compile(r"\bin talks\b", re.I)),
    ("rumor", re.compile(r"\brumou?r(?:ed)?\b", re.I)),
    ("mulling", re.compile(r"\bmulling\b", re.I)),
    ("weighing", re.compile(r"\bweighing\b", re.I)),
    ("eyeing", re.compile(r"\beyeing\b", re.I)),
    ("said to", re.compile(r"\bsaid to\b", re.I)),
    ("might", re.compile(r"\bmight\b", re.I)),
    ("could", re.compile(r"\bcould\b", re.I)),
    ("may", re.compile(r"\bmay\b", re.I)),
)
_MAY_DATE = re.compile(
    r"\bmay\s+\d{1,2}\b|\bmay\s+(?:19|20)\d{2}\b|\b\d{1,2}\s+may\b", re.I)
_MODAL = {"may", "might", "could"}

_WIRES = (
    "business wire", "businesswire", "pr newswire", "prnewswire",
    "globe newswire", "globenewswire", "accesswire", "access newswire",
    "newsfile", "cision",
)

_TAG = re.compile(
    r"(?is)<(script|style)[^>]*>.*?</\1>|<[^>]+>")


@dataclass(frozen=True)
class Detection:
    """One rule hit. Evidence and structured details are source-derived."""

    type: str
    evidence: str
    rule: str
    details: dict = field(default_factory=dict)

    @property
    def family(self) -> str:
        return family_of(self.type)


def family_of(catalyst_type: str) -> str:
    if catalyst_type.startswith("offering"):
        return "offering"
    if catalyst_type.startswith("dilution"):
        return "dilution"
    return catalyst_type


def base_form(form: str) -> str:
    """``8-K/A`` -> ``8-K``. The original form is still stored on the catalyst."""
    text = " ".join((form or "").upper().split())
    if text.endswith("/A"):
        text = text[:-2].strip()
    return text


def parse_items(raw: str | None) -> tuple[str, ...]:
    found = re.findall(r"\d+\.\d+", "" if raw is None else str(raw))
    out: list[str] = []
    for item in found:
        if item not in out:
            out.append(item)
    return tuple(out)


def visible_text(raw: str, *, limit: int = 120_000) -> str:
    """Strip tags and collapse whitespace. Classification reads the prefix only."""
    text = html.unescape(_TAG.sub(" ", raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def needs_text(form: str) -> bool:
    """True when the form's subtype depends on the document, not the form code."""
    base = base_form(form)
    return base == "4" or base in _TEXT_FORMS or base.startswith("424B")


def _form4_purchase_detection(raw_xml: str) -> Detection | None:
    """Detect only priced, direct, non-derivative Form 4 code-P purchases."""
    try:
        root = ET.fromstring(raw_xml)
    except (ET.ParseError, TypeError, ValueError):
        return None

    def local_name(node):
        return node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""

    def child_value(node, parent_name):
        for parent in node.iter():
            if local_name(parent) == parent_name:
                if parent.text and parent.text.strip():
                    return parent.text.strip()
                for child in parent.iter():
                    if local_name(child) == "value" and child.text:
                        return child.text.strip()
        return ""

    owners = []
    for node in root.iter():
        if local_name(node) == "rptOwnerName" and node.text:
            owners.append(node.text.strip())

    purchases = []
    transactions = []
    for transaction in root.iter():
        if local_name(transaction) != "nonDerivativeTransaction":
            continue
        code = child_value(transaction, "transactionCode")
        ownership = child_value(transaction, "directOrIndirectOwnership")
        if code != "P" or ownership != "D":
            continue
        raw_shares = child_value(transaction, "transactionShares")
        raw_price = child_value(transaction, "transactionPricePerShare")
        trade_date = child_value(transaction, "transactionDate")
        try:
            shares = float(raw_shares)
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if shares <= 0 or price <= 0:
            continue
        transactions.append({
            "transaction_code": "P", "ownership": "direct",
            "trade_date": trade_date, "shares": shares, "price": price,
        })
        purchases.append("%s shares at $%.4f on %s (direct)"
                         % (shares, price, trade_date or "date unavailable"))

    if not purchases:
        return None
    owner_names = list(dict.fromkeys(owners))
    owner_text = ", ".join(owner_names) if owner_names else "owner not stated"
    evidence = ("Form 4 transaction code P (open-market or private purchase); "
                "reporting owner: %s; %s"
                % (owner_text, "; ".join(purchases)))
    return Detection(
        "insider.open_market_purchase", evidence,
        "form4:non_derivative_code_P_direct",
        details={"owner_names": owner_names, "transactions": transactions,
                 "purchase_type": "open_market_or_private"},
    )


def classify_filing(form: str, items: str | None,
                    text: str | None) -> list[Detection]:
    """Detections supported by this filing. Empty when nothing is supported."""
    original = " ".join((form or "").split())
    base = base_form(original)
    detections: list[Detection] = []

    form_type = _form_type(base)
    if form_type:
        detections.append(Detection(form_type, f"form={original}", f"form:{base}"))
    if base == "4" and text:
        purchase = _form4_purchase_detection(text)
        if purchase is not None:
            detections.append(purchase)

    for item in parse_items(items):
        mapped = _ITEM_TYPES.get(item)
        if mapped:
            detections.append(Detection(
                mapped, f"form={original} item={item}", f"item:{item}"))

    if (base in _TEXT_FORMS or base.startswith("424B")) and text and text.strip():
        _apply_filing_text(detections, base, text)
    return _unique(detections)


def classify_headline(title: str, summary: str) -> list[Detection]:
    """Detections supported by a headline and its summary. Empty if neither matches."""
    text = f"{title or ''}\n{summary or ''}".strip()
    if not text:
        return []
    found: list[Detection] = []
    offering = _first_offering(text)
    if offering is not None:
        found.append(offering)
    else:
        match = _OFFERING_GENERIC.search(text)
        if match:
            found.append(Detection("offering", _snip(text, match), "text:offering"))
    _add_phrase(found, text, _WARRANT, "dilution.warrant")
    _add_phrase(found, text, _CONVERTIBLE, "dilution.convertible")
    _add_phrase(found, text, _AUTHORIZED, "dilution.share_authorization")
    _add_phrase(found, text, _REVERSE, "reverse_split")
    _add_phrase(found, text, _FDA_NEWS, "fda")
    _add_phrase(found, text, _EARNINGS_NEWS, "earnings")
    _add_phrase(found, text, _MA_TEXT, "ma")
    _add_phrase(found, text, _DELIST_NEWS, "delisting")
    _add_phrase(found, text, _HALT_NEWS, "halt")
    _add_phrase(found, text, _RESUME_NEWS, "resumption")
    return _unique(found)


def speculation_reason(text: str) -> str | None:
    """The hedge phrase in a headline, or None.

    ``May 15`` and ``May 2024`` are dates, not the modal verb. Other hedges
    still count when a date is also present.
    """
    if not text or not text.strip():
        return None
    scrubbed = _MAY_DATE.sub(" ", text)
    for label, pattern in _HEDGES:
        target = scrubbed if label in _MODAL else text
        match = pattern.search(target)
        if match:
            return match.group(0).lower()
    return None


def is_company_release(publisher: str | None) -> bool:
    """True for a company wire the platform treats as a primary source."""
    text = (publisher or "").lower()
    return any(wire in text for wire in _WIRES)


def _form_type(base: str) -> str | None:
    if base in _SHELF:
        return "offering.shelf"
    if base in _REGISTRATION:
        return "offering.registration"
    if base in _S8:
        return "dilution.s8"
    if base in _EFFECT:
        return "offering.effective"
    if base in _FORM25:
        return "delisting"
    if base in _MERGER_REG:
        return "ma"
    if base in _TAKEDOWN:
        return "offering.shelf_takedown"
    if base in _FINAL:
        return "offering.final_prospectus"
    if base in _RESALE:
        return "offering.resale"
    if base in _SUPPLEMENT:
        return "offering.prospectus_supplement"
    if base in _POS:
        return "offering.post_effective_amendment"
    return None


def _apply_filing_text(detections: list[Detection], base: str, text: str) -> None:
    offering = _first_offering(text)
    if offering is not None:
        detections[:] = [d for d in detections if not d.type.startswith("offering")]
        detections.append(offering)
    _add_phrase(detections, text, _WARRANT, "dilution.warrant")
    if _add_phrase(detections, text, _CONVERTIBLE, "dilution.convertible"):
        detections[:] = [d for d in detections
                         if d.type != "dilution.financial_obligation"]
    _add_phrase(detections, text, _AUTHORIZED, "dilution.share_authorization")
    _add_phrase(detections, text, _REVERSE, "reverse_split")
    if base == "8-K":
        _add_phrase(detections, text, _FDA_FILING, "fda")
        if not any(d.type == "ma" for d in detections):
            _add_phrase(detections, text, _MA_TEXT, "ma")


def _first_offering(text: str) -> Detection | None:
    for type_, pattern in _OFFERING_TEXT:
        match = pattern.search(text)
        if match:
            return Detection(type_, _snip(text, match), f"text:{type_}")
    return None


def _add_phrase(detections: list[Detection], text: str, pattern: re.Pattern,
                type_: str) -> bool:
    match = pattern.search(text)
    if not match:
        return False
    detections.append(Detection(type_, _snip(text, match), f"text:{type_}"))
    return True


def _snip(text: str, match: re.Match, window: int = 160) -> str:
    start = max(0, match.start() - window)
    end = min(len(text), match.end() + window)
    return " ".join(text[start:end].split())


def _unique(detections: list[Detection]) -> list[Detection]:
    seen: set[str] = set()
    out: list[Detection] = []
    for detection in detections:
        if detection.type in seen:
            continue
        seen.add(detection.type)
        out.append(detection)
    return out
