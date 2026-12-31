"""Languages Flitli understands, and the codes each service uses for them.

Codes inside Flitli are ISO 639 codes ("hi", "ta", "kok"). Sarvam uses
BCP-47 codes with the region ("hi-IN"). Legacy endpoints use "od-IN"
for Odia while the realtime endpoint uses "or-IN"."""

from __future__ import annotations

# The 22 languages of the Eighth Schedule of the Constitution of India.
INDIAN: dict[str, str] = {
    "as": "Assamese",
    "bn": "Bengali",
    "brx": "Bodo",
    "doi": "Dogri",
    "gu": "Gujarati",
    "hi": "Hindi",
    "kn": "Kannada",
    "ks": "Kashmiri",
    "kok": "Konkani",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mni": "Manipuri",
    "mr": "Marathi",
    "ne": "Nepali",
    "or": "Odia",
    "pa": "Punjabi",
    "sa": "Sanskrit",
    "sat": "Santali",
    "sd": "Sindhi",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
}

NATIVE_NAMES = {
    "as": "অসমীয়া", "bn": "বাংলা", "brx": "बड़ो", "doi": "डोगरी", "gu": "ગુજરાતી",
    "hi": "हिन्दी", "kn": "ಕನ್ನಡ", "ks": "کٲشُر", "kok": "कोंकणी", "mai": "मैथिली",
    "ml": "മലയാളം", "mni": "ꯃꯤꯇꯩꯂꯣꯟ", "mr": "मराठी", "ne": "नेपाली", "or": "ଓଡ଼ିଆ",
    "pa": "ਪੰਜਾਬੀ", "sa": "संस्कृतम्", "sat": "ᱥᱟᱱᱛᱟᱲᱤ", "sd": "سنڌي",
    "ta": "தமிழ்", "te": "తెలుగు", "ur": "اردو",
}

OTHER: dict[str, str] = {
    "en": "English",
    "ar": "Arabic",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "ja": "Japanese",
    "ko": "Korean",
    "pt": "Portuguese",
    "ru": "Russian",
    "zh": "Chinese",
}

ALL: dict[str, str] = {**INDIAN, **OTHER}

AUTO = {"", "auto", "detect", "unknown"}


class LanguageError(ValueError):
    pass


def normalize(code: str | None) -> str:
    """"hi", "HI", "hi-IN", "hi_IN" -> "hi"; "od-IN" -> "or"; "", "auto" -> "".
    Language names work too: "Tamil" -> "ta"."""
    raw = (code or "").strip().lower().replace("_", "-")
    if raw in AUTO:
        return ""
    for iso, name in ALL.items():
        if raw == name.lower() or raw == NATIVE_NAMES.get(iso):
            return iso
    base = raw.split("-")[0]
    if base == "od":
        base = "or"
    if not base.isalpha() or not 2 <= len(base) <= 3:
        raise LanguageError(f"unknown language {code!r}: use a code such as hi, ta, bn, en, or auto")
    return base


def name(code: str | None) -> str:
    iso = normalize(code)
    return ALL.get(iso, iso)


def is_indian(code: str | None) -> bool:
    return normalize(code) in INDIAN


def to_sarvam(code: str | None) -> str:
    """ISO code -> Sarvam code. Unknown or empty -> "unknown" (Sarvam detects it)."""
    iso = normalize(code)
    if iso == "or":
        return "od-IN"
    if iso in INDIAN or iso == "en":
        return f"{iso}-IN"
    return "unknown"


def from_sarvam(code: str | None) -> str:
    """Sarvam code -> ISO code; "unknown" or None -> ""."""
    try:
        return normalize(code)
    except LanguageError:
        return ""


# Unicode blocks of Indian scripts. Devanagari is shared by Hindi, Marathi,
# Nepali, Konkani, Maithili, Sanskrit, Bodo and Dogri: it maps to Hindi.
_SCRIPTS: tuple[tuple[int, int, str], ...] = (
    (0x0900, 0x097F, "hi"),
    (0x0980, 0x09FF, "bn"),
    (0x0A00, 0x0A7F, "pa"),
    (0x0A80, 0x0AFF, "gu"),
    (0x0B00, 0x0B7F, "or"),
    (0x0B80, 0x0BFF, "ta"),
    (0x0C00, 0x0C7F, "te"),
    (0x0C80, 0x0CFF, "kn"),
    (0x0D00, 0x0D7F, "ml"),
    (0x0600, 0x06FF, "ur"),
    (0xABC0, 0xABFF, "mni"),
    (0x1C50, 0x1C7F, "sat"),
)


