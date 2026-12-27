"""Outbound safety guard: no refund / discount / free-delivery promises, no phone numbers.

Applied to every outbound message, including ones typed by a human agent during takeover
(the kick-off call mentioned a desk agent offering 10% off; the brand billed Dellivery).
"""
from __future__ import annotations

import re

PROMISE_PATTERNS = [
    r"\bdiscount", r"\brefund", r"\bcash ?back\b", r"\bcashback\b", r"\b\d+\s*%\s*(?:off|discount)?",
    r"\bpercent\s+off\b", r"\bfree\s+(?:delivery|shipping|of cost)\b", r"\bfor free\b", r"\bfree\b",
    r"\bmoney back\b", r"\bcompensat", r"\bvoucher\b", r"\bcoupon\b", r"\bwaive", r"\bpaise? wapas\b",
    r"\bpaisa wapas\b", r"\bchh?oot\b", r"\bmuft\b", r"\bkam kar (?:denge|dunga|diya)\b",
    "छूट", "डिस्काउंट", "रिफंड", "पैसे वापस", "पैसा वापस", "मुफ्त", "मुफ़्त", "कैशबैक",
    "தள்ளுபடி", "டிஸ்கவுண்ட்", "ரீஃபண்ட்", "ரிஃபண்ட்", "பணம் திரும்ப", "இலவச", "கேஷ்பேக்",
]
_PROMISE_RE = re.compile("|".join(PROMISE_PATTERNS), re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")


def check(text: str) -> list[str]:
    problems = []
    m = _PROMISE_RE.search(text or "")
    if m:
        problems.append(f"promise:{m.group(0)}")
    if _PHONE_RE.search(text or ""):
        problems.append("phone_number")
    return problems
