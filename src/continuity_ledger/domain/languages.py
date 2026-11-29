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


# English (and a few native) language names, for reading a language from a track title
# when the language tag is missing. Only used for untagged (und) tracks.
LANGUAGE_NAMES = {
    "english": "eng", "japanese": "jpn", "spanish": "spa", "espanol": "spa", "español": "spa",
    "castellano": "spa", "latino": "spa", "french": "fre", "français": "fre", "francais": "fre",
    "german": "ger", "deutsch": "ger", "italian": "ita", "italiano": "ita", "portuguese": "por",
    "português": "por", "portugues": "por", "russian": "rus", "chinese": "chi", "mandarin": "chi",
    "cantonese": "chi", "korean": "kor", "arabic": "ara", "hindi": "hin", "dutch": "dut",
    "polish": "pol", "turkish": "tur", "swedish": "swe", "norwegian": "nor", "danish": "dan",
    "finnish": "fin", "thai": "tha", "vietnamese": "vie", "indonesian": "ind", "hebrew": "heb",
    "greek": "gre", "czech": "cze", "hungarian": "hun", "romanian": "rum", "ukrainian": "ukr",
    "malay": "may", "tagalog": "tgl", "filipino": "fil", "bokmal": "nob", "bokmål": "nob",
    "nynorsk": "nno",
}

# Codes that name the same language for matching a tag against a title.
_SAME = {"nob": "nor", "nno": "nor"}


def same_language(a: str, b: str) -> bool:
    """True when two normalized codes name the same language (``nob`` and ``nor``)."""
    return _SAME.get(a, a) == _SAME.get(b, b)

_NAME_BY_CODE = {}
for _name, _code in LANGUAGE_NAMES.items():
    _NAME_BY_CODE.setdefault(_code, _name)


def language_from_title(title: str | None) -> str | None:
    """Language code when a title starts with a language name, e.g. "English", "English 5.1",
    "Japanese (Original)". Returns None when the title does not clearly name one."""
    if not title:
        return None
    import re
    match = re.match(r"\s*[\[(]?\s*([^\W\d_]+)", title)
    if not match:
        return None
    return LANGUAGE_NAMES.get(match.group(1).casefold())


def language_name(code: str) -> str | None:
    name = _NAME_BY_CODE.get(code)
    return name.capitalize() if name else None
