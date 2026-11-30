"""Speaking the cockpit's Hindi replies: romanised Hinglish -> Devanagari, for Kokoro's Hindi voice.

The cockpit writes its Hindi replies in Latin script ("AC chalu kar diya."), mixed with English car words. The
Hindi voice (Kokoro, lang "h", espeak-ng Hindi G2P) reads Devanagari as Hindi, Latin words as English and digits
as Hindi numbers, so the Hindi words are mapped to Devanagari and the English words are left as they are.

HINDI covers every Hindi word in the cockpit's reply templates (frontend/src: state/car.ts, App.tsx,
lib/shortcuts.ts, lib/ambient.ts, lib/useFatigueGuard.ts). backend/scripts/prerender_voice.py lists any Hindi
reply word missing from it.
"""
from __future__ import annotations

import re

HINDI = {
    "aage": "आगे", "aane": "आने", "aap": "आप", "aapka": "आपका", "aapke": "आपके", "aapki": "आपकी", "aaram": "आराम",
    "aarti": "आरती", "aasmani": "आसमानी", "aawaz": "आवाज़", "awaaz": "आवाज़", "aaya": "आया", "ab": "अब",
    "abhi": "अभी", "agla": "अगला", "andar": "अंदर", "aur": "और", "baaki": "बाकी", "baarish": "बारिश", "baat": "बात",
    "bachega": "बचेगा", "badhao": "बढ़ाओ", "bahar": "बाहर", "baingani": "बैंगनी", "bana": "बना", "band": "बंद",
    "bas": "बस", "behti": "बहती", "bhakti": "भक्ति", "bhi": "भी", "bika": "बिका", "boliye": "बोलिए",
    "bolu": "बोलूँ", "bolun": "बोलूँ", "boloon": "बोलूँ", "bolunga": "बोलूँगा", "bolungi": "बोलूँगी",
    "bolta": "बोलता", "bolti": "बोलती", "chahiye": "चाहिए", "chal": "चल", "chala": "चला", "chalaiye": "चलाइए",
    "chalao": "चलाओ", "chalega": "चलेगा", "chalo": "चलो", "chalte": "चलते", "chalu": "चालू", "daal": "डाल",
    "daaliye": "डालिए", "daalo": "डालो", "darwaze": "दरवाज़े", "das": "दस", "dekh": "देख", "dhaba": "ढाबा",
    "dhabe": "ढाबे", "dhamaal": "धमाल", "dheema": "धीमा", "dheere": "धीरे", "dhyaan": "ध्यान", "di": "दी",
    "dikha": "दिखा", "diya": "दिया", "diye": "दिए", "do": "दो", "door": "दूर", "gaadi": "गाड़ी", "gaana": "गाना",
    "gaane": "गाने", "garam": "गरम", "garmi": "गर्मी", "gaya": "गया", "gaye": "गए", "ghante": "घंटे", "ghar": "घर",
    "gulabi": "गुलाबी", "gulaabi": "गुलाबी", "gulaabhi": "गुलाबी", "haan": "हाँ", "hai": "है", "hain": "हैं",
    "halki": "हल्की", "hari": "हरी", "hawa": "हवा", "hil": "हिल", "hisaab": "हिसाब", "ho": "हो", "hoon": "हूँ",
    "hui": "हुई", "hum": "हम", "jaana": "जाना", "jab": "जब", "jagah": "जगह", "jaise": "जैसे", "jala": "जला",
    "jayegi": "जाएगी", "josh": "जोश", "kaat": "काट", "kab": "कब", "kahan": "कहाँ", "kahu": "कहूँ", "kahun": "कहूँ",
    "kahoon": "कहूँ", "kam": "कम", "kar": "कर", "karke": "करके", "karo": "करो", "karte": "करते", "karun": "करूँ",
    "karunga": "करूँगा", "karwani": "करवानी", "ke": "के", "keemat": "कीमत", "khol": "खोल", "kholna": "खोलना",
    "kholo": "खोलो", "ki": "की", "kijiye": "कीजिए", "kitna": "कितना", "ko": "को", "koi": "कोई", "kuch": "कुछ",
    "kya": "क्या", "laal": "लाल", "lag": "लग", "laga": "लगा", "lagao": "लगाओ", "lagbhag": "लगभग",
    "lagega": "लगेगा", "lagenge": "लगेंगे", "le": "ले", "lene": "लेने", "leti": "लेती", "lijiye": "लीजिए",
    "liye": "लिए", "lo": "लो", "maaf": "माफ़", "mahaul": "माहौल", "mai": "मैं", "main": "मैं", "mat": "मत",
    "mein": "में", "mil": "मिल", "mila": "मिला", "naachengi": "नाचेंगी", "nahi": "नहीं", "namaste": "नमस्ते",
    "narangi": "नारंगी", "neeli": "नीली", "paas": "पास", "paaya": "पाया", "paaye": "पाए", "par": "पर",
    "pata": "पता", "pe": "पे", "peeche": "पीछे", "peeli": "पीली", "pehchaan": "पहचान", "pehle": "पहले",
    "phir": "फिर", "pichla": "पिछला", "poochungi": "पूछूँगी", "poori": "पूरी", "purane": "पुराने",
    "purani": "पुरानी", "raasta": "रास्ता", "raaste": "रास्ते", "raha": "रहा", "rahe": "रहे", "rahi": "रही",
    "rang": "रंग", "rokiye": "रोकिए", "roshni": "रोशनी", "rukein": "रुकें", "ruki": "रुकी", "saaf": "साफ़",
    "saans": "साँस", "saari": "सारी", "saath": "साथ", "sab": "सब", "sadak": "सड़क", "safed": "सफ़ेद",
    "sakti": "सकती", "samajh": "समझ", "satrangi": "सतरंगी", "se": "से", "shaant": "शांत", "sheesha": "शीशा",
    "shuru": "शुरू", "subah": "सुबह", "sunehri": "सुनहरी", "taazi": "ताज़ी", "tak": "तक", "tarah": "तरह",
    "tez": "तेज़", "thak": "थक", "thanda": "ठंडा", "thandi": "ठंडी", "theek": "ठीक", "thoda": "थोड़ा",
    "thodi": "थोड़ी", "toh": "तो", "tum": "तुम", "wala": "वाला", "wale": "वाले", "wali": "वाली",
    "wapas": "वापस", "waqt": "वक़्त", "ya": "या", "yaadein": "यादें", "ye": "ये",
}
# Also English words: on their own they do not make a sentence Hindi ("Door unlocked", "Do not disturb").
AMBIGUOUS = {"ab", "band", "bas", "bana", "chal", "das", "di", "do", "door", "hari", "ho", "hum", "le", "lo", "main",
             "mai", "mat", "par", "pe", "se", "tum", "ya", "ye", "dekh", "lag", "mil", "rang", "tak", "toh"}

WORD = re.compile(r"[A-Za-z]+")
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def is_hindi(text: str, lang: str | None = None) -> bool:
    """Whether the reply should be spoken in the Hindi voice. `lang` is the cockpit's reply language, when known."""
    if DEVANAGARI.search(text):
        return True
    if lang == "en":  # an English reply naming a Hindi thing ("Navigating to the nearest dhaba")
        return False
    words = [w.lower() for w in WORD.findall(text)]
    hindi = [w for w in words if w in HINDI]
    if any(w not in AMBIGUOUS for w in hindi):
        return True
    # A short Hindi reply made only of shared words ("Indicator band."), when the cockpit says it is Hindi.
    return lang == "hi" and bool(hindi) and len(hindi) * 4 >= len(words)


def to_devanagari(text: str) -> str:
    """Hindi words -> Devanagari; English words, numbers and punctuation unchanged."""
    return WORD.sub(lambda m: HINDI.get(m.group().lower(), m.group()), text)
