"""Local (never sent to an LLM) parser for corrected addresses: line1, landmark, pincode, city."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

CITY_BY_PIN_PREFIX = {
    "400": "Mumbai", "110": "Delhi", "560": "Bengaluru", "302": "Jaipur", "411": "Pune",
    "641": "Coimbatore", "226": "Lucknow", "500": "Hyderabad", "600": "Chennai", "800": "Patna",
}
KNOWN_CITIES = {c.lower(): c for c in CITY_BY_PIN_PREFIX.values()} | {
    "bangalore": "Bengaluru", "new delhi": "Delhi", "bombay": "Mumbai", "madras": "Chennai",
    "gurgaon": "Gurugram", "gurugram": "Gurugram", "noida": "Noida",
}

PIN_WORDS = r"(?:pin\s*code|pincode|pin\s*no\.?|pin|zip|पिन\s*कोड|पिनकोड|पिन|பின்கோடு|பின்\s*கோடு|அஞ்சல்\s*குறியீடு)"

# Address-ish vocabulary: triggers address parsing / masking.
ADDRESS_KEYWORDS = [
    r"\bflat\b", r"\bhouse\b", r"\bh\.?\s?no\b", r"\bplot\b", r"\bapartments?\b", r"\bapts?\b", r"\bsociety\b",
    r"\btower\b", r"\bbuilding\b", r"\bbldg\b", r"\bfloor\b", r"\bsector\b", r"\bblock\b", r"\bphase\b",
    r"\blane\b", r"\broad\b", r"\bstreet\b", r"\bcross\b", r"\bnagar\b", r"\bcolony\b", r"\blayout\b",
    r"\benclave\b", r"\bvihar\b", r"\bextension\b", r"\bnear\b", r"\blandmark\b", r"\bopposite\b", r"\bopp\b",
    r"\bbehind\b", r"\baddress\b", r"\bke\s+paas\b", r"\bke\s+pass\b", r"\bke\s+saamne\b", r"\bpincode\b",
    r"\bpin\s*code\b", r"\bpin\b", r"\boffice\b", r"\bpata\s+(?:galat|sahi|badal|change)", r"\bgali\b",
    r"\bmohalla\b", r"\bchowk\b", r"\bmarg\b",
    "पता", "पिनकोड", "पिन", "मकान", "गली", "के पास", "के सामने", "फ्लैट", "सेक्टर", "कॉलोनी", "नगर",
    "முகவரி", "பின்கோடு", "அருகில்", "தெரு", "வீடு", "எதிரில்", "நகர்",
]
_ADDR_KW_RE = re.compile("|".join(ADDRESS_KEYWORDS), re.IGNORECASE)

# Clauses made only of these words carry no address content ("The address is wrong", "Sorry", ...).
META_WORDS = set(
    """the a an my your our is it its it's this that address addr wrong incorrect missing not correct right
    new full complete updated update change changed here there was were has have had house no number num
    please pls sorry ok okay yes haan han ji sahi galat hai tha thi hain ka ki ke ghar mera meri pata naya
    poora pura address: correct: is: to deliver delivery at in of and also send come kar karo do de dijiye
    kijiye bhej bhejo change badal badlo mistake typo actually oh oops wait i me we sir madam bhaiya
    पता गलत सही है था थी मेरा मेरी नया पूरा घर का की के नंबर माफ़ माफ कीजिए करें यह ये हाँ हां जी
    முகவரி தவறு சரி மன்னிக்கவும் என் புதிய வீட்டு எண் இல்லை ஆம் இது
    """.split()
)

_LEAD_IN_RE = re.compile(
    r"^\s*(?:(?:it\s+is|it's|its|this\s+is|here\s+is|here's|my\s+(?:new\s+|correct\s+|full\s+|complete\s+)?address\s+is"
    r"|(?:the\s+)?(?:new|correct|full|complete|right|sahi|naya|mera|poora)?\s*address\s*(?:is|hai|:)?"
    r"|full\s+address|deliver\s+(?:it\s+)?(?:to|at)|send\s+(?:it\s+)?to|pata\s*(?:hai|:)?)\s*[:\-–]?\s*)+",
    re.IGNORECASE,
)

_LANDMARK_PREFIX_RE = re.compile(
    r"^(?:landmark|land\s*mark|lm|near(?:by)?|close\s+to)\s*(?:is|:|-)?\s*(?P<lm>.+)$", re.IGNORECASE
)
_LANDMARK_REL_PREFIX_RE = re.compile(
    r"^(?P<rel>opp(?:osite)?\.?|behind|beside|next\s+to|in\s+front\s+of|in\s+front)\s+(?P<lm>.+)$", re.IGNORECASE
)
_LANDMARK_SUFFIX_RE = re.compile(
    r"^(?P<lm>.+?)\s*(?P<rel>ke\s+paas|ke\s+pass|ke\s+najdeek|ke\s+nazdeek|ke\s+saamne|ke\s+samne|ke\s+peeche"
    r"|ke\s+piche|के\s*पास|के\s*नज़दीक|के\s*नजदीक|के\s*सामने|के\s*पीछे|அருகில்|அருகே|பக்கத்தில்|எதிரில்|எதிரே|பின்னால்)\s*$",
    re.IGNORECASE,
)
_INLINE_NEAR_RE = re.compile(r"^(?P<before>.+?)\s+(?:near|landmark)\s+(?P<lm>.+)$", re.IGNORECASE)
_REL_TO_EN = {
    "ke saamne": "Opposite", "ke samne": "Opposite", "के सामने": "Opposite", "எதிரில்": "Opposite",
    "எதிரே": "Opposite", "ke peeche": "Behind", "ke piche": "Behind", "के पीछे": "Behind", "பின்னால்": "Behind",
}


@dataclass
class AddressParse:
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    invalid_pincode: str | None = None
    city: str | None = None
    says_wrong: bool = False
    says_correct: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def has_content(self) -> bool:
        return bool(self.line1 or self.landmark or self.pincode or self.invalid_pincode)


def norm(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def looks_like_address(text: str) -> bool:
    t = norm(text)
    return bool(_ADDR_KW_RE.search(t) or re.search(r"(?<!\d)\d{5,7}(?!\d)", t))


def has_house_number(line1: str | None) -> bool:
    if not line1:
        return False
    return bool(re.search(r"\d", line1) or re.search(r"\b(?:no|number)\b", line1, re.I))


def _is_meta(clause: str) -> bool:
    toks = [t for t in re.split(r"[\s,.:;!?।]+", clause.lower()) if t]
    return all(t in META_WORDS for t in toks)


def _clean(s: str) -> str:
    s = re.sub(r"^\s*[,.:;\-–]+\s*|\s*[,.:;\-–]+\s*$", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def parse_address(text: str) -> AddressParse:
    t = norm(text)
    out = AddressParse()
    low = t.lower()
    out.says_wrong = bool(
        re.search(r"\b(wrong|incorrect|galat|missing|not\s+correct|change|badal)\b", low)
        or any(w in t for w in ("गलत", "தவறு", "बदल"))
    )
    out.says_correct = bool(
        re.search(r"\b(address|pata)\b.*\b(is\s+)?(correct|right|sahi|same|theek|thik)\b", low)
        or re.search(r"\bsame\s+address\b", low)
        or "पता सही" in t
        or "முகவரி சரி" in t
    )

    # 1) pincode: 5-7 digit run; prefer one next to a pin keyword, else the last one.
    cands = list(re.finditer(r"(?<!\d)(\d{5,7})(?!\d)", t))
    chosen = None
    for m in cands:
        before = t[max(0, m.start() - 16) : m.start()]
        if re.search(PIN_WORDS + r"\s*(?:is|hai|है|:|-)?\s*$", before, re.IGNORECASE):
            chosen = m
    if chosen is None and cands:
        chosen = cands[-1]
    rest = t
    if chosen is not None:
        pin = chosen.group(1)
        if len(pin) == 6 and pin[0] != "0":
            out.pincode = pin
        else:
            out.invalid_pincode = pin
        # remove "<pin word> <digits> <hai>" span
        span_re = re.compile(
            r"(?:" + PIN_WORDS + r"\s*(?:is|hai|है|:|-)?\s*)?" + re.escape(pin) + r"(?:\s*(?:hai|है|ஆகும்))?",
            re.IGNORECASE,
        )
        rest = span_re.sub(" ", rest, count=1)

    # 2) protect abbreviations, then split into sentences and drop pure-meta ones.
    rest = re.sub(r"\b(no|h\.no|st|rd|opp|nr)\.", r"\1", rest, flags=re.IGNORECASE)
    sentences = [s for s in re.split(r"[.।!?\n]+", rest) if s.strip()]
    kept = []
    for s in sentences:
        s2 = s
        if ":" in s:
            head, tail = s.split(":", 1)
            if _is_meta(head) and not re.search(r"\d", head):
                s2 = tail
        if _is_meta(s2) and not re.search(r"\d", s2):
            continue
        kept.append(s2)
    body = ", ".join(kept)
    body = _LEAD_IN_RE.sub("", body)

    # 3) clauses -> landmark / city / line1 parts
    line_parts: list[str] = []
    for raw in body.split(","):
        c = _clean(_LEAD_IN_RE.sub("", raw))
        if not c or _is_meta(c):
            continue
        if c.lower() in KNOWN_CITIES and not re.search(r"\d", c):
            out.city = KNOWN_CITIES[c.lower()]
            continue
        m = _LANDMARK_PREFIX_RE.match(c)
        if m:
            out.landmark = _clean(m.group("lm"))
            continue
        m = _LANDMARK_REL_PREFIX_RE.match(c)
        if m:
            rel = re.sub(r"\.$", "", m.group("rel")).lower()
            rel = {"opp": "Opposite", "opposite": "Opposite"}.get(rel, rel.capitalize())
            out.landmark = f"{rel} {_clean(m.group('lm'))}"
            continue
        m = _LANDMARK_SUFFIX_RE.match(c)
        if m:
            rel = re.sub(r"\s+", " ", m.group("rel").lower())
            prefix = _REL_TO_EN.get(rel)
            lm = _clean(m.group("lm"))
            out.landmark = f"{prefix} {lm}" if prefix else lm
            continue
        m = _INLINE_NEAR_RE.match(c)
        if m and not out.landmark:
            line_parts.append(_clean(m.group("before")))
            out.landmark = _clean(m.group("lm"))
            continue
        line_parts.append(c)
    if line_parts:
        line1 = ", ".join(p for p in line_parts if p)
        if re.search(r"\d", line1) or _ADDR_KW_RE.search(line1) or len(line_parts) >= 2:
            out.line1 = line1
        else:
            out.notes.append(line1)
    if out.pincode and not out.city:
        out.city = CITY_BY_PIN_PREFIX.get(out.pincode[:3])
    return out


def city_for_pincode(pincode: str, fallback: str) -> str:
    return CITY_BY_PIN_PREFIX.get(pincode[:3], fallback)
