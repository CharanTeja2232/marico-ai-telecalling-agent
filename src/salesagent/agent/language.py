"""Session language policy (ADR-007, refined after Phase 0 L4).

The session language changes only on an explicit request (`set_language`), or after
`language_switch_turns` consecutive retailer turns in another enabled language. Turns
that are too short, or only brand names and numbers, don't vote: in Phase 0 "5." was
detected as Gujarati and "Parachute." as English, and the call flipped language.
"""

from __future__ import annotations

import re

from salesagent.agent.numbers import UNIT_WORDS, numbers_in, tokens

# Words from the catalogue's product names and packs: saying a product name tells us nothing
# about the speaker's language ("Set Wet hair gel 250 grams" flipped a Hindi call in Phase 0).
BRAND_WORDS = {"marico", "parachute", "saffola", "livon", "set", "wet", "nihar", "naturals", "gold", "oats",
               "masala", "active", "advansed", "jasmine", "aloe", "vera", "coconut", "oil", "serum", "honey",
               "peanut", "butter", "hair", "gel", "cream", "deodorant", "ml", "kg", "g", "gram", "grams", "l",
               "litre", "liter"}
# Romanised Hindi typed in text mode would otherwise look like English.
_ROMAN_HINDI = {"haan", "han", "nahi", "nahin", "bhej", "bhejo", "kar", "karo", "dijiye", "hai", "hain", "ke",
                "ki", "ka", "mein", "chahiye", "theek", "thik", "ji", "aap", "kya", "abhi", "wala", "wale", "bas",
                "itna", "aur", "bhai", "dena", "dedo", "lena"}


def detect_text_language(text: str) -> str | None:
    """Best guess for typed text (voice uses the speech-to-text language instead)."""
    if re.search(r"[ఀ-౿]", text):
        return "te-IN"
    if re.search(r"[ऀ-ॿ]", text):
        return "hi-IN"
    words = tokens(text)
    if not words:
        return None
    if sum(w in _ROMAN_HINDI for w in words) >= 2:
        return "hi-IN"
    return "en-IN" if re.search(r"[a-zA-Z]", text) else None


def counts_as_vote(text: str, min_words: int) -> bool:
    """Short turns and brand/number-only turns say nothing about the speaker's language."""
    words = [w for w in tokens(text) if w not in BRAND_WORDS and w not in UNIT_WORDS and not w.isdigit()]
    words = [w for w in words if not numbers_in(w)]
    return len(tokens(text)) >= min_words and len(words) >= 2


def next_language(current: str, streak: tuple[str | None, int], detected: str | None, text: str, *,
                  enabled: set[str], switch_turns: int, min_words: int) -> tuple[str | None, tuple[str | None, int]]:
    """Returns (new language or None, updated streak)."""
    if not detected or detected == current or detected not in enabled or not counts_as_vote(text, min_words):
        return None, (None, 0) if detected == current else streak
    lang, count = streak
    count = count + 1 if lang == detected else 1
    if count >= switch_turns:
        return detected, (None, 0)
    return None, (detected, count)
