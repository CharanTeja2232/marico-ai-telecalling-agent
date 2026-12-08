"""Find the quantities a retailer said, in digits or number words (Hindi, English, Telugu).

Used by the confirmation "content" check and quantity reconfirmation (build-plan §7, §7b).
Saaras writes most spoken numbers as digits, but leaves English number words as words in
codemix mode (Phase 0), so words matter. Coverage of Hindi and Telugu words is deliberately
partial (1-20 and round numbers): a missed word is caught by the meaning check instead.

Some number words double as ordinary words: "दो" (two / "give", as in "भेज दो"), "do",
"ek" (one / "a"), "saath" (sixty / "with"). Those count only when followed by a unit word.
"""

from __future__ import annotations

import re

_EN_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
            "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
            "ninety": 90}

WORDS: dict[str, int] = {w: i for i, w in enumerate(_EN_ONES)} | _EN_TENS | {"hundred": 100, "dozen": 12}
WORDS |= {  # Hindi, Devanagari
    "एक": 1, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5, "छह": 6, "छः": 6, "छे": 6, "सात": 7, "आठ": 8, "नौ": 9,
    "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16,
    "सत्रह": 17, "अठारह": 18, "उन्नीस": 19, "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50,
    "साठ": 60, "सत्तर": 70, "अस्सी": 80, "नब्बे": 90, "सौ": 100, "दर्जन": 12,
}
WORDS |= {  # Hindi, romanised
    "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "saat": 7, "aath": 8, "nau": 9,
    "das": 10, "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16,
    "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20, "pachchis": 25, "tees": 30, "chalis": 40,
    "pachas": 50, "pachaas": 50, "sattar": 70, "assi": 80, "nabbe": 90, "sau": 100, "darjan": 12,
}
WORDS |= {  # Telugu
    "ఒకటి": 1, "రెండు": 2, "మూడు": 3, "నాలుగు": 4, "ఐదు": 5, "ఆరు": 6, "ఏడు": 7, "ఎనిమిది": 8, "తొమ్మిది": 9,
    "పది": 10, "పదిహేను": 15, "ఇరవై": 20, "ముప్పై": 30, "నలభై": 40, "యాభై": 50, "వంద": 100,
}
AMBIGUOUS = {"दो": 2, "do": 2, "ek": 1, "saath": 60}
UNIT_WORDS = {"piece", "pieces", "pc", "pcs", "pack", "packs", "packet", "packets", "bottle", "bottles", "box",
              "boxes", "litre", "liter", "kg", "पीस", "पैक", "पैकेट", "बोतल", "बॉक्स", "लीटर", "पीसुलु", "పీసులు",
              "ప్యాక్‌లు", "ప్యాకెట్లు", "dabba", "peti"}

# Devanagari letters and signs, but not the danda "।" / "॥" (U+0964-5): speech-to-text ends Hindi sentences
# with it, and "10।" read as one token hid the number (Phase 5 harness finding).
_TOKEN = re.compile(r"[\wऀ-ॣ०-ॿఀ-౿]+(?:[.,]\d+)*")


def tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text or "")]


def numbers_in(text: str) -> list[int | float]:
    """Quantities mentioned, in order. "twenty five" -> 25; "1,408" -> 1408; "2.5" -> 2.5 (decimals are
    kept: truncating them let "2.5" pass as 2, review P6)."""
    toks = tokens(text)
    found: list[int | float] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if re.fullmatch(r"\d+(?:,\d+)*(?:\.\d+)?", t):
            value = float(t.replace(",", ""))
            found.append(int(value) if value.is_integer() else value)
        elif t in _EN_TENS and nxt in WORDS and 0 < WORDS[nxt] < 10:
            found.append(_EN_TENS[t] + WORDS[nxt])
            i += 1
        elif t in WORDS:
            found.append(WORDS[t])
        elif t in AMBIGUOUS and nxt in UNIT_WORDS:
            found.append(AMBIGUOUS[t])
        i += 1
    return found
