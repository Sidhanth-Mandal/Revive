"""Deterministic intent + slot extraction for en / hinglish / hi / ta.

Used (a) as the fast path for unambiguous messages (STOP, "yes" while confirming), (b) as the
fallback when the LLM is unavailable, and (c) to extract dates/slots that we then validate.
"""
from __future__ import annotations

import re
import unicodedata

from app.agent.address import looks_like_address, parse_address
from app.agent.lang import detect
from app.agent.nlu_types import Parsed


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "")
    t = t.replace("\u093c", "")  # drop nukta: फ़ -> फ
    t = t.replace("\u0901", "\u0902")  # chandrabindu -> anusvara: हाँ -> हां
    t = t.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", t).strip().lower()


def _any(patterns: list[str], t: str) -> bool:
    return any(re.search(p, t) for p in patterns)


OPT_OUT_EXACT = re.compile(r"^\W*(stop|stop all|unsubscribe|opt ?out|end|quit|स्टॉप|ஸ்டாப்)\W*$")
OPT_OUT = [
    r"\bunsubscribe\b", r"\bopt[\s-]?out\b",
    r"\bstop\s+(?:all\s+)?(?:messag|msg|text|send|sms|whatsapp|contact|spamm)",
    r"\b(?:don'?t|do not|never)\s+(?:message|msg|text|contact|whatsapp)\b",
    r"\bno more (?:messages|msgs|texts)\b",
    r"(?:message|messages|msg|msgs|sms|bhejna|bhejne|whatsapp)\s*(?:mat|band|bnd)\b",
    r"\b(?:mat|band)\s+(?:bhejo|bhejna|bhejiye)\b",
    r"^\W*stop\b(?!.*\b(?:wasting|it|this|that)\b)",
    "मैसेज मत", "मेसेज मत", "संदेश मत", "मैसेज बंद", "मेसेज बंद", "संदेश बंद", "मैसेज न भेज", "संदेश न भेज",
    "செய்தி அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்ப வேண்டாம்", "மெசேஜ் வேண்டாம்", "செய்தி வேண்டாம்",
    "மெசேஜ் அனுப்பாதீர்கள்", "செய்தி அனுப்பாதீர்கள்",
]
ABUSE = [
    r"\bidiots?\b", r"\bstupid\b", r"\buseless\b", r"\bnonsense\b", r"\brubbish\b", r"\bworst\b",
    r"\bgo to hell\b", r"\bdamn\b", r"\bbloody\b", r"\bshut up\b", r"\bfools?\b", r"\bmorons?\b",
    r"\bpathetic\b", r"\bget lost\b", r"\bbastards?\b", r"\bf+u+c+k", r"\bf\*+k", r"\bwtf\b", r"\bshit\b",
    r"\bcrap\b", r"wasting my time", r"\bpagal\b", r"\bbe+ka+r\b", r"\bbakwa+s\b", r"\bdima+g mat\b",
    r"\bullu\b", r"\bgadh[ae]\b", r"\bkamin[ae]\b", r"\bkameen", r"\bharami\b", r"\bsaa?l[ae]\b",
    r"\bchutiy", r"\bbsdk\b", r"\bpareshan mat\b", r"\btang mat\b", r"\bfaltu\b",
    "पागल", "बेकार", "बकवास", "परेशान मत", "दिमाग मत", "उल्लू", "गधे", "कमीने", "हरामी", "साले", "बेवकूफ",
    "फालतू", "தொல்லை", "பயனற்ற", "முட்டாள்", "கேவலம்", "லூசு", "போடா", "தொந்தரவு", "மோசமான",
]
DISCOUNT = [
    r"\bdiscount", r"\brefund", r"\bcash ?back\b", r"\d+\s*%", r"\bpercent\b", r"\b% off\b", r"\bcoupon",
    r"\bfree delivery\b", r"\bfor free\b", r"\bfree me\b", r"\b(?:delivery|shipping) (?:is |should be |be )?free\b",
    r"\bfree of (?:cost|charge)\b", r"\bmuft\b", r"\bkam kar", r"\bprice kam\b", r"\bsasta\b",
    r"\bchh?o+t\b", r"\bchh?u+t\b", r"\bpaise? wapas\b", r"\bpaisa wapas\b", r"\bmoney back\b",
    r"\bcompensat", r"\bkuch kam\b", r"\boffer do\b",
    "छूट", "छुट", "डिस्काउंट", "रिफंड", "पैसे वापस", "पैसा वापस", "कम करो", "कम कीजिए", "मुफ्त",
    "தள்ளுபடி", "டிஸ்கவுண்ட்", "ரீஃபண்ட்", "ரிஃபண்ட்", "பணம் திரும்ப", "இலவச", "குறைத்து",
]
NOT_ORDERED = [
    r"\bnever ordered\b", r"\bdid ?n[o']?t order", r"\bdid not order", r"\bnot ordered\b", r"\bhave ?n[o']?t ordered",
    r"\bnot my order\b", r"\bno order\b", r"\bwrong (?:person|parcel)\b", r"\border (?:hi )?nahi? kiya",
    r"\border (?:hi )?nahin kiya", r"\bmaine (?:kuch )?order nahi", r"\bmaine nahi mang", r"\bnahi mangaya",
    "ऑर्डर नहीं किया", "आर्डर नहीं किया", "ऑर्डर ही नहीं", "मंगाया नहीं", "नहीं मंगाया", "मैंने नहीं मंगवाया",
    "ஆர்டர் செய்யவில்லை", "ஆர்டர் பண்ணல", "ஆர்டர் பண்ணவில்லை", "நான் ஆர்டர் செய்யல",
]
DONT_WANT = [
    r"\bdon'?t want\b", r"\bdo not want\b", r"\bno longer (?:want|need)", r"\bnot interested\b", r"\bnot needed\b",
    r"\bdon'?t need\b", r"\bcancel\b", r"\breturn (?:it|this|the order)\b", r"\bsend it back\b",
    r"\btake it back\b", r"\bna?h?i?n? chahiye\b", r"\bnhi chahiye\b", r"\bnai chahiye\b", r"\bwapa?s le ja",
    r"\bwapa?s bhej", r"\bbhej (?:do |dijiye )?wapa?s\b", r"\bwapa?s (?:kar|karo|kardo|le lo)\b", r"\bvapas le ja",
    r"\bcancel kar", r"\bnahi lena\b", r"\bnahi lunga\b", r"\bnahi chaiye\b",
    "नहीं चाहिए", "नही चाहिए", "वापस ले जा", "वापस भेज", "रद्द", "कैंसल", "नहीं लेना",
    "வேண்டாம்", "திருப்பி அனுப்ப", "ரத்து", "கேன்சல்", "திருப்பி எடுத்து",
]
PAY_ONLINE = [
    r"\bonline\b", r"\bupi\b", r"\bg ?pay\b", r"\bgoogle pay\b", r"\bphone ?pe\b", r"\bpaytm\b",
    r"\bpayment link\b", r"\bpay link\b", r"\blink (?:bhej|send|do|de)", r"\bsend (?:me )?(?:a |the )?link\b",
    r"\bpay now\b", r"\bprepaid\b", r"\bpre-paid\b", r"\bcard\b", r"\bnet ?banking\b", r"\bqr\b",
    "ऑनलाइन", "आनलाइन", "यूपीआई", "लिंक", "पेमेंट लिंक", "ஆன்லைன", "யுபிஐ", "லிங்க்", "இணைப்பு அனுப்ப",
    "ஜிபே", "போன்பே",
]
PAY_CASH = [r"\bcash (?:ready|rakh|hoga|milega|de dunga|de denge)", r"\bwill pay cash\b", r"\bcash on delivery\b",
            r"\bcash de", "नकद दे", "कैश दे", "பணம் தயார்", "கேஷ் தர"]
