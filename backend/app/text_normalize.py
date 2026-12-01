from __future__ import annotations

import re
import unicodedata

_AR_DIGITS = str.maketrans("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669", "0123456789")
_EXT_DIGITS = str.maketrans("\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9", "0123456789")


def normalize_arabic_text(s: str) -> str:
    """Unicode NFKC, strip tatweel, collapse whitespace — stabilizes OCR noise for hashing."""
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("\u0640", "")  # tatweel
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_digits_to_ascii(s: str) -> str:
    if not s:
        return ""
    s = s.translate(_AR_DIGITS).translate(_EXT_DIGITS)
    return s.replace("\u066b", ".").replace("\u066c", ",").replace("\u061b", "").replace("٫", ".").replace("،", ",")


def normalize_student_id(s: str) -> str:
    digits = re.sub(r"\D", "", normalize_digits_to_ascii(s or ""))
    return digits


def normalize_gpa_value(s: str | None) -> str | None:
    """Parse GPA to a fixed two-decimal string for stable T-Hash inclusion."""
    if not s or not str(s).strip():
        return None
    text = normalize_digits_to_ascii(str(s).strip()).replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    val = float(m.group(1))
    if val > 7:
        return None
    val = min(max(val, 0.0), 5.0)
    return f"{val:.2f}"
