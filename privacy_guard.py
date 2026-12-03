"""Local preflight checks to keep obvious student identifiers out of AI requests."""

from __future__ import annotations

import re
import unicodedata


_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", re.UNICODE)
_PHONE = re.compile(r"(?<!\d)(?:\+?372[\s().-]?)?(?:\d[\s().-]?){7,12}(?!\d)")
_ID_CODE = re.compile(r"(?<!\d)\d{11}(?!\d)")
_PERSONAL_DATA_MARKERS = re.compile(
    r"\b(?:"
    r"isikukood|sünniaeg|sündinud|telefon|telefoninumber|e-post|email|aadress|"
    r"diagnoos|haigus|ravim|terviseandmed|erivajadus|puue|lapsevanem|vanemad|"
    r"ema|isa|elukoht|kodune olukord"
    r")\b",
    re.IGNORECASE,
)
_NAMED_STUDENT = re.compile(
    r"\b(?:õpilase|lapse)\s+nimi\s*(?:on|:|=)\s*[A-ZÕÄÖÜŠŽ][\wÕÄÖÜŠŽõäöüšž-]*"
    r"|\b(?:õpilane|laps)\s+nimega\s+[A-ZÕÄÖÜŠŽ][\wÕÄÖÜŠŽõäöüšž-]*",
    re.IGNORECASE,
)
_ESTONIAN_NAME_CASES = ("ga", "le", "lt", "st", "ks", "ni", "l", "s", "t")


def contains_student_data(note: str, student_name: str = "", username: str = "") -> bool:
    """Detect known selected-student identifiers and common direct personal-data forms.

    This is a conservative heuristic, not general named-entity recognition. Teachers
    still need to keep indirect identifying details out of the free-text note.
    """
    normalized = unicodedata.normalize("NFKC", note)
    folded = normalized.casefold()

    for identifier in (student_name.strip(), username.strip()):
        if not identifier:
            continue
        escaped = re.escape(unicodedata.normalize("NFKC", identifier).casefold())
        suffixes = "|".join(_ESTONIAN_NAME_CASES)
        if re.search(rf"(?<!\w){escaped}(?:{suffixes})?(?!\w)", folded):
            return True

    return bool(
        _EMAIL.search(normalized)
        or _PHONE.search(normalized)
        or _ID_CODE.search(normalized)
        or _PERSONAL_DATA_MARKERS.search(normalized)
        or _NAMED_STUDENT.search(normalized)
    )