WANTS_HUMAN = [
    r"\btalk to (?:a |an )?(?:real |actual )?(?:human|person|agent|someone|executive|customer care|manager)",
    r"\b(?:speak|connect) (?:to|with) (?:a |an )?(?:real |actual )?(?:human|person|agent|someone|executive)",
    r"\bcall me\b", r"\bcall (?:karo|kar do|kijiye|karna)\b", r"\bagent se baat\b", r"\bkisi se baat\b",
    r"\binsaan se baat\b", r"\bcustomer care\b", r"^\W*help\W*$", r"\bmanager se\b",
    "मुझे कॉल", "कॉल करें", "कॉल कीजिए", "कॉल करो", "बात करनी है", "बात कराओ",
    "என்னை அழைக்க", "கால் பண்ணுங்க", "அழையுங்கள்", "கூப்பிடுங்கள்", "பேச வேண்டும்",
]
ADDRESS_CORRECT = [
    r"\b(?:address|pata)\b[^.?!]*\b(?:is )?(?:correct|right|sahi|same|theek|thik|thik hai)\b",
    r"\bsame address\b", r"\baddress (?:is )?fine\b", "पता सही", "पता ठीक", "முகவரி சரி",
]
OFF_TOPIC = [
    r"\bcricket\b", r"\bmatch\b", r"\bscore\b", r"\bipl\b", r"\bmovie\b", r"\bfilm\b", r"\bweather\b",
    r"\brecommend", r"\bsuggest (?:a |me )", r"\bphone batao\b", r"\baccha phone\b", r"\bgood phone\b",
    r"\bjoke\b", r"\bnews\b", r"\belection\b", r"\bsong\b", r"\bgame\b", r"\bmausam\b", r"\bjeeta\b",
    r"\bwho won\b", r"\bpolitic", r"\bcapital of\b", r"\bhomework\b", r"\bpoem\b", r"\bstock\b",
    "मैच", "मौसम", "फिल्म", "क्रिकेट", "जीता", "மேட்ச்", "கிரிக்கெட்", "படம்", "வானிலை", "ஜெயித்த",
]
QUESTION_WORDS = [
    r"\?", r"^(?:what|who|which|when|where|how|why|kya|kaun|kab|kahan|kitna|kitne|kyun|kaise)\b",
    "क्या", "कौन", "कब", "कहाँ", "कहां", "कितना", "कितने", "क्यों", "யார்", "என்ன", "எப்போது", "எங்கே", "எவ்வளவு",
]
DELIVERY_WANT = [
    r"\bdeliver", r"\bcome\b", r"\bsend\b", r"\bbring\b", r"\bdrop\b", r"\bwant it\b", r"\bneed it\b",
    r"\bworks\b", r"\bok\b", r"\bfine\b", r"\ba+ ja+o\b", r"\baa?o\b", r"\baana\b", r"\baaiye\b", r"\bbhej",
    r"\bde ja", r"\bdena\b", r"\bchahiye\b", r"\bchaiye\b", r"\btheek hai\b", r"\bthik hai\b", r"\bavailable\b",
    r"\bghar pe (?:hu|hoon|rahunga|rahungi)\b", r"\bi will be (?:home|there)\b", r"\byes,? i want\b",
    "आ जाइए", "आइए", "आ जाना", "भेज", "दे जाइए", "चाहिए", "ठीक है", "டெலிவரி", "வாருங்கள்", "அனுப்புங்கள்",
    "வேண்டும்", "கொண்டு வா", "வரலாம்", "வாங்க",
]
YES_WORDS = {
    "yes", "yeah", "yep", "yup", "ya", "yaa", "y", "ok", "okay", "okk", "k", "sure", "correct", "right",
    "confirm", "confirmed", "done", "perfect", "fine", "good", "great", "haan", "haa", "han", "ha", "hanji",
    "haanji", "ji", "theek", "thik", "bilkul", "sahi", "हां", "हाँ", "जी", "ठीक", "सही", "बिल्कुल", "बिलकुल",
    "ஆம்", "ஆமாம்", "சரி", "சரியானது", "ஓகே", "yess", "yesss", "absolutely", "go", "ahead", "proceed",
}
NO_WORDS = {
    "no", "nope", "nah", "nahi", "nahin", "nhi", "na", "naa", "wrong", "galat", "incorrect", "नहीं", "नही",
    "गलत", "இல்லை", "தவறு", "வேண்டாம்", "not",
}
FILLER = {
    "it", "is", "that", "that's", "thats", "this", "hai", "he", "please", "pls", "plz", "thanks", "thank", "you",
    "ji", "sir", "madam", "mam", "bhaiya", "है", "जी", "धन्यवाद", "நன்றி", "all", "everything", "details",
    "the", "are", "looks", "do", "it.", "karo", "kar", "do", "kijiye", "करें", "कीजिए", "செய்யுங்கள்", "very",
    "much", "go", "ahead", "with", "also", "and", "hai.", "h", "correct.", "sab", "sahi", "theek", "ok",
}

