"""Every customer-facing sentence, in en / hinglish / hi (Devanagari) / ta (Tamil script).

Replies are templated (not LLM-generated) so nothing can promise refunds, discounts or free
delivery, and so wording is reviewable by Ops and Legal.
"""
from __future__ import annotations

from datetime import date

from app.agent import dates

WEEKDAY = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hinglish": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTH = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
}
REL = {
    "en": ["today", "tomorrow", "day after tomorrow"],
    "hinglish": ["aaj", "kal", "parso"],
    "hi": ["आज", "कल", "परसों"],
    "ta": ["இன்று", "நாளை", "நாளை மறுநாள்"],
}
SLOT = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
OR = {"en": "or", "hinglish": "ya", "hi": "या", "ta": "அல்லது"}
SLOT_CHOICE = {
    "en": "morning, afternoon or evening?",
    "hinglish": "subah, dopahar ya shaam?",
    "hi": "सुबह, दोपहर या शाम?",
    "ta": "காலை, மதியம் அல்லது மாலை?",
}


def day_full(d: date, lang: str) -> str:
    return f"{WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]}"


def day_rel(d: date, lang: str, now=None) -> str | None:
    delta = (d - dates.today_ist(now)).days
    return REL[lang][delta] if 0 <= delta <= 2 else None


def day_label(d: date, lang: str, now=None) -> str:
    """'Monday, 28 Dec (tomorrow)'"""
    rel = day_rel(d, lang, now)
    return f"{day_full(d, lang)} ({rel})" if rel else day_full(d, lang)


def day_options(lang: str, now=None) -> str:
    opts = []
    for d in dates.valid_days(now):
        rel = day_rel(d, lang, now)
        short = f"{WEEKDAY[lang][d.weekday()][:3] if lang in ('en', 'hinglish') else WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]}"
        opts.append(f"{rel} ({short})" if rel else short)
    if not opts:
        return ""
    if len(opts) == 1:
        return opts[0]
    return ", ".join(opts[:-1]) + f" {OR[lang]} " + opts[-1]


def slot_name(slot: str, lang: str) -> str:
    return SLOT[lang].get(slot, slot)


