"""Language-code normalization.

Equivalent codes are folded to one ISO 639-2/B value so that, for example,
``ja``, ``jpn`` and ``JPN`` match. Unknown codes are kept as they are, and a
missing tag becomes ``und``. ``und`` is an ordinary value: nothing here
guesses what an untagged track contains.
"""

from __future__ import annotations

# ISO 639-1 -> 639-2/B for the languages most often seen in media files,
# plus 639-2/T terminology codes that differ from the bibliographic code.
_ALIASES = {
    "ar": "ara", "bg": "bul", "ca": "cat", "cs": "cze", "ces": "cze", "da": "dan",
    "de": "ger", "deu": "ger", "el": "gre", "ell": "gre", "en": "eng", "es": "spa",
    "et": "est", "fa": "per", "fas": "per", "fi": "fin", "fr": "fre", "fra": "fre",
    "he": "heb", "hi": "hin", "hr": "hrv", "hu": "hun", "id": "ind", "is": "ice",
    "isl": "ice", "it": "ita", "ja": "jpn", "ko": "kor", "lt": "lit", "lv": "lav",
    "ms": "may", "msa": "may", "nb": "nob", "nl": "dut", "nld": "dut", "nn": "nno",
    "no": "nor", "pl": "pol", "pt": "por", "ro": "rum", "ron": "rum", "ru": "rus",
    "sk": "slo", "slk": "slo", "sl": "slv", "sr": "srp", "sv": "swe", "ta": "tam",
    "te": "tel", "th": "tha", "tl": "tgl", "tr": "tur", "uk": "ukr", "vi": "vie",
    "zh": "chi", "zho": "chi", "cy": "wel", "cym": "wel", "eu": "baq", "eus": "baq",
    "hy": "arm", "hye": "arm", "ka": "geo", "kat": "geo", "mk": "mac", "mkd": "mac",
    "sq": "alb", "sqi": "alb", "bo": "tib", "bod": "tib", "my": "bur", "mya": "bur",
}

UNDETERMINED = "und"


def normalize_language(value: object) -> str:
    """Return a normalized language code; ``und`` when missing or blank."""
    if value is None:
        return UNDETERMINED
    text = str(value).strip().lower()
    if not text:
        return UNDETERMINED
    # Tags such as "en-US" or "pt-BR": keep the primary subtag.
    primary = text.replace("_", "-").split("-", 1)[0]
    return _ALIASES.get(primary, primary)