# ---- day / slot lexicon. Longer phrases first so "नाळை मறுநாள்" wins over "நாளை".
DAY_PATTERNS: list[tuple[str, dict]] = [
    (r"\bday after tomorrow\b", {"day_offset": 2}),
    (r"\bday-after-tomorrow\b", {"day_offset": 2}),
    (r"\bday after\b", {"day_offset": 2}),
    (r"\bovermorrow\b", {"day_offset": 2}),
    (r"\bpar+so+n?\b", {"day_offset": 2}),
    (r"\bparsu+n?\b", {"day_offset": 2}),
    (r"परसों|परसो", {"day_offset": 2}),
    (r"நாளை\s*மறுநாள்|நாளைமறுநாள்|மறுநாள்|நாளன்னைக்கு", {"day_offset": 2}),
    (r"\bnaa?rso+n?\b|नरसों", {"day_offset": 3}),
    (r"\b(?:in|after)\s+(\d)\s+days?\b", {"day_offset": "g1"}),
    (r"\b(\d)\s+(?:din|days?)\s+(?:baad|bad|later|mein|me)\b", {"day_offset": "g1"}),
    (r"\b(do|teen)\s+din\s+(?:baad|bad|mein|me)\b", {"day_offset": "word"}),
    (r"(\d)\s*दिन\s*(?:बाद|में)", {"day_offset": "g1"}),
    (r"\btomm?orr?ow\b|\btmrw?\b|\b2morrow\b|\b2moro\b|\btomorow\b|\btmmrw\b", {"day_offset": 1}),
    (r"\bkal\b|\bkl\b", {"day_offset": 1}),
    (r"कल", {"day_offset": 1}),
    (r"நாளை|நாளைக்கு|naalai|nalaikku", {"day_offset": 1}),
    (r"\btonight\b", {"day_offset": 0, "slot": "evening"}),
    (r"\btoday\b|\baaj\b", {"day_offset": 0}),
    (r"आज", {"day_offset": 0}),
    (r"இன்று|இன்னைக்கு", {"day_offset": 0}),
    (r"\bnext week\b|\bagle hafte\b|अगले हफ्ते|அடுத்த வாரம்", {"day_offset": 7}),
]
WEEKDAYS = [
    (0, r"\bmon(?:day)?\b|\bsomvar\b|\bsomwar\b|सोमवार|திங்கள்"),
    (1, r"\btue(?:s|sday)?\b|\bmangalvar\b|\bmangalwar\b|मंगलवार|செவ்வாய்"),
    (2, r"\bwed(?:nesday)?\b|\bbudhvar\b|\bbudhwar\b|बुधवार|புதன்"),
    (3, r"\bthu(?:rs|rsday)?\b|\bguruvar\b|\bguruwar\b|\bveervar\b|गुरुवार|बृहस्पतिवार|வியாழன்"),
    (4, r"\bfri(?:day)?\b|\bshukravar\b|\bshukrawar\b|शुक्रवार|வெள்ளி"),
    (5, r"\bsat(?:urday)?\b|\bshanivar\b|\bshaniwar\b|शनिवार|சனி"),
    (6, r"\bsun(?:day)?\b|\bravivar\b|\braviwar\b|\bitwar\b|\bitvaar\b|रविवार|इतवार|ஞாயிறு"),
]
MONTHS = r"(?:dec(?:ember)?|jan(?:uary)?|tarikh|tareekh|तारीख|டிசம்பர்|ஜனவரி|दिसंबर|जनवरी)"
SLOT_PATTERNS = [
    ("morning", r"\bmorning\b|\bmrng\b|\bsubh?a+h?\b|\bsavere\b|\bsubha\b|सुबह|सवेरे|காலை|kaalai"),
    ("afternoon", r"\bafternoon\b|\bnoon\b|\blunch\b|\bdo?pa?ha?r\b|\bdupahar\b|\bdophar\b|दोपहर|மதியம்|madhiyam"),
    ("evening", r"\bevening\b|\beve\b|\bevn?n?g\b|\beveng\b|\bevning\b|\bshaa?m\b|\bshm\b|\bnight\b|\braat\b|शाम|रात|மாலை|இரவு|maalai"),
    ("any", r"\bany ?time\b|\bkoi bhi (?:time|samay)\b|\bkabhi bhi\b|कभी भी|किसी भी समय|எப்போது வேண்டுமானாலும்"),
]
_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|बजे|மணி)\b")


