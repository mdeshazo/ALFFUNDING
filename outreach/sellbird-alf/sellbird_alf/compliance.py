"""Mortgage compliance checks for ALF Funding email, with no model involved.

Sellbird's own gate already blocks spam phrases, merge tags, extra links,
dashes and exclamation marks. These rules add what a licensed loan officer
needs on top: no rates or amounts in email, no approval language, the right
terms, and only the current office number.
"""
from __future__ import annotations

import re

# A rate or amount in a cold email needs an APR and a Loan Estimate behind it.
# Keep them out of email entirely.
_RATE = re.compile(r"\d+(?:\.\d+)?\s?%|\bAPRs?\b|\bpercent\b|\bbasis points?\b|\bbps\b", re.I)
_AMOUNT = re.compile(r"\$\s?\d")

# Approval and guarantee language. Approval always depends on underwriting.
_APPROVAL = re.compile(
    r"\bpre[\s-]?approv\w*"
    r"|\bguarant\w*"
    r"|\byou(?:'re|\s+are)\s+(?:already\s+)?approved\b"
    r"|\byou(?:'ll|\s+will)?\s+(?:definitely\s+|easily\s+)?qualify\b"
    r"|\bno\s+credit\s+check\b"
    r"|\b(?:lowest|best|rock\s+bottom)\s+rates?\b",
    re.I,
)

_NURSING_HOME = re.compile(r"\bnursing\s+homes?\b", re.I)

# Retired or private numbers that must never reach a client.
RETIRED_NUMBERS = {
    "4803893038": "the old office line (480) 389-3038",
    "4802209270": "the retired Adaxa line (480) 220-9270",
    "9494185486": "the retired Adaxa line (949) 418-5486",
    "4802069290": "a mobile number",
}

FOOTER_PLACEHOLDERS = ("STREET ADDRESS",)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def problems(subject: str, body: str) -> list[str]:
    """Every compliance problem in one email, in plain words. Empty means clean."""
    text = f"{subject or ''}\n{body or ''}"
    found: list[str] = []
    if _RATE.search(text):
        found.append("it mentions a rate, APR or percentage; rates go on a Loan Estimate, not in email")
    if _AMOUNT.search(text):
        found.append("it names a dollar amount; keep loan amounts and values out of email")
    hit = _APPROVAL.search(text)
    if hit:
        found.append(f'it uses approval or guarantee language ("{hit.group(0)}"); say "subject to underwriting and appraisal" instead')
    if _NURSING_HOME.search(text):
        found.append('it says "nursing home"; say "assisted living facility" or "care home"')
    digits = _digits(text)
    for number, label in RETIRED_NUMBERS.items():
        if number in digits:
            found.append(f"it gives {label}; use (623) 401-3643")
    return found


def footer_placeholder(config) -> str:
    """The placeholder still sitting in the compliance footer, or ''."""
    compliance = getattr(config, "compliance", None)
    address = str(getattr(compliance, "postal_address", "") or "")
    for marker in FOOTER_PLACEHOLDERS:
        if marker in address:
            return marker
    return ""
