"""PII masking for anything that leaves our process towards an LLM.

Policy (Legal: no phone numbers or addresses in third-party AI logs):
1. Phone numbers, e-mails, UPI ids -> [PHONE] / [EMAIL] / [UPI].
2. Known PII from the NDR (customer name tokens, address line tokens) -> [NAME] / [ADDR].
3. If the message looks like an address, every clause is reduced to an allowlist: only known
   function/marker words survive ("near", "ke paas", "pincode", "அருகில்"...); every other span
   becomes [A1], [A2]... and 5-7 digit runs become [PIN1].
4. Any remaining run of 3+ digits -> [NUM1]... (1-2 digit numbers survive: dates, times, "2 din").
5. A final leak check refuses to release text that still contains 3+ digit runs or known PII.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.agent.address import looks_like_address, norm

_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_UPI_RE = re.compile(r"\b[\w.-]{2,}@[a-z]{2,}\b", re.IGNORECASE)
_DIGITS3_RE = re.compile(r"(?<!\d)\d{3,}(?!\d)")
_PIN_RE = re.compile(r"(?<!\d)\d{5,7}(?!\d)")

# Words allowed to pass through inside address-like messages.
KEEP_WORDS = set(
    """the a an my your is it its it's this that address wrong incorrect missing not correct right new full
    complete house no number please sorry ok okay yes no haan han ji sahi galat hai tha thi ka ki ke ghar
    mera meri pata naya pura poora near nearby landmark opposite opp behind beside next to front of in at
    pin pincode code is: and also deliver delivery send come tomorrow today day after morning afternoon evening
    kal parso aaj subah dopahar shaam paas pass saamne samne peeche se mein ko de do karo kijiye dijiye bhej
    bhejo aa jao aaiye just call before coming same change changed update i me we you sir bhaiya it's flat
    plot sector lane road street cross nagar colony apartment apartments floor block tower building society
    city office
    पता गलत सही है था मेरा मेरी नया पूरा घर का की के नंबर माफ़ माफ कीजिए पास सामने पीछे पिनकोड पिन कल परसों
    आज सुबह दोपहर शाम भेज दीजिए आइए मकान गली
    முகவரி தவறு சரி மன்னிக்கவும் என் புதிய வீட்டு எண் அருகில் எதிரில் பின்கோடு நாளை மறுநாள் காலை மதியம் மாலை
    அனுப்புங்கள் வாருங்கள் ஆம்
    """.lower().split()
)
_TOKEN_RE = re.compile(r"\[[A-Z]+\d*\]|[\w\u0900-\u097F\u0B80-\u0BFF'/-]+|[^\w\s]", re.UNICODE)


@dataclass
class Masked:
    text: str
    spans: dict[str, str] = field(default_factory=dict)  # placeholder -> original
    address_like: bool = False
    safe: bool = True


def _pii_tokens(name: str | None, line1: str | None) -> list[str]:
    toks: list[str] = []
    if name:
        toks += [t for t in re.split(r"\s+", name.strip()) if len(t) >= 3]
        if name.strip():
            toks.append(name.strip())
    if line1:
        toks.append(line1.strip())
        toks += [t for t in re.split(r"[\s,]+", line1) if len(t) >= 4 and not t.isdigit()]
    return sorted(set(toks), key=len, reverse=True)


def mask(text: str, customer_name: str | None = None, address_line1: str | None = None) -> Masked:
    t = norm(text)
    spans: dict[str, str] = {}
    counters = {"A": 0, "PIN": 0, "NUM": 0}

    def ph(kind: str, original: str) -> str:
        counters[kind] += 1
        key = f"[{kind}{counters[kind]}]"
        spans[key] = original
        return key

    t = _EMAIL_RE.sub("[EMAIL]", t)
    t = _UPI_RE.sub("[UPI]", t)
    t = _PHONE_RE.sub("[PHONE]", t)
    for tok in _pii_tokens(customer_name, address_line1):
        label = "[NAME]" if customer_name and tok in (customer_name or "") else "[ADDR]"
        t = re.sub(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", label, t, flags=re.IGNORECASE)

    address_like = looks_like_address(t)
    if address_like:
        out_parts: list[str] = []
        for piece in re.split(r"([,.;।\n:])", t):
            if piece in {",", ".", ";", "।", "\n", ":"}:
                out_parts.append(piece + " ")
                continue
            toks = _TOKEN_RE.findall(piece)
            buf: list[str] = []
            run: list[str] = []

            def flush():
                if run:
                    original = " ".join(run)
                    kind = "PIN" if len(run) == 1 and _PIN_RE.fullmatch(run[0]) else "A"
                    buf.append(ph(kind, original))
                    run.clear()

            for tok in toks:
                low = tok.lower()
                if (tok.startswith("[") and tok.endswith("]")) or low in KEEP_WORDS or re.fullmatch(r"[^\w]", tok):
                    flush()
                    buf.append(tok)
                else:
                    run.append(tok)
            flush()
            out_parts.append(" ".join(buf))
        t = "".join(out_parts)
        t = re.sub(r"\[\s*([A-Z]+\d+)\s*\]", r"[\1]", t)

    t = _DIGITS3_RE.sub(lambda m: ph("NUM", m.group(0)), t)
    t = re.sub(r"\s+", " ", t).strip()
    safe = not _DIGITS3_RE.search(t) and not _PHONE_RE.search(t)
    for tok in _pii_tokens(customer_name, address_line1):
        if re.search(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", t, flags=re.IGNORECASE):
            safe = False
    return Masked(t, spans, address_like, safe)
