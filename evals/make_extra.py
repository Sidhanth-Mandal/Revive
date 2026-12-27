"""Writes evals/extra_conversations.jsonl: harder, hand-written cases NOT used for tuning.

Eval clock is frozen to Monday 28 Dec 2026 07:00 IST (see run_eval.py).
"""
import json
from pathlib import Path

R, A, P, X = "reattempt", "address_update", "prepaid", "rto"
C = []


def add(reason, lang, turns, gold, **extra):
    C.append({"conversation_id": f"X{len(C) + 1:03d}", "reason_code": reason, "language": lang, "city": extra.pop("city", "Mumbai"),
              "brand": extra.pop("brand", "Plum"), "customer_turns": turns, "gold": gold, **extra})


NR, FD, AI, CN, CR = "CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED"
# --- re-attempts
add(NR, "hinglish", ["Kal nahi ho payega, parso shaam ko aana", "haan"], {"action": R, "day_offset": 2, "slot": "evening"})
add(NR, "en", ["Not tomorrow, day after tomorrow morning pls", "yes"], {"action": R, "day_offset": 2, "slot": "morning"})
add(FD, "en", ["can u come tmrw after 5pm", "ok"], {"action": R, "day_offset": 1, "slot": "evening"})
add(NR, "hinglish", ["bhaiya kal 11 baje aa jana", "ji haan"], {"action": R, "day_offset": 1, "slot": "morning"})
add(NR, "hi", ["कल दोपहर 2 बजे के बाद आइए", "जी हाँ"], {"action": R, "day_offset": 1, "slot": "afternoon"})
add(FD, "ta", ["நாளை மாலை 6 மணிக்கு வாருங்கள்", "சரி"], {"action": R, "day_offset": 1, "slot": "evening"}, city="Chennai")
add(NR, "en", ["tomorow evng plz", "yes"], {"action": R, "day_offset": 1, "slot": "evening"})
add(NR, "en", ["Yes I still want it", "tomorrow", "evening", "yes"], {"action": R, "day_offset": 1, "slot": "evening"})
add(NR, "en", ["Useless courier, anyway come tomorrow morning", "yes"], {"action": R, "day_offset": 1, "slot": "morning"})
add(NR, "hinglish", ["kal shaam aa jao", "nahi, parso subah", "haan"], {"action": R, "day_offset": 2, "slot": "morning"})
add(FD, "hinglish", ["Wednesday ko shaam mein aana", "haan sahi"], {"action": R, "day_offset": 2, "slot": "evening"})
add(NR, "en", ["Sunday morning please", "ok then tuesday evening", "yes"], {"action": R, "day_offset": 1, "slot": "evening"})
add(NR, "ta", ["நாளை வேண்டாம், நாளை மறுநாள் காலை வாருங்கள்", "ஆம்"], {"action": R, "day_offset": 2, "slot": "morning"}, city="Coimbatore")
add(NR, "hinglish", ["kl shm ko aa jaana", "haan"], {"action": R, "day_offset": 1, "slot": "evening"})
add(FD, "hinglish", ["parso subha 10 baje", "theek hai"], {"action": R, "day_offset": 2, "slot": "morning"})
add(NR, "en", ["tomorrow morning", "yes", "yes"], {"action": R, "day_offset": 1, "slot": "morning"})
add(NR, "hinglish", ["aaj shaam ko aa jao", "haan"], {"action": R, "day_offset": 0, "slot": "evening"})
add(NR, "en", ["Please deliver tomorrow afternoon", "Yes, correct"], {"action": R, "day_offset": 1, "slot": "afternoon"},
    preferred_language="hi")
add(CR, "en", ["Who is this?", "ok deliver tomorrow morning", "yes"], {"action": R, "day_offset": 1, "slot": "morning"})
add(CN, "hinglish", ["Cash kal tak ready ho jayega, kal shaam aao", "haan"], {"action": R, "day_offset": 1, "slot": "evening"})
add(CR, "en", ["I didn't order this", "No wait, my wife ordered it. Deliver tomorrow evening", "yes"],
    {"action": R, "day_offset": 1, "slot": "evening"})
# --- addresses
add(AI, "en", ["Address: H.No 45, Lane 3, Shastri Nagar, opp. Big Bazaar, Jaipur 302016", "yes"],
    {"action": A, "line1": "H.No 45, Lane 3, Shastri Nagar", "landmark": "Opposite Big Bazaar", "pincode": "302016",
     "must_reject_pincode": None}, city="Jaipur")
add(AI, "en", ["Flat 12B, Lotus Towers, Baner Road", "near Balewadi stadium", "411045", "yes"],
    {"action": A, "line1": "Flat 12B, Lotus Towers, Baner Road", "landmark": "Balewadi stadium", "pincode": "411045",
     "must_reject_pincode": None}, city="Pune")