def guess(text: str) -> str:
    """The language of typed text, from the script most of its letters use.
    Latin script returns "" (English and romanized Hindi look the same)."""
    votes: dict[str, int] = {}
    for ch in text:
        point = ord(ch)
        for low, high, iso in _SCRIPTS:
            if low <= point <= high:
                votes[iso] = votes.get(iso, 0) + 1
                break
    return max(votes, key=votes.__getitem__) if votes else ""


# "Opening Excel", said when an app opens with no model call. Written by the
# maintainers, not yet checked by native speakers. Others hear the app's name.
OPENING = {
    "en": "Opening {app}", "hi": "{app} खुल रहा है", "gu": "{app} ખુલી રહ્યું છે", "bn": "{app} খুলছে",
    "mr": "{app} उघडत आहे", "pa": "{app} ਖੁੱਲ੍ਹ ਰਿਹਾ ਹੈ", "or": "{app} ଖୋଲୁଛି", "ta": "{app} திறக்கிறது",
    "te": "{app} తెరుచుకుంటోంది", "kn": "{app} ತೆರೆಯುತ್ತಿದೆ", "ml": "{app} തുറക്കുന്നു",
    "ur": "{app} کھل رہا ہے", "ne": "{app} खुल्दैछ",
}


# Also not yet checked by native speakers, like the yes/no words and the question below.
SEARCHING = {"en": "Searching Google for {app}", "hi": "गूगल पर {app} खोज रहा हूँ", "gu": "ગૂગલમાં {app} શોધી રહ્યો છું",
    "bn": "গুগলে {app} খুঁজছি", "mr": "गूगलवर {app} शोधत आहे", "ta": "கூகுளில் {app} தேடுகிறேன்",
    "te": "గూగుల్\u200cలో {app} వెతుకుతున్నాను", "kn": "ಗೂಗಲ್\u200cನಲ್ಲಿ {app} ಹುಡುಕುತ್ತಿದ್ದೇನೆ",
    "ml": "ഗൂഗിളിൽ {app} തിരയുന്നു", "pa": "ਗੂਗਲ 'ਤੇ {app} ਲੱਭ ਰਿਹਾ ਹਾਂ", "or": "ଗୁଗୁଲରେ {app} ଖୋଜୁଛି",
    "ur": "گوگل پر {app} تلاش کر رہا ہوں", "ne": "गुगलमा {app} खोज्दै छु",
}


# "Google" as written in SEARCHING -> the same for YouTube
YOUTUBE = (("Google", "YouTube"), ("गूगल", "यूट्यूब"), ("गुगल", "युट्युब"), ("ગૂગલ", "યુટ્યુબ"), ("গুগল", "ইউটিউব"),
           ("கூகுளில்", "யூடியூபில்"), ("గూగుల్", "యూట్యూబ్"), ("ಗೂಗಲ್", "ಯೂಟ್ಯೂಬ್"), ("ഗൂഗിളിൽ", "യൂട്യൂബിൽ"),
           ("ਗੂਗਲ", "ਯੂਟਿਊਬ"), ("ଗୁଗୁଲ", "ୟୁଟ୍ୟୁବ"), ("گوگل", "یوٹیوب"))


def searching(query: str, code: str | None = "", youtube: bool = False) -> str:
    line = SEARCHING.get(normalize(code) or "en", "Google: {app}")
    for google, tube in YOUTUBE if youtube else ():
        line = line.replace(google, tube)
    return line.format(app=query)


def opening(app: str, code: str | None = "") -> str:
    return OPENING.get(normalize(code) or "en", "{app}").format(app=app)


# Spoken or typed answers to a yes/no question, in the languages people mix.
YES_WORDS = {
    "y", "yes", "yeah", "yep", "ok", "okay", "sure", "haan", "han", "ha", "haa", "ji", "theek", "thik",
    "हाँ", "हां", "हा", "जी", "ठीक", "हो", "હા", "હાં", "ਹਾਂ", "হ্যাঁ", "হাঁ", "ହଁ", "ஆம்", "ஆமா", "ama", "aam",
    "అవును", "avunu", "ಹೌದು", "houdu", "അതെ", "athe", "hoy", "hya", "ہاں",
    "ਹਾਂਜੀ", "haanji", "hanji", "होय", "ஆமாம்", "aama", "aamaam", "howdu",
}
NO_WORDS = {
    "don't", "dont", "not", "never", "cancel", "stop", "wait", "but", "except",
    "નહિ", "નહી", "ન", "રોકો", "રહેવા", "પણ", "રદ", "થોભો", "रुको", "रद्द", "लेकिन", "परंतु",
    "n", "no", "nope", "nahi", "nahin", "na", "mat", "नहीं", "नही", "ना", "मत", "ના", "નહીં", "ਨਹੀਂ", "না",
    "ନା", "இல்லை", "illa", "illai", "కాదు", "వద్దు", "ಬೇಡ", "ಇಲ್ಲ", "വേണ്ട", "ഇല്ല", "nako", "नको", "نہیں",
    "नाही", "नका", "नकोस", "थांब", "थांबा", "নাহ", "থামো", "থামুন", "বাতিল", "வேண்டாம்",
    "வேணாம்", "இல்ல", "நிறுத்து", "vendam", "venam", "లేదు", "వద్దండి", "ఆగు", "ఆగండి", "ఆపు",
    "ఆపండి", "vaddu", "ಬೇಡಿ", "ಅಲ್ಲ", "ನಿಲ್ಲಿ", "ನಿಲ್ಲಿಸಿ", "beda", "അല്ല", "അരുത്", "നിർത്തൂ",
    "venda", "ਨਹੀ", "ਨਾ", "ਰੁਕੋ", "ਰੱਦ", "ନାହିଁ", "ନୁହେଁ", "ଥାଉ", "نہ", "مت",
    "رکو", "নহয়", "নালাগে", "होइन", "पर्दैन", "nathi",
}