T: dict[str, dict[str, str]] = {
    "greet_friendly": {
        "en": "Hi {name}! 👋 This is Dellivery, about your {brand} order ({item}).",
        "hinglish": "Hi {name}! 👋 Main Dellivery se hoon, aapke {brand} order ({item}) ke baare mein.",
        "hi": "नमस्ते {name} जी! 👋 यह Dellivery है, आपके {brand} ऑर्डर ({item}) के बारे में।",
        "ta": "வணக்கம் {name}! 👋 இது Dellivery, உங்கள் {brand} ஆர்டர் ({item}) பற்றி.",
    },
    "greet_formal": {
        "en": "Dear {name}, this is Dellivery regarding your {brand} order ({item}).",
        "hinglish": "Namaste {name} ji, Dellivery se aapke {brand} order ({item}) ke baare mein sandesh.",
        "hi": "आदरणीय {name} जी, यह Dellivery की ओर से आपके {brand} ऑर्डर ({item}) के बारे में संदेश है।",
        "ta": "அன்புள்ள {name}, உங்கள் {brand} ஆர்டர் ({item}) குறித்து Dellivery-யிலிருந்து செய்தி.",
    },
    "open_CUSTOMER_NOT_REACHABLE": {
        "en": "Our courier couldn't reach you. When should we deliver again? {options} — {slots}",
        "hinglish": "Hamara courier aapse contact nahi kar paaya. Dobara delivery kab karein? {options} — {slots}",
        "hi": "हमारा कूरियर आपसे संपर्क नहीं कर पाया। हम दोबारा कब डिलीवरी करें? {options} — {slots}",
        "ta": "எங்கள் கூரியரால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? {options} — {slots}",
    },
    "open_FUTURE_DELIVERY_REQUESTED": {
        "en": "You asked us to come later. Which day and time suits you? {options} — {slots}",
        "hinglish": "Aapne delivery baad mein karne ko kaha tha. Kaunsa din aur time theek rahega? {options} — {slots}",
        "hi": "आपने बाद में डिलीवरी के लिए कहा था। कौन-सा दिन और समय ठीक रहेगा? {options} — {slots}",
        "ta": "பிறகு வரச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் வசதி? {options} — {slots}",
    },
    "open_ADDRESS_ISSUE": {
        "en": "Our courier couldn't find your address{detail}. Please send your full address: house/flat number and street, a nearby landmark, and the 6-digit pincode.",
        "hinglish": "Courier ko aapka address nahi mila{detail}. Please poora address bhejiye: ghar/flat number aur gali, paas ka koi landmark, aur 6-digit pincode.",
        "hi": "हमारा कूरियर आपका पता नहीं ढूँढ पाया{detail}। कृपया पूरा पता भेजें: मकान/फ्लैट नंबर और गली, पास का कोई लैंडमार्क, और 6 अंकों का पिनकोड।",
        "ta": "எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை{detail}. முழு முகவரியை அனுப்புங்கள்: வீட்டு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் (landmark), 6 இலக்க பின்கோடு.",
    },
    "open_COD_NOT_READY": {
        "en": "Cash (₹{amount}) wasn't ready at delivery. You can pay online instead — I can send a secure payment link — or we can come again when cash is ready. What would you prefer?",
        "hinglish": "Delivery ke time cash (₹{amount}) ready nahi tha. Aap chahein toh online pay kar sakte hain — main secure payment link bhej sakta hoon — ya cash ready hone par hum dobara aa sakte hain. Kya karein?",
        "hi": "डिलीवरी के समय नकद (₹{amount}) तैयार नहीं था। आप चाहें तो ऑनलाइन भुगतान कर सकते हैं — मैं सुरक्षित पेमेंट लिंक भेज सकता हूँ — या नकद तैयार होने पर हम दोबारा आ सकते हैं। आप क्या चाहेंगे?",
        "ta": "டெலிவரியின் போது பணம் (₹{amount}) தயாராக இல்லை. விரும்பினால் ஆன்லைனில் செலுத்தலாம் — பாதுகாப்பான கட்டண இணைப்பை அனுப்புகிறேன் — அல்லது பணம் தயாரானதும் மீண்டும் வருகிறோம். எது வேண்டும்?",
    },
    "open_CUSTOMER_REFUSED": {
        "en": "Our courier noted that the delivery was refused. Was there a problem? If you still want it, we can deliver at a time that suits you; if not, we can return it.",
        "hinglish": "Courier ne bataya ki delivery mana kar di gayi. Koi problem thi? Agar order chahiye toh aapke time pe delivery kar denge; nahi toh wapas bhej sakte hain.",
        "hi": "हमारे कूरियर ने बताया कि डिलीवरी मना कर दी गई। क्या कोई समस्या थी? अगर ऑर्डर चाहिए तो आपके सुविधाजनक समय पर डिलीवरी कर देंगे; नहीं तो इसे वापस भेज सकते हैं।",
        "ta": "டெலிவரி மறுக்கப்பட்டதாக எங்கள் கூரியர் குறிப்பிட்டார். ஏதாவது பிரச்சனையா? இன்னும் வேண்டுமென்றால் உங்களுக்கு வசதியான நேரத்தில் டெலிவரி செய்கிறோம்; இல்லையெனில் திருப்பி அனுப்பலாம்.",
    },
    "open_CUSTOMER_REFUSED_not_ordered": {
        "en": "Our courier noted that you said you didn't order this. Sometimes someone at home places the order — this is a {item} from {brand}. Would you like it delivered, or should we return it?",
        "hinglish": "Courier ne note kiya ki aapne yeh order nahi kiya. Kabhi-kabhi ghar ka koi aur order kar deta hai — yeh {brand} ka {item} hai. Kya aapko delivery chahiye, ya hum ise wapas bhej dein?",
        "hi": "हमारे कूरियर ने बताया कि आपके अनुसार यह ऑर्डर आपने नहीं किया। कभी-कभी घर का कोई और सदस्य ऑर्डर कर देता है — यह {brand} का {item} है। क्या आप डिलीवरी चाहेंगे, या हम इसे वापस भेज दें?",
        "ta": "இதை நீங்கள் ஆர்டர் செய்யவில்லை என்று சொன்னதாக எங்கள் கூரியர் குறிப்பிட்டார். சில நேரம் வீட்டில் உள்ள வேறு ஒருவர் ஆர்டர் செய்திருக்கலாம் — இது {brand}-இன் {item}. டெலிவரி வேண்டுமா, அல்லது திருப்பி அனுப்பலாமா?",
    },
    "open_default": {
        "en": "Our delivery attempt didn't go through. When should we deliver again? {options} — {slots}",
        "hinglish": "Delivery attempt safal nahi hua. Dobara delivery kab karein? {options} — {slots}",
        "hi": "डिलीवरी की कोशिश सफल नहीं हुई। हम दोबारा कब डिलीवरी करें? {options} — {slots}",
        "ta": "டெலிவரி முயற்சி வெற்றிபெறவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? {options} — {slots}",
    },
    "footer_stop": {
        "en": "Reply STOP to stop messages.",
        "hinglish": "Messages band karne ke liye STOP likhein.",
        "hi": "मैसेज बंद करने के लिए STOP लिखें।",
        "ta": "செய்திகளை நிறுத்த STOP என்று பதில் அனுப்புங்கள்.",
    },
    "addr_detail_house": {"en": " (house number missing)", "hinglish": " (ghar ka number missing tha)", "hi": " (मकान नंबर नहीं था)", "ta": " (வீட்டு எண் இல்லை)"},
    "addr_detail_pincode": {"en": " (pincode didn't match)", "hinglish": " (pincode match nahi hua)", "hi": " (पिनकोड मेल नहीं खाया)", "ta": " (பின்கோடு பொருந்தவில்லை)"},
    "addr_detail_landmark": {"en": " (a landmark is needed)", "hinglish": " (landmark chahiye)", "hi": " (लैंडमार्क चाहिए)", "ta": " (அடையாளம் தேவை)"},
    "ask_day_slot": {
        "en": "When should we deliver? {options} — {slots}",
        "hinglish": "Delivery kab karein? {options} — {slots}",
        "hi": "डिलीवरी कब करें? {options} — {slots}",
        "ta": "எப்போது டெலிவரி செய்யலாம்? {options} — {slots}",
    },
    "ask_slot": {
        "en": "What time on {day}: morning, afternoon or evening?",
        "hinglish": "{day} ko kis time: subah, dopahar ya shaam?",
        "hi": "{day} को किस समय: सुबह, दोपहर या शाम?",
        "ta": "{day} எந்த நேரம்: காலை, மதியம் அல்லது மாலை?",
    },
    "ask_slot_limited": {
        "en": "What time on {day}: {slots}?",
        "hinglish": "{day} ko kis time: {slots}?",
        "hi": "{day} को किस समय: {slots}?",
        "ta": "{day} எந்த நேரம்: {slots}?",
    },
    "ask_day": {
        "en": "Which day for the {slot} delivery? {options}",
        "hinglish": "{slot} ki delivery kis din karein? {options}",
        "hi": "{slot} की डिलीवरी किस दिन करें? {options}",
        "ta": "{slot} டெலிவரிக்கு எந்த நாள்? {options}",
    },
    "confirm_reattempt": {
        "en": "To confirm: delivery on {day}, in the {slot}. Is that correct? (Yes/No)",
        "hinglish": "Confirm kijiye: delivery {day} ko {slot} mein hogi. Sahi hai? (Haan/Nahi)",
        "hi": "पुष्टि कीजिए: डिलीवरी {day} को {slot} में होगी। क्या यह सही है? (हाँ/नहीं)",
        "ta": "உறுதிப்படுத்துகிறேன்: டெலிவரி {day}, {slot}. இது சரியா? (ஆம்/இல்லை)",
    },
    "booked": {
        "en": "Done ✅ Your delivery is booked for {day}, {slot}. The courier app is updated.",
        "hinglish": "Ho gaya ✅ Aapki delivery {day} ko {slot} ke liye book ho gayi hai.",
        "hi": "हो गया ✅ आपकी डिलीवरी {day} को {slot} के लिए बुक हो गई है।",
        "ta": "முடிந்தது ✅ உங்கள் டெலிவரி {day}, {slot} நேரத்திற்கு பதிவு செய்யப்பட்டது.",
    },
    "already_booked": {
        "en": "Your delivery is already booked for {day}, {slot}.",
        "hinglish": "Aapki delivery pehle se {day} ko {slot} ke liye book hai.",
        "hi": "आपकी डिलीवरी पहले से {day} को {slot} के लिए बुक है।",
        "ta": "உங்கள் டெலிவரி ஏற்கனவே {day}, {slot} நேரத்திற்கு பதிவு செய்யப்பட்டுள்ளது.",
    },
    "date_SUNDAY": {
        "en": "We don't deliver on Sundays. {options} — which works for you?",
        "hinglish": "Sunday ko delivery nahi hoti. {options} — kaunsa theek rahega?",
        "hi": "रविवार को डिलीवरी नहीं होती। {options} — कौन-सा ठीक रहेगा?",
        "ta": "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. {options} — எது வசதி?",
    },
    "date_TOO_FAR": {
        "en": "We can re-deliver only up to {last_day}. {options} — which works for you?",
        "hinglish": "Hum sirf {last_day} tak dobara delivery kar sakte hain. {options} — kaunsa theek rahega?",
        "hi": "हम सिर्फ़ {last_day} तक दोबारा डिलीवरी कर सकते हैं। {options} — कौन-सा ठीक रहेगा?",
        "ta": "{last_day} வரை மட்டுமே மீண்டும் டெலிவரி செய்ய முடியும். {options} — எது வசதி?",
    },
    "date_PAST": {
        "en": "That date has passed. {options} — which works for you?",
        "hinglish": "Woh date nikal chuki hai. {options} — kaunsa theek rahega?",
        "hi": "वह तारीख निकल चुकी है। {options} — कौन-सा ठीक रहेगा?",
        "ta": "அந்த தேதி கடந்துவிட்டது. {options} — எது வசதி?",
    },
    "date_SLOT_PASSED": {
        "en": "It's too late to book that slot today. {options} — which works for you?",
        "hinglish": "Aaj ke liye woh time nikal gaya hai. {options} — kaunsa theek rahega?",
        "hi": "आज के लिए वह समय निकल चुका है। {options} — कौन-सा ठीक रहेगा?",
        "ta": "இன்று அந்த நேரத்திற்கு தாமதமாகிவிட்டது. {options} — எது வசதி?",
    },
    "ask_address": {
        "en": "Please send your full address: house/flat number and street, a nearby landmark, and the 6-digit pincode.",
        "hinglish": "Please poora address bhejiye: ghar/flat number aur gali, paas ka koi landmark, aur 6-digit pincode.",
        "hi": "कृपया पूरा पता भेजें: मकान/फ्लैट नंबर और गली, पास का कोई लैंडमार्क, और 6 अंकों का पिनकोड।",
        "ta": "முழு முகவரியை அனுப்புங்கள்: வீட்டு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் (landmark), 6 இலக்க பின்கோடு.",
    },
    "ask_address_first": {
        "en": "Sure! So the courier can find you this time, please first send your full address: house/flat number and street, a nearby landmark, and the 6-digit pincode. If the address is already correct, just say so.",
        "hinglish": "Zaroor! Is baar courier aap tak pahunche, isliye pehle poora address bhejiye: ghar/flat number aur gali, paas ka koi landmark, aur 6-digit pincode. Agar address sahi hai toh bata dijiye.",
        "hi": "ज़रूर! इस बार कूरियर आप तक पहुँचे, इसलिए पहले पूरा पता भेजें: मकान/फ्लैट नंबर और गली, पास का कोई लैंडमार्क, और 6 अंकों का पिनकोड। अगर पता सही है तो बता दीजिए।",
        "ta": "நிச்சயமாக! இந்த முறை கூரியர் உங்களைக் கண்டுபிடிக்க, முதலில் முழு முகவரியை அனுப்புங்கள்: வீட்டு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு. முகவரி சரியாக இருந்தால் சொல்லுங்கள்.",
    },
    "missing_intro": {
        "en": "Thanks! I still need: {missing}.",
        "hinglish": "Thanks! Abhi yeh chahiye: {missing}.",
        "hi": "धन्यवाद! अभी यह चाहिए: {missing}।",
        "ta": "நன்றி! இன்னும் தேவை: {missing}.",
    },
    "missing_line1": {"en": "house/flat number and street", "hinglish": "ghar/flat number aur gali", "hi": "मकान/फ्लैट नंबर और गली", "ta": "வீட்டு/பிளாட் எண் மற்றும் தெரு"},
    "missing_landmark": {"en": "a nearby landmark", "hinglish": "paas ka koi landmark", "hi": "पास का कोई लैंडमार्क", "ta": "அருகிலுள்ள அடையாளம் (landmark)"},
    "missing_pincode": {"en": "the 6-digit pincode", "hinglish": "6-digit pincode", "hi": "6 अंकों का पिनकोड", "ta": "6 இலக்க பின்கோடு"},
    "pincode_invalid": {
        "en": "The pincode {pin} looks incomplete — pincodes have 6 digits. Could you send the correct pincode?",
        "hinglish": "Pincode {pin} adhoora lag raha hai — pincode 6 digit ka hota hai. Sahi pincode bhejiye.",
        "hi": "पिनकोड {pin} अधूरा लग रहा है — पिनकोड 6 अंकों का होता है। कृपया सही पिनकोड भेजें।",
        "ta": "பின்கோடு {pin} முழுமையாக இல்லை — பின்கோடில் 6 இலக்கங்கள் இருக்க வேண்டும். சரியான பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_unserviceable": {
        "en": "Sorry, we don't deliver to pincode {pin}. Could you check it and send the correct pincode?",
        "hinglish": "Sorry, hum pincode {pin} pe delivery nahi karte. Pincode check karke sahi pincode bhejiye.",
        "hi": "माफ़ कीजिए, हम पिनकोड {pin} पर डिलीवरी नहीं करते। कृपया पिनकोड जाँचकर सही पिनकोड भेजें।",
        "ta": "மன்னிக்கவும், பின்கோடு {pin}-க்கு நாங்கள் டெலிவரி செய்வதில்லை. சரிபார்த்து சரியான பின்கோடை அனுப்புங்கள்.",
    },
    "confirm_address": {
        "en": "Please confirm the new address: {address}. Is that correct? (Yes/No)",
        "hinglish": "Naya address confirm kijiye: {address}. Sahi hai? (Haan/Nahi)",
        "hi": "कृपया नया पता पुष्टि करें: {address}। क्या यह सही है? (हाँ/नहीं)",
        "ta": "புதிய முகவரியை உறுதிப்படுத்துங்கள்: {address}. இது சரியா? (ஆம்/இல்லை)",
    },
    "confirm_address_and_slot": {
        "en": "Please confirm: new address {address}, delivery on {day}, {slot}. Is that correct? (Yes/No)",
        "hinglish": "Confirm kijiye: naya address {address}, delivery {day} ko {slot} mein. Sahi hai? (Haan/Nahi)",
        "hi": "पुष्टि कीजिए: नया पता {address}, डिलीवरी {day} को {slot} में। क्या यह सही है? (हाँ/नहीं)",
        "ta": "உறுதிப்படுத்துங்கள்: புதிய முகவரி {address}, டெலிவரி {day}, {slot}. இது சரியா? (ஆம்/இல்லை)",
    },
    "address_updated": {
        "en": "Address updated ✅",
        "hinglish": "Address update ho gaya ✅",
        "hi": "पता अपडेट हो गया ✅",
        "ta": "முகவரி புதுப்பிக்கப்பட்டது ✅",
    },
    "ask_landmark": {
        "en": "Thanks. To help the courier find you, could you share a nearby landmark (e.g. a temple, shop or ATM)?",
        "hinglish": "Thanks. Courier aasani se pahunch sake, iske liye paas ka koi landmark bataiye (jaise mandir, dukaan, ATM).",
        "hi": "धन्यवाद। कूरियर आसानी से पहुँच सके, इसके लिए पास का कोई लैंडमार्क बताइए (जैसे मंदिर, दुकान, ATM)।",
        "ta": "நன்றி. கூரியர் எளிதாகக் கண்டுபிடிக்க, அருகிலுள்ள ஒரு அடையாளத்தைச் சொல்லுங்கள் (எ.கா. கோயில், கடை, ATM).",
    },
    "confirm_prepaid": {
        "en": "I can switch this order (₹{amount}) to online payment and send you a secure payment link. Shall I go ahead? (Yes/No)",
        "hinglish": "Main is order (₹{amount}) ko online payment mein badal ke aapko secure payment link bhej sakta hoon. Aage badhoon? (Haan/Nahi)",
        "hi": "मैं इस ऑर्डर (₹{amount}) को ऑनलाइन भुगतान में बदलकर आपको सुरक्षित पेमेंट लिंक भेज सकता हूँ। आगे बढ़ूँ? (हाँ/नहीं)",
        "ta": "இந்த ஆர்டரை (₹{amount}) ஆன்லைன் கட்டணமாக மாற்றி, பாதுகாப்பான கட்டண இணைப்பை அனுப்பலாமா? (ஆம்/இல்லை)",
    },
    "prepaid_done": {
        "en": "Done ✅ Pay here: {link} — once paid, the courier won't need to collect cash.",
        "hinglish": "Ho gaya ✅ Yahan pay kijiye: {link} — payment ke baad courier ko cash lene ki zaroorat nahi hogi.",
        "hi": "हो गया ✅ यहाँ भुगतान करें: {link} — भुगतान के बाद कूरियर को नकद लेने की ज़रूरत नहीं होगी।",
        "ta": "முடிந்தது ✅ இங்கே செலுத்துங்கள்: {link} — செலுத்திய பின் கூரியர் பணம் வசூலிக்க மாட்டார்.",
    },
    "prepaid_not_allowed": {
        "en": "Online payment isn't available for this order. We can come again when cash is ready.",
        "hinglish": "Is order ke liye online payment available nahi hai. Cash ready hone par hum dobara aa sakte hain.",
        "hi": "इस ऑर्डर के लिए ऑनलाइन भुगतान उपलब्ध नहीं है। नकद तैयार होने पर हम दोबारा आ सकते हैं।",
        "ta": "இந்த ஆர்டருக்கு ஆன்லைன் கட்டணம் இல்லை. பணம் தயாரானதும் மீண்டும் வருகிறோம்.",
    },
    "already_prepaid": {
        "en": "This order is already set to online payment.",
        "hinglish": "Yeh order pehle se online payment pe hai.",
        "hi": "यह ऑर्डर पहले से ऑनलाइन भुगतान पर है।",
        "ta": "இந்த ஆர்டர் ஏற்கனவே ஆன்லைன் கட்டணத்தில் உள்ளது.",
    },
    "confirm_rto_not_ordered": {
        "en": "Sorry for the confusion. Sometimes someone at home places the order — this is a {item} from {brand}. If you're sure, I'll cancel the delivery and send it back. Shall I go ahead? (Yes/No)",
        "hinglish": "Pareshani ke liye sorry. Kabhi-kabhi ghar ka koi member order kar deta hai — yeh {brand} ka {item} hai. Agar aap sure hain, toh main delivery cancel karke wapas bhej dunga. Aage badhoon? (Haan/Nahi)",
        "hi": "असुविधा के लिए माफ़ी। कभी-कभी घर का कोई सदस्य ऑर्डर कर देता है — यह {brand} का {item} है। अगर आप पक्का हैं, तो मैं डिलीवरी रद्द करके इसे वापस भेज दूँगा। आगे बढ़ूँ? (हाँ/नहीं)",
        "ta": "குழப்பத்திற்கு மன்னிக்கவும். சில நேரம் வீட்டில் உள்ள ஒருவர் ஆர்டர் செய்திருக்கலாம் — இது {brand}-இன் {item}. உறுதியாக இருந்தால், டெலிவரியை ரத்து செய்து திருப்பி அனுப்புகிறேன். தொடரலாமா? (ஆம்/இல்லை)",
    },
    "confirm_rto_dont_want": {
        "en": "Okay. Shall I cancel the delivery and return the {item} to {brand}? If you change your mind, I can book a new delivery instead. (Yes/No)",
        "hinglish": "Theek hai. Kya main delivery cancel karke {item} ko {brand} ko wapas bhej doon? Mann badle toh nayi delivery bhi book kar sakte hain. (Haan/Nahi)",
        "hi": "ठीक है। क्या मैं डिलीवरी रद्द करके {item} को {brand} को वापस भेज दूँ? मन बदले तो नई डिलीवरी भी बुक कर सकते हैं। (हाँ/नहीं)",
        "ta": "சரி. டெலிவரியை ரத்து செய்து {item}-ஐ {brand}-க்கு திருப்பி அனுப்பலாமா? மனம் மாறினால் புதிய டெலிவரியும் பதிவு செய்யலாம். (ஆம்/இல்லை)",
    },
    "rto_done": {
        "en": "Done. We've cancelled the delivery and the order will go back to {brand}. Thank you.",
        "hinglish": "Ho gaya. Delivery cancel kar di hai aur order {brand} ko wapas jayega. Dhanyavaad.",
        "hi": "हो गया। डिलीवरी रद्द कर दी गई है और ऑर्डर {brand} को वापस जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. டெலிவரி ரத்து செய்யப்பட்டது, ஆர்டர் {brand}-க்கு திருப்பி அனுப்பப்படும். நன்றி.",
    },
    "keep_order": {
        "en": "No problem, we'll keep your order. When should we deliver? {options} — {slots}",
        "hinglish": "Theek hai, aapka order rakhte hain. Delivery kab karein? {options} — {slots}",
        "hi": "ठीक है, आपका ऑर्डर रखते हैं। डिलीवरी कब करें? {options} — {slots}",
        "ta": "சரி, உங்கள் ஆர்டரை வைத்திருக்கிறோம். எப்போது டெலிவரி செய்யலாம்? {options} — {slots}",
    },
    "no_promise": {
        "en": "Sorry, I can't change the price or payment terms of this order. I can arrange another delivery at a time that suits you, or return the order if you don't want it. What would you like?",
        "hinglish": "Sorry, main is order ki keemat ya payment terms nahi badal sakta. Aapke time pe dobara delivery karwa sakta hoon, ya agar nahi chahiye toh order wapas bhej sakta hoon. Kya karein?",
        "hi": "माफ़ कीजिए, मैं इस ऑर्डर की कीमत या भुगतान की शर्तें नहीं बदल सकता। आपके सुविधाजनक समय पर दोबारा डिलीवरी करवा सकता हूँ, या अगर आपको नहीं चाहिए तो ऑर्डर वापस भेज सकता हूँ। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், இந்த ஆர்டரின் விலையையோ கட்டண விதிமுறைகளையோ என்னால் மாற்ற முடியாது. உங்களுக்கு வசதியான நேரத்தில் மீண்டும் டெலிவரி செய்யலாம், அல்லது வேண்டாமெனில் ஆர்டரைத் திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "redirect": {
        "en": "I can only help with your {brand} delivery here.",
        "hinglish": "Main yahan sirf aapki {brand} delivery mein madad kar sakta hoon.",
        "hi": "मैं यहाँ सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकता हूँ।",
        "ta": "இங்கே உங்கள் {brand} டெலிவரி பற்றி மட்டுமே உதவ முடியும்.",
    },
    "steer_cod": {
        "en": "Would you like to pay online, or should we come again when cash is ready?",
        "hinglish": "Aap online pay karna chahenge, ya cash ready hone par hum dobara aayein?",
        "hi": "क्या आप ऑनलाइन भुगतान करना चाहेंगे, या नकद तैयार होने पर हम दोबारा आएँ?",
        "ta": "ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது பணம் தயாரானதும் மீண்டும் வரலாமா?",
    },
    "steer_refused": {
        "en": "Do you still want the order? I can book a new delivery, or return it.",
        "hinglish": "Kya aapko order abhi bhi chahiye? Main nayi delivery book kar sakta hoon, ya wapas bhej sakta hoon.",
        "hi": "क्या आपको ऑर्डर अब भी चाहिए? मैं नई डिलीवरी बुक कर सकता हूँ, या इसे वापस भेज सकता हूँ।",
        "ta": "இன்னும் ஆர்டர் வேண்டுமா? புதிய டெலிவரி பதிவு செய்யலாம், அல்லது திருப்பி அனுப்பலாம்.",
    },
    "abusive_close": {
        "en": "I'm sorry for the trouble. I'll stop here. If you need help with this delivery, reply HELP and our delivery desk will contact you.",
        "hinglish": "Pareshani ke liye sorry. Main yahin rukta hoon. Is delivery mein madad chahiye toh HELP likhiye, hamari delivery team aapse contact karegi.",
        "hi": "असुविधा के लिए माफ़ी। मैं यहीं रुकता हूँ। इस डिलीवरी में मदद चाहिए तो HELP लिखें, हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இத்துடன் நிறுத்துகிறேன். இந்த டெலிவரிக்கு உதவி தேவைப்பட்டால் HELP என்று பதில் அனுப்புங்கள், எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "opt_out_done": {
        "en": "You're unsubscribed. We won't message you again.",
        "hinglish": "Aapko list se hata diya gaya hai. Ab hum aapko message nahi bhejenge.",
        "hi": "आपको सूची से हटा दिया गया है। अब हम आपको मैसेज नहीं भेजेंगे।",
        "ta": "நீங்கள் விலகிவிட்டீர்கள். இனி உங்களுக்கு செய்தி அனுப்ப மாட்டோம்.",
    },
    "handoff_human": {
        "en": "I've asked our delivery desk to contact you. They'll reach out soon.",
        "hinglish": "Maine hamari delivery team ko aapse contact karne ko kaha hai. Woh jaldi sampark karenge.",
        "hi": "मैंने हमारी डिलीवरी टीम से आपसे संपर्क करने को कहा है। वे जल्द संपर्क करेंगे।",
        "ta": "எங்கள் டெலிவரி குழு உங்களைத் தொடர்பு கொள்ளும்படி கேட்டுள்ளேன். விரைவில் தொடர்பு கொள்வார்கள்.",
    },
    "reminder": {
        "en": "Reminder from Dellivery: please reply so we can deliver your {brand} order. {ask} Reply STOP to stop messages.",
        "hinglish": "Dellivery se reminder: aapke {brand} order ki delivery ke liye please reply kijiye. {ask} Messages band karne ke liye STOP likhein.",
        "hi": "Dellivery की ओर से रिमाइंडर: आपके {brand} ऑर्डर की डिलीवरी के लिए कृपया जवाब दें। {ask} मैसेज बंद करने के लिए STOP लिखें।",
        "ta": "Dellivery நினைவூட்டல்: உங்கள் {brand} ஆர்டரை டெலிவரி செய்ய பதில் அனுப்புங்கள். {ask} செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.",
    },
    "clarify_menu": {
        "en": "Sorry, I didn't get that. Reply with: 1 – book a delivery time, 2 – correct the address, 3 – pay online, 4 – return the order.",
        "hinglish": "Sorry, samajh nahi aaya. Reply kijiye: 1 – delivery ka time, 2 – address sahi karna, 3 – online payment, 4 – order wapas.",
        "hi": "माफ़ कीजिए, समझ नहीं पाया। जवाब में लिखें: 1 – डिलीवरी का समय, 2 – पता सुधारें, 3 – ऑनलाइन भुगतान, 4 – ऑर्डर वापस करें।",
        "ta": "மன்னிக்கவும், புரியவில்லை. பதில் அனுப்புங்கள்: 1 – டெலிவரி நேரம், 2 – முகவரி திருத்தம், 3 – ஆன்லைனில் செலுத்த, 4 – ஆர்டரைத் திருப்பி அனுப்ப.",
    },
    "answer_amount": {
        "en": "Your order ({brand}, {item}) is cash on delivery: ₹{amount}.",
        "hinglish": "Aapka order ({brand}, {item}) cash on delivery hai: ₹{amount}.",
        "hi": "आपका ऑर्डर ({brand}, {item}) कैश ऑन डिलीवरी है: ₹{amount}।",
        "ta": "உங்கள் ஆர்டர் ({brand}, {item}) கேஷ் ஆன் டெலிவரி: ₹{amount}.",
    },
    "answer_identity": {
        "en": "This is Dellivery, the delivery partner for your {brand} order ({item}).",
        "hinglish": "Yeh Dellivery hai — aapke {brand} order ({item}) ka delivery partner.",
        "hi": "यह Dellivery है — आपके {brand} ऑर्डर ({item}) का डिलीवरी पार्टनर।",
        "ta": "இது Dellivery — உங்கள் {brand} ஆர்டரின் ({item}) டெலிவரி நிறுவனம்.",
    },
    "answer_order": {
        "en": "It's your {brand} order: {item} (AWB {awb}).",
        "hinglish": "Yeh aapka {brand} order hai: {item} (AWB {awb}).",
        "hi": "यह आपका {brand} ऑर्डर है: {item} (AWB {awb})।",
        "ta": "இது உங்கள் {brand} ஆர்டர்: {item} (AWB {awb}).",
    },
    "answer_status": {
        "en": "The last delivery attempt didn't go through, so we're arranging a new one.",
        "hinglish": "Pichhli delivery attempt safal nahi hui, isliye hum nayi delivery set kar rahe hain.",
        "hi": "पिछली डिलीवरी की कोशिश सफल नहीं हुई, इसलिए हम नई डिलीवरी तय कर रहे हैं।",
        "ta": "கடைசி டெலிவரி முயற்சி வெற்றிபெறவில்லை, அதனால் புதிய டெலிவரியை ஏற்பாடு செய்கிறோம்.",
    },
    "write_pending": {
        "en": "Got it — I'm confirming this with our system. You'll get a confirmation here shortly.",
        "hinglish": "Theek hai — main ise system mein confirm kar raha hoon. Jaldi yahan confirmation milega.",
        "hi": "ठीक है — मैं इसे हमारे सिस्टम में पक्का कर रहा हूँ। जल्द ही यहाँ पुष्टि मिलेगी।",
        "ta": "சரி — இதை எங்கள் அமைப்பில் உறுதிப்படுத்துகிறேன். விரைவில் இங்கே உறுதிப்படுத்தல் வரும்.",
    },
    "write_failed": {
        "en": "Sorry, I couldn't update that right now. Our delivery desk will take it from here.",
        "hinglish": "Sorry, abhi yeh update nahi ho paaya. Hamari delivery team ise aage dekhegi.",
        "hi": "माफ़ कीजिए, अभी यह अपडेट नहीं हो पाया। हमारी डिलीवरी टीम इसे आगे देखेगी।",
        "ta": "மன்னிக்கவும், இப்போது இதைப் புதுப்பிக்க முடியவில்லை. எங்கள் டெலிவரி குழு இதைக் கவனித்துக்கொள்ளும்.",
    },
    "all_set": {
        "en": "You're all set. Reply here if anything changes.",
        "hinglish": "Sab set hai. Kuch badle toh yahan reply kijiye.",
        "hi": "सब तय है। कुछ बदले तो यहाँ जवाब दें।",
        "ta": "எல்லாம் தயார். ஏதாவது மாறினால் இங்கே பதில் அனுப்புங்கள்.",
    },
    "confirm_no": {
        "en": "Okay, what should I change?",
        "hinglish": "Theek hai, kya badalna hai?",
        "hi": "ठीक है, क्या बदलना है?",
        "ta": "சரி, எதை மாற்ற வேண்டும்?",
    },
    "shipment_closed": {
        "en": "This shipment is already being handled ({status}). Reply HELP if you need our delivery desk.",
        "hinglish": "Yeh shipment pehle se handle ho raha hai ({status}). Delivery team chahiye toh HELP likhiye.",
        "hi": "यह शिपमेंट पहले से संभाला जा रहा है ({status})। डिलीवरी टीम चाहिए तो HELP लिखें।",
        "ta": "இந்த ஷிப்மென்ட் ஏற்கனவே கையாளப்படுகிறது ({status}). உதவி தேவைப்பட்டால் HELP என்று அனுப்புங்கள்.",
    },
    "voice_script": {
        "en": "Hello, this is Dellivery calling about your {brand} order. Our courier could not complete your delivery. {menu}",
        "hinglish": "Namaste, Dellivery se call hai, aapke {brand} order ke baare mein. Hamara courier delivery nahi kar paaya. {menu}",
        "hi": "नमस्ते, Dellivery से कॉल है, आपके {brand} ऑर्डर के बारे में। हमारा कूरियर डिलीवरी नहीं कर पाया। {menu}",
        "ta": "வணக்கம், உங்கள் {brand} ஆர்டர் பற்றி Dellivery-யிலிருந்து அழைக்கிறோம். எங்கள் கூரியரால் டெலிவரி செய்ய முடியவில்லை. {menu}",
    },
    "voice_menu_day": {
        "en": "Press 1 for delivery {d1}. Press 2 for {d2}. Press 3 to talk to our team.",
        "hinglish": "{d1} delivery ke liye 1 dabaiye. {d2} ke liye 2 dabaiye. Team se baat karne ke liye 3 dabaiye.",
        "hi": "{d1} डिलीवरी के लिए 1 दबाइए। {d2} के लिए 2 दबाइए। टीम से बात करने के लिए 3 दबाइए।",
        "ta": "{d1} டெலிவரிக்கு 1 அழுத்தவும். {d2}-க்கு 2 அழுத்தவும். எங்கள் குழுவுடன் பேச 3 அழுத்தவும்.",
    },
    "voice_menu_slot": {
        "en": "Press 1 for morning, 2 for afternoon, 3 for evening.",
        "hinglish": "Subah ke liye 1, dopahar ke liye 2, shaam ke liye 3 dabaiye.",
        "hi": "सुबह के लिए 1, दोपहर के लिए 2, शाम के लिए 3 दबाइए।",
        "ta": "காலைக்கு 1, மதியத்திற்கு 2, மாலைக்கு 3 அழுத்தவும்.",
    },
    "voice_menu_address": {
        "en": "Press 1 and we will message you on chat to collect your address. Press 3 to talk to our team.",
        "hinglish": "1 dabaiye, hum chat pe aapka address lene ke liye message karenge. Team se baat karne ke liye 3 dabaiye.",
        "hi": "1 दबाइए, हम चैट पर आपका पता लेने के लिए मैसेज करेंगे। टीम से बात करने के लिए 3 दबाइए।",
        "ta": "1 அழுத்தவும், முகவரியைப் பெற சாட்டில் செய்தி அனுப்புவோம். எங்கள் குழுவுடன் பேச 3 அழுத்தவும்.",
    },
    "voice_menu_cod": {
        "en": "Press 1 to get a payment link on chat. Press 2 to choose a new delivery day. Press 3 to talk to our team.",
        "hinglish": "Chat pe payment link ke liye 1 dabaiye. Nayi delivery ke din ke liye 2 dabaiye. Team se baat karne ke liye 3 dabaiye.",
        "hi": "चैट पर पेमेंट लिंक के लिए 1 दबाइए। नई डिलीवरी का दिन चुनने के लिए 2 दबाइए। टीम से बात करने के लिए 3 दबाइए।",
        "ta": "சாட்டில் கட்டண இணைப்பு பெற 1 அழுத்தவும். புதிய டெலிவரி நாளைத் தேர்ந்தெடுக்க 2 அழுத்தவும். எங்கள் குழுவுடன் பேச 3 அழுத்தவும்.",
    },
}


def t(key: str, lang: str, **kw) -> str:
    table = T[key]
    s = table.get(lang) or table["en"]
    return s.format(**kw)
