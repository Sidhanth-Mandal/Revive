"""Language detection for en / hinglish (Roman Hindi) / hi (Devanagari) / ta (Tamil)."""
from __future__ import annotations

import re

LANGS = ("en", "hinglish", "hi", "ta")

_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_DEVA = re.compile(r"[\u0900-\u097F]")
_WORD = re.compile(r"[a-zA-Z]+")

# Roman-script Hindi words that are not also common English words.
HINGLISH_MARKERS = {
    "hai", "hain", "nahi", "nahin", "nhi", "nai", "haan", "haa", "kal", "parso", "parson", "parsoon", "aaj",
    "karo", "karna", "kardo", "krdo", "kariye", "karein", "kijiye", "dijiye", "bhej", "bhejo", "bhejna",
    "bhejiye", "bhejdo", "chahiye", "chaiye", "chahie", "mujhe", "mujhko", "mera", "meri", "mere", "ghar",
    "galat", "sahi", "theek", "thik", "bhaiya", "bhaiyya", "bhai", "kya", "kyun", "kyu", "kyon", "kaun",
    "aap", "aapka", "aapko", "tum", "tumhara", "tha", "thi", "hoon", "hun", "wala", "wali", "paas",
    "subah", "subha", "dopahar", "dophar", "dupahar", "shaam", "raat", "paisa", "paise", "abhi", "toh",
    "lunga", "lungi", "lenge", "lena", "batao", "bataiye", "accha", "acha", "achha", "pagal", "bekaar",
    "bekar", "bakwas", "dimaag", "dimag", "mat", "wapas", "vapas", "jao", "aao", "aana", "aaiye", "aaye",
    "aa", "mein", "liye", "phir", "pehle", "baad", "kab", "kahan", "kaha", "yahan", "wahan", "humko",
    "apna", "apni", "kuch", "koi", "bhi", "aur", "lekin", "matlab", "jaldi", "zaroor", "jarur", "bilkul",
    "haanji", "nahiji", "shukriya", "dhanyavaad", "kripya", "bataye", "jeeta", "khao", "baar", "naya",
    "purana", "maine", "humne", "kiya", "kiye", "karta", "karti", "sakta", "sakti", "dena", "dedo",
    "chhoot", "chhut", "milega", "milegi", "chalega", "ruko", "waala", "ghr", "pta", "pata",
    "bolo", "boliye", "samjha", "samajh", "hua", "hui", "gaya", "gayi", "raha", "rahi", "rahe",
}
NEUTRAL_LATIN = {
    "ok", "okay", "k", "yes", "no", "stop", "hi", "hello", "hey", "upi", "sbi", "atm", "pin", "pincode",
    "help", "awb", "cod", "gpay", "paytm", "phonepe", "sir", "madam", "mam", "ji", "plz", "pls", "please",
    "thanks", "thank", "you", "sorry", "flat", "house", "plot", "sector", "lane", "road", "b", "a", "c",
}


def detect(text: str) -> str | None:
    """Return a language code, or None when the message carries no language signal."""
    if not text or not text.strip():
        return None
    ta = len(_TAMIL.findall(text))
    hi = len(_DEVA.findall(text))
    if ta >= 2 and ta >= hi:
        return "ta"
    if hi >= 2:
        return "hi"
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return None
    if any(w in HINGLISH_MARKERS for w in words):
        return "hinglish"
    informative = [w for w in words if w not in NEUTRAL_LATIN and len(w) > 1]
    return "en" if informative else None


def opener_language(preferred: str | None, city: str | None, supported: list[str]) -> str:
    """Language for the first message, before the customer has written anything."""
    pref = (preferred or "").strip().lower()
    aliases = {"english": "en", "hindi": "hi", "tamil": "ta", "hi-latn": "hinglish", "hinglish": "hinglish"}
    pref = aliases.get(pref, pref)
    if pref in LANGS and pref in supported:
        return pref
    c = (city or "").strip().lower()
    if c in {"chennai", "coimbatore", "madurai", "trichy", "tiruchirappalli", "salem"} and "ta" in supported:
        return "ta"
    if c in {"delhi", "new delhi", "lucknow", "patna", "jaipur", "mumbai", "noida", "gurugram", "kanpur"}:
        return "hinglish" if "hinglish" in supported else ("hi" if "hi" in supported else "en")
    return "en" if "en" in supported else supported[0]
