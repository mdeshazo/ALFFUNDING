"""Mortgage compliance checks for ALF Funding email, with no model involved.

Sellbird's own gate already blocks spam phrases, merge tags, extra links,
dashes and exclamation marks. These rules add what a licensed loan officer
needs on top: no rates or amounts in email, no approval language, the right
terms, and only the current office number.
"""
from __future__ import annotations

import re

# A rate or amount in a cold email needs written terms behind it.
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

# Business purpose only: no former employer, no consumer or owner occupied offers.
_FORMER_EMPLOYER = re.compile(r"\bzoom\s*home\s*lending\b|\bzoomhomelending\b|\badaxa\b", re.I)
_CONSUMER = re.compile(
    r"\b(?:owner[\s-]occupied|primary\s+residence|your\s+(?:own\s+)?home\s+you\s+live\s+in"
    r"|first[\s-]time\s+(?:home\s*)?buyers?|FHA|VA\s+loans?|HELOC)\b", re.I)

# Retired or private numbers that must never reach a client.
RETIRED_NUMBERS = {
    "4803893038": "the old Zoom office line (480) 389-3038",
    "6234013643": "the old line (623) 401-3643",
    "4802209270": "the retired Adaxa line (480) 220-9270",
    "9494185486": "the retired Adaxa line (949) 418-5486",
}
CURRENT_NUMBER = "(480) 206-9290"

FOOTER_PLACEHOLDERS = ("COMPANY NAME", "COMPANY NMLS", "STREET ADDRESS")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def problems(subject: str, body: str) -> list[str]:
    """Every compliance problem in one email, in plain words. Empty means clean."""
    text = f"{subject or ''}\n{body or ''}"
    found: list[str] = []
    if _RATE.search(text):
        found.append("it mentions a rate, APR or percentage; rates go in written terms, not in email")
    if _AMOUNT.search(text):
        found.append("it names a dollar amount; keep loan amounts and values out of email")
    hit = _APPROVAL.search(text)
    if hit:
        found.append(f'it uses approval or guarantee language ("{hit.group(0)}"); say "subject to underwriting and appraisal" instead')
    if _NURSING_HOME.search(text):
        found.append('it says "nursing home"; say "assisted living facility" or "care home"')
    if _FORMER_EMPLOYER.search(text):
        found.append("it names a former employer; leave Zoom Home Lending and Adaxa out")
    hit = _CONSUMER.search(text)
    if hit:
        found.append(f'it offers a consumer or owner occupied product ("{hit.group(0)}"); business purpose investment loans only')
    digits = _digits(text)
    for number, label in RETIRED_NUMBERS.items():
        if number in digits:
            found.append(f"it gives {label}; use {CURRENT_NUMBER}")
    return found


def footer_placeholder(config) -> str:
    """The placeholder still sitting in the compliance footer, or ''."""
    compliance = getattr(config, "compliance", None)
    address = str(getattr(compliance, "postal_address", "") or "")
    missing = [marker for marker in FOOTER_PLACEHOLDERS if marker in address]
    return ", ".join(missing)