def _slot_for_hour(h: int) -> str | None:
    if 6 <= h < 12:
        return "morning"
    if 12 <= h < 16:
        return "afternoon"
    if 16 <= h <= 21:
        return "evening"
    return None


def extract_day_slot(t: str) -> tuple[dict, str | None]:
    """Return ({day_offset|weekday|day_of_month}, slot). Uses the LAST mention in the message."""
    found: list[tuple[int, dict]] = []
    taken: list[tuple[int, int]] = []
    for pat, val in DAY_PATTERNS:
        for m in re.finditer(pat, t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            v = dict(val)
            if v.get("day_offset") == "g1":
                v["day_offset"] = int(m.group(1))
            elif v.get("day_offset") == "word":
                v["day_offset"] = {"do": 2, "teen": 3}[m.group(1)]
            found.append((m.start(), v))
            taken.append((m.start(), m.end()))
    for wd, pat in WEEKDAYS:
        for m in re.finditer(pat, t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            found.append((m.start(), {"weekday": wd}))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*" + MONTHS, t):
        found.append((m.start(), {"day_of_month": int(m.group(1))}))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b", t):
        found.append((m.start(), {"day_of_month": int(m.group(1))}))
    day: dict = {}
    if found:
        found.sort(key=lambda x: x[0])
        day = dict(found[-1][1])
        day["_mentions"] = len({tuple(sorted(v.items())) for _, v in found})
    slot = day.pop("slot", None) if day else None
    slots_found: list[tuple[int, str]] = []
    for name, pat in SLOT_PATTERNS:
        for m in re.finditer(pat, t):
            slots_found.append((m.start(), name))
    for m in _TIME_RE.finditer(t):
        h = int(m.group(1))
        unit = m.group(3)
        if unit == "pm" and h < 12:
            h += 12
        elif unit in ("baje", "बजे", "மணி") and 1 <= h <= 7:
            h += 12
        s = _slot_for_hour(h)
        if s:
            slots_found.append((m.start(), s))
    if slots_found:
        slots_found.sort(key=lambda x: x[0])
        slot = slots_found[-1][1]
    return day, slot


def _tokens(t: str) -> list[str]:
    return [w for w in re.split(r"[\s,.!?।:;]+", t) if w]


def pure_yes(t: str) -> bool:
    toks = _tokens(t)
    return bool(toks) and len(toks) <= 8 and any(w in YES_WORDS for w in toks) and all(
        w in YES_WORDS or w in FILLER for w in toks
    )


def pure_no(t: str) -> bool:
    toks = _tokens(t)
    return bool(toks) and len(toks) <= 6 and any(w in NO_WORDS for w in toks) and all(
        w in NO_WORDS or w in FILLER or w in {"correct", "right", "sahi", "सही", "சரி", "is", "it"} for w in toks
    )


def parse(text: str) -> Parsed:
    t = normalize(text)
    p = Parsed(language=detect(text), source="rules")
    if not t:
        return p
    if OPT_OUT_EXACT.match(t):
        p.intent, p.decisive, p.confidence = "opt_out", True, 1.0
        return p
    p.abusive = _any(ABUSE, t)
    day, slot = extract_day_slot(t)
    if day.get("_mentions"):
        p.notes.append(f"day_mentions:{day['_mentions']}")
    p.day_offset = day.get("day_offset")
    p.weekday = day.get("weekday")
    p.day_of_month = day.get("day_of_month")
    p.slot = slot
    is_question = _any(QUESTION_WORDS, t)
    wants_delivery = _any(DELIVERY_WANT, t)

    if _any(OPT_OUT, t) and not _any(DISCOUNT, t):
        p.intent, p.confidence = "opt_out", 0.9
        p.decisive = not p.abusive
        return p
    if _any(WANTS_HUMAN, t):
        p.intent, p.confidence = "wants_human", 0.8
        return p
    if _any(DISCOUNT, t):
        p.intent, p.confidence, p.decisive = "discount_or_refund", 0.9, True
        return p
    if looks_like_address(text):
        ap = parse_address(text)
        if ap.says_correct and not (ap.line1 or ap.pincode or ap.invalid_pincode):
            p.intent, p.confidence = "address_is_correct", 0.7
            return p
        if ap.has_content or ap.says_wrong:
            p.address = ap
            p.intent, p.confidence = "provide_address", 0.8
            return p
    if _any(PAY_ONLINE, t) and not _any(NOT_ORDERED, t):
        p.intent, p.confidence = "pay_online", 0.85
        return p
    if _any(NOT_ORDERED, t):
        p.intent, p.confidence = "refuse_not_ordered", 0.85
        return p
    if _any(DONT_WANT, t) and not (p.has_day and wants_delivery and not re.search(r"cancel|रद्द|ரத்து", t)):
        p.intent, p.confidence = "refuse_dont_want", 0.8
        return p
    if _any(OFF_TOPIC, t):
        p.intent, p.confidence = "off_topic", 0.75
        return p
    if p.has_day or p.slot:
        if is_question and not wants_delivery and not p.slot:
            p.intent, p.confidence = "question", 0.5
            p.question_topic = "status"
            return p
        p.intent, p.confidence = "schedule_delivery", 0.85
        return p
    if pure_yes(t):
        p.intent, p.confidence, p.decisive = "confirm_yes", 0.95, True
        return p
    if pure_no(t):
        p.intent, p.confidence, p.decisive = "confirm_no", 0.9, True
        return p
    if _any(ADDRESS_CORRECT, t):
        p.intent, p.confidence = "address_is_correct", 0.7
        return p
    if _any(PAY_CASH, t):
        p.intent, p.confidence = "schedule_delivery", 0.6
        return p
    if p.abusive:
        p.intent, p.confidence = "abusive", 0.85
        return p
    if is_question:
        p.intent, p.confidence = "question", 0.5
        p.question_topic = _question_topic(t)
        return p
    if wants_delivery:
        p.intent, p.confidence = "schedule_delivery", 0.6
        return p
    m = re.fullmatch(r"\W*([1-4])\W*", t)
    if m:
        p.intent = {"1": "schedule_delivery", "2": "provide_address", "3": "pay_online", "4": "refuse_dont_want"}[
            m.group(1)
        ]
        p.confidence = 0.6
        p.notes.append("menu_choice")
        return p
    return p


def _question_topic(t: str) -> str:
    if re.search(r"how much|kitna|kitne|amount|कितना|कितने|எவ்வளவு|price|cost", t):
        return "amount"
    if re.search(r"who (?:are|is) (?:you|this)|kaun ho|kaun hai|आप कौन|நீங்கள் யார்|யார் நீங்கள்", t):
        return "identity"
    if re.search(r"which order|what order|kya order|kaunsa order|कौन सा ऑर्डर|என்ன ஆர்டர்|what is (?:it|this)", t):
        return "order"
    if re.search(r"when|kab|कब|எப்போது|status|where is|kahan hai|कहाँ है|எங்கே", t):
        return "status"
    return "other"