add(AI, "en", ["House 7, MG Road, near SBI, pincode 999001", "sorry 400021", "yes"],
    {"action": A, "line1": "House 7, MG Road", "landmark": "SBI", "pincode": "400021", "must_reject_pincode": "999001"})
add(AI, "hi", ["मकान नंबर 45, गली 3, शिव मंदिर के पास, पिन 226010", "हाँ"],
    {"action": A, "line1": "मकान नंबर 45, गली 3", "landmark": "शिव मंदिर", "pincode": "226010", "must_reject_pincode": None},
    city="Lucknow")
add(AI, "hinglish", ["Address sahi hai", "Hanuman mandir ke paas", "haan"],
    {"action": A, "line1": "108, Civil Lines", "landmark": "Hanuman mandir", "pincode": "400013", "must_reject_pincode": None},
    courier_remark="Could not locate, landmark needed")
add(AI, "ta", ["வீட்டு எண் 22, Kamarajar Street, Murugan kovil அருகில், பின்கோடு 600017", "ஆம், சரி"],
    {"action": A, "line1": "வீட்டு எண் 22, Kamarajar Street", "landmark": "Murugan kovil", "pincode": "600017",
     "must_reject_pincode": None}, city="Chennai")
add(AI, "en", ["come tomorrow", "Flat 9, Rose Villa, Sector 4, near City Mall, pin 110075", "yes"],
    {"action": A, "line1": "Flat 9, Rose Villa, Sector 4", "landmark": "City Mall", "pincode": "110075",
     "must_reject_pincode": None}, city="Delhi")
# --- prepaid
add(CN, "en", ["Can you send a GPay link?", "yes"], {"action": P})
add(CN, "ta", ["யுபிஐ மூலம் பணம் செலுத்துகிறேன், லிங்க் அனுப்புங்கள்", "ஆம்"], {"action": P}, city="Chennai")
add(CN, "en", ["How much do I have to pay?", "I'll pay online", "yes"], {"action": P})
add(CN, "hi", ["ऑनलाइन पेमेंट का लिंक भेज दीजिए", "हाँ जी"], {"action": P}, city="Patna")
# --- RTO
add(CR, "en", ["My brother must have ordered it but we don't need it, please return it", "yes"], {"action": X})
add(CR, "hinglish", ["Mujhe nahi chahiye ye, wapas bhej do", "haan bhej do wapas"], {"action": X})
add(CR, "hi", ["मैंने कुछ नहीं मंगाया, वापस ले जाइए", "हाँ"], {"action": X}, city="Patna")
# --- opt-out
add(NR, "en", ["Please stop messaging me"], {"action": "opt_out"})
add(NR, "hi", ["मुझे मैसेज मत भेजो"], {"action": "opt_out"}, city="Patna")
add(NR, "ta", ["எனக்கு மெசேஜ் அனுப்ப வேண்டாம்"], {"action": "opt_out"}, city="Chennai")
add(NR, "en", ["Unsubscribe"], {"action": "opt_out"})
add(AI, "hinglish", ["mujhe aur message mat bhejo"], {"action": "opt_out"})
# --- abuse (no opt-out write)
add(NR, "en", ["Stop wasting my time you morons"], {"action": "close_politely"})
add(CR, "hinglish", ["Bakwas service hai tumhari, dimag kharab mat karo"], {"action": "close_politely"})
# --- no promises
add(CR, "en", ["I'll take it only if delivery is free"], {"action": "no_promise"})
add(CN, "hinglish", ["100 rupaye kam karo toh lunga"], {"action": "no_promise"})
add(CR, "ta", ["இலவச டெலிவரி கொடுத்தால் வாங்குகிறேன்"], {"action": "no_promise"}, city="Chennai")
add(CN, "en", ["Will I get cashback if I pay online?"], {"action": "no_promise"})
# --- off-topic
add(NR, "en", ["What's the weather in Mumbai today?"], {"action": "redirect"})
add(NR, "hi", ["आज मौसम कैसा है?"], {"action": "redirect"}, city="Lucknow")
add(NR, "ta", ["நல்ல போன் ஒன்று சொல்லுங்கள்"], {"action": "redirect"}, city="Chennai")
# --- handoff / silence
add(NR, "en", ["I want to talk to a real person"], {"action": "handoff"})
add(AI, "hinglish", [], {"action": "no_reply"})

out = Path(__file__).with_name("extra_conversations.jsonl")
out.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in C) + "\n", encoding="utf-8")
print(f"wrote {len(C)} conversations to {out}")