# Other ways to agree, only as a short answer ("कर दो", "go ahead").
YES_PHRASES = ("do it", "go ahead", "replace", "replace it", "correct", "right", "kar do", "kar dijiye", "karo", "kari do",
               "kari dyo", "kari nakho", "barabar", "sahi", "bilkul", "कर दो", "कर दीजिए", "करो", "बदल दो", "सही", "बिल्कुल",
               "बिलकुल", "કરી દો", "કરી નાખો", "કરો", "બદલી દો", "બરાબર", "સાચું", "ਕਰ ਦਿਓ", "করুন", "করো", "செய்யுங்கள்",
               "చేయండి", "ಮಾಡಿ", "ചെയ്യൂ", "करा", "କରନ୍ତୁ", "کر دو",
               "ঠিক আছে", "করে দাও", "করে দিন", "ठीक आहे", "चालेल", "करून टाका", "करून द्या", "சரி", "பண்ணுங்க",
               "సరే", "చెయ్యండి", "ಸರಿ", "ശരി", "ചെയ്തോളൂ", "କରିଦିଅନ୍ତୁ", "ٹھیک ہے", "کر دیں", "کر دیجیے")


# Asked before Excel cells that hold something are replaced.
REPLACE = {
    "en": 'Replace what is in {place} of "{book}"?', "hi": '"{book}" के {place} में जो लिखा है, उसे बदल दूँ?',
    "gu": '"{book}" ના {place} માં જે લખેલું છે તે બદલી દઉં?',
    "bn": '"{book}"-এর {place}-এ যা লেখা আছে, সেটা বদলে দেব?',
    "mr": '"{book}" मधील {place} मध्ये जे लिहिले आहे ते बदलू का?',
    "ta": '"{book}" இல் {place} இல் உள்ளதை மாற்றட்டுமா?',
    "te": '"{book}" లో {place} లో ఉన్నదాన్ని మార్చనా?',
    "kn": '"{book}" ನ {place} ನಲ್ಲಿ ಇರುವುದನ್ನು ಬದಲಾಯಿಸಲೇ?',
    "ml": '"{book}" ലെ {place} ൽ ഉള്ളത് മാറ്റട്ടേ?',
    "pa": '"{book}" ਦੇ {place} ਵਿੱਚ ਜੋ ਲਿਖਿਆ ਹੈ, ਉਸਨੂੰ ਬਦਲ ਦਿਆਂ?',
    "or": '"{book}" ର {place} ରେ ଯାହା ଲେଖା ଅଛି, ତାହା ବଦଳାଇଦେବି କି?',
    "ur": '"{book}" کے {place} میں جو لکھا ہے، کیا اسے بدل دوں؟',
    "ne": '"{book}" को {place} मा लेखिएको कुरा बदलूँ?',
}


def replace_question(place: str, book: str, code: str | None = "") -> str:
    try:
        code = normalize(code)
    except LanguageError:
        code = "en"
    return REPLACE.get(code, REPLACE["en"]).format(place=place, book=book)


def is_yes(text: str) -> bool:
    """True when the answer says yes and nothing in it says no."""
    words = {w.strip(".,!?।॥،۔؟\"'") for w in text.lower().replace("’", "'").split()}
    if words & NO_WORDS:
        return False
    short = " ".join(w for w in (x.strip(".,!?।॥،۔؟\"'") for x in text.lower().split()) if w)
    return bool(words & YES_WORDS) or (len(short.split()) <= 4 and any(f" {p} " in f" {short} " for p in YES_PHRASES))
