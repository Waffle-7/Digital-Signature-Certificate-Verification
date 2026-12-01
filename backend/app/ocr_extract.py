from __future__ import annotations

import os
import re
import shutil
import statistics
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance

from app.pdf_ops import render_certificate_rgb, validate_issuer_certificate_upload
from app.text_normalize import (
    normalize_arabic_text,
    normalize_digits_to_ascii,
    normalize_gpa_value,
    normalize_student_id,
)

_reader_lock = threading.Lock()
_easyocr_reader = None

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_PROJECT_TESSDATA = _BACKEND_DIR / "tessdata"


def _resolve_tesseract_executable() -> str | None:
    env = os.environ.get("TESSERACT_CMD")
    if env and Path(env).is_file():
        return env
    found = shutil.which("tesseract")
    if found:
        return found
    win = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if win.is_file():
        return str(win)
    return None


def _pil_to_bgr(img: Image.Image):
    import cv2
    import numpy as np

    rgb = np.asarray(img.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _get_easyocr_reader():
    global _easyocr_reader
    with _reader_lock:
        if _easyocr_reader is None:
            import easyocr

            _easyocr_reader = easyocr.Reader(["ar", "en"], gpu=False, verbose=False)
        return _easyocr_reader


def _easyocr_detections(pil_img: Image.Image) -> list[tuple[Any, str, float]] | None:
    try:
        bgr = _pil_to_bgr(pil_img)
    except ImportError:
        return None
    try:
        reader = _get_easyocr_reader()
        det = reader.readtext(bgr, paragraph=False, detail=1)
    except Exception:
        return None
    if not det:
        return None
    return [(item[0], item[1], float(item[2])) for item in det]


def _tesseract_detections(pil_img: Image.Image) -> list[tuple[Any, str, float]]:
    import pytesseract

    exe = _resolve_tesseract_executable()
    if not exe:
        raise RuntimeError(
            "Tesseract OCR executable not found. Install Tesseract (e.g. winget install "
            "UB-Mannheim.TesseractOCR) or set TESSERACT_CMD to tesseract.exe."
        )
    pytesseract.pytesseract.tesseract_cmd = exe

    cfg_parts: list[str] = ["--oem", "1", "--psm", "3"]
    if _PROJECT_TESSDATA.is_dir() and list(_PROJECT_TESSDATA.glob("*.traineddata")):
        td_posix = _PROJECT_TESSDATA.resolve().as_posix()
        cfg_parts.append(f"--tessdata-dir {td_posix}")

    cfg = " ".join(cfg_parts)

    def run_lang(lang: str) -> dict[str, Any]:
        return pytesseract.image_to_data(
            pil_img,
            lang=lang,
            config=cfg,
            output_type=pytesseract.Output.DICT,
        )

    try:
        data = run_lang("ara+eng")
    except Exception:
        try:
            data = run_lang("ara")
        except Exception:
            data = run_lang("eng")

    rows: list[tuple[Any, str, float]] = []
    n = len(data["text"])
    for i in range(n):
        text = (data["text"][i] or "").strip()
        if not text:
            continue
        raw_conf = data["conf"][i]
        try:
            c = float(raw_conf)
        except (TypeError, ValueError):
            c = -1.0
        if c < 0:
            conf = 0.55
        else:
            conf = min(max(c / 100.0, 0.0), 1.0)
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        box = [
            [float(x), float(y)],
            [float(x + w), float(y)],
            [float(x + w), float(y + h)],
            [float(x), float(y + h)],
        ]
        rows.append((box, text, conf))
    return rows


def _enhance_image_for_ocr(pil_img: Image.Image) -> Image.Image:
    """Upscale slightly — excess sharpening hurts Arabic ligatures on some scans."""
    img = pil_img.convert("RGB")
    w, h = img.size
    target_min = 1650
    if min(w, h) < target_min:
        scale = target_min / float(min(w, h))
        img = img.resize(
            (max(1, int(w * scale)), max(1, int(h * scale))),
            Image.Resampling.LANCZOS,
        )
    img = ImageEnhance.Contrast(img).enhance(1.08)
    img = ImageEnhance.Sharpness(img).enhance(1.04)
    return img


def _crop_horizontal_band(pil_img: Image.Image, top_frac: float, bot_frac: float) -> Image.Image:
    """Focus OCR on a horizontal strip where recipient names usually sit."""
    img = pil_img.convert("RGB")
    w, h = img.size
    y0 = max(0, min(h - 2, int(h * top_frac)))
    y1 = max(y0 + 2, min(h, int(h * bot_frac)))
    return img.crop((0, y0, w, y1))


def _median_y(box: list[list[float]]) -> float:
    ys = [float(p[1]) for p in box]
    return statistics.median(ys) if ys else 0.0


def _median_x(box: list[list[float]]) -> float:
    xs = [float(p[0]) for p in box]
    return statistics.median(xs) if xs else 0.0


def _box_height(box: list[list[float]]) -> float:
    ys = [float(p[1]) for p in box]
    return max(ys) - min(ys) if ys else 12.0


def _merge_word_boxes_to_lines(
    items: list[tuple[Any, str, float]],
) -> list[tuple[list[list[float]], str, float]]:
    """Merge Tesseract word fragments that share one visual line (fixes broken Arabic names)."""
    if not items:
        return []
    heights = [_box_height(it[0]) for it in items]
    mh_raw = statistics.median(heights) if heights else 14.0
    mh = max(11.0, min(float(mh_raw), 42.0))
    y_tol = max(11.0, mh * 0.28)

    ordered = sorted(items, key=lambda it: (_median_y(it[0]), _median_x(it[0])))
    clusters: list[list[tuple[Any, str, float]]] = []
    for it in ordered:
        my = _median_y(it[0])
        if not clusters:
            clusters.append([it])
            continue
        prev_my = _median_y(clusters[-1][-1][0])
        if abs(my - prev_my) <= y_tol:
            clusters[-1].append(it)
        else:
            clusters.append([it])

    merged: list[tuple[list[list[float]], str, float]] = []
    for group in clusters:
        group.sort(key=lambda it: _median_x(it[0]))
        texts = [normalize_digits_to_ascii(g[1]).strip() for g in group if g[1].strip()]
        text = normalize_arabic_text(" ".join(texts))
        conf = sum(float(g[2]) for g in group) / len(group)
        xs: list[float] = []
        ys: list[float] = []
        for box, _, _ in group:
            for px, py in box:
                xs.append(float(px))
                ys.append(float(py))
        if not xs:
            continue
        union = [
            [min(xs), min(ys)],
            [max(xs), min(ys)],
            [max(xs), max(ys)],
            [min(xs), max(ys)],
        ]
        merged.append((union, text, conf))
    return merged


def _collect_detections(pil_img: Image.Image) -> tuple[list[tuple[Any, str, float]], str]:
    easy = _easyocr_detections(pil_img)
    if easy:
        return easy, "easyocr"
    tess = _tesseract_detections(pil_img)
    return tess, "tesseract"


_AR_NAME_TOKEN = re.compile(r"[\u0600-\u06FF]{2,}")
_GPA_LINE = re.compile(
    r"(المعدل(?:\s*التراكمي)?|التقدير\s*المعدل|(?:^|\s)GPA(?:\s*\(?[Cc]umulative\)?)?)[:\s۔ـ\-]*([0-9٠-٩.,]{1,8})",
    re.IGNORECASE,
)
_ID_LINE = re.compile(
    r"(?:الرقم\s*الجامعي|الرقم\s*الأكاديمي|رقم\s*الطالب|Student\s*(?:ID|Number)|ID\s*(?:Number)?)[:\s۔ـ\-]*([0-9٠-٩\s\-]{6,20})",
    re.IGNORECASE,
)
_NAME_LINE = re.compile(
    r"(?:اسم\s*الطالب(?:ة)?|الاسم\s*(?:الكامل)?|Student\s*Name|Name\s*(?:of\s*Student)?)[:\s۔ـ\-]*(.{2,200})",
    re.IGNORECASE,
)
_EN_STUDENT_NAME = re.compile(
    r"Student\s*Name\s*[:\s]+\s*([A-Za-z][A-Za-z\s.'\-]{2,100}?)(?:\s{2,}|Student\s*ID|National|$)",
    re.IGNORECASE,
)
_APP_TO_WHOM = re.compile(
    r"إلى\s*من\s*(يهمه|يهم)\s*الأمر|إلى\s*من\s*يطلع(?:ه|ها)|بحضور\s*السيد(?:ة)?",
    re.IGNORECASE,
)

# Boilerplate on Saudi / university certificates — never treat as the student's name.
_NAME_BOILERPLATE_SUBSTRINGS = (
    "المملكة",
    "السعودية",
    "العربية",
    "جامعة",
    "وزارة",
    "التعليم",
    "العالي",
    "شكر",
    "تقدير",
    "كلمة",
    "نشهد",
    "نشكر",
    "بحضور",
    "عمادة",
    "كلية",
    "قسم",
    "برنامج",
    "الرقم الجامعي",
    "المعدل",
    "التقدير",
    "التخصص",
    "التخرج",
    "التسجيل",
    "القبول",
    "عميد",
    "وكيل",
    "مسجل",
    "منحت",
    "منح",
    "تشهد",
    "أشهد",
    "قررت",
    "إنتظام",
    "إلى من يهمه",
    "يهمه الأمر",
    "بناءً",
    "نظراً",
    "وتقديراً",
    "Certificate",
    "Saudi",
    "Kingdom",
    "Arabia",
    "College",
    "University",
    "Certificate",
    "Dean",
    "Ministry",
    "Education",
    "Graduation",
    "Hereby",
    "certified",
    "conferred",
    "Bachelor",
    "Degree",
    "requirements",
    "recognition",
)


def _line_contains_boilerplate(line: str) -> bool:
    ln = line.strip()
    return any(b in ln for b in _NAME_BOILERPLATE_SUBSTRINGS)


def _line_is_university_noise(line: str) -> bool:
    """Fragments like 'أم القرى جامعة' are institution labels, not student names."""
    ln = normalize_arabic_text(line)
    if "جامعة" in ln:
        return True
    if "القرى" in ln and len(ln) < 40:
        return True
    return False


def _arabic_token_count(line: str) -> int:
    parts = re.split(r"[\s،؛,.]+", normalize_arabic_text(line))
    return sum(1 for p in parts if p and re.search(r"[\u0600-\u06FF]", p))


def _line_person_name_score(line: str) -> float:
    """Higher is better for 'full person name' vs header fragments."""
    ln = normalize_arabic_text(line)
    if len(ln) < 7:
        return -999.0
    if _line_contains_boilerplate(ln):
        return -800.0
    if _line_is_university_noise(ln):
        return -780.0
    nd = sum(c.isdigit() for c in ln)
    if nd > max(2, len(ln) // 8):
        return -700.0
    ar = sum(1 for c in ln if "\u0600" <= c <= "\u06FF")
    ar_ratio = ar / max(len(ln), 1)
    if ar_ratio < 0.72:
        return -600.0
    wc = _arabic_token_count(ln)
    if wc < 2:
        return -400.0 + min(len(ln), 30) * 0.1
    if wc > 10:
        return -100.0
    score = ar_ratio * 100.0 + wc * 25.0 + min(len(ln), 80) * 0.15
    if re.search(r"\b(?:bin|bint|ibn|abu)\b", ln, re.IGNORECASE):
        score += 15
    return score


def _best_name_line_from_rows(lines: list[str]) -> str:
    scored: list[tuple[float, str]] = []
    for ln in lines:
        ln_n = normalize_arabic_text(ln)
        sc = _line_person_name_score(ln_n)
        if sc > -300:
            scored.append((sc, ln_n))
    scored.sort(key=lambda t: t[0], reverse=True)
    return scored[0][1] if scored else ""


def _name_after_to_whom_marker(lines: list[str]) -> str:
    for i, ln in enumerate(lines):
        if _APP_TO_WHOM.search(normalize_arabic_text(ln)):
            for cand in lines[i + 1 : min(i + 5, len(lines))]:
                c = normalize_arabic_text(cand)
                if not c:
                    continue
                sc = _line_person_name_score(c)
                if sc > -250:
                    return c
    return ""


_SID_MARKER = re.compile(r"(?:Student\s*ID|student\s*id|الرقم\s*الجامعي)", re.I)
_CONF_UPON = re.compile(r"conferred\s+upon", re.I)


def _name_before_student_id(lines: list[str]) -> str:
    """Bilingual templates often put the graduate Arabic line immediately above Student ID."""
    for i, ln in enumerate(lines):
        if _SID_MARKER.search(ln):
            best = ""
            best_sc = -999.0
            for j in range(max(0, i - 10), i):
                raw = lines[j].strip()
                if not raw:
                    continue
                sc = _line_person_name_score(normalize_arabic_text(raw))
                if sc > best_sc:
                    best_sc = sc
                    best = normalize_arabic_text(raw)
            if best_sc > -280:
                return best
    return ""


def _name_after_conferred(lines: list[str]) -> str:
    for i, ln in enumerate(lines):
        if _CONF_UPON.search(ln):
            best = ""
            best_sc = -999.0
            for j in range(i, min(i + 5, len(lines))):
                raw = lines[j].strip()
                if not raw:
                    continue
                sc = _line_person_name_score(normalize_arabic_text(raw))
                if sc > best_sc:
                    best_sc = sc
                    best = normalize_arabic_text(raw)
            if best_sc > -280:
                return best
    return ""


def _avg_confidence(items: list[tuple[Any, str, float]]) -> float:
    if not items:
        return 0.0
    return sum(float(x[2]) for x in items) / len(items)


def _joined_sorted_lines(items: list[tuple[Any, str, float]]) -> str:
    merged = _merge_word_boxes_to_lines(items)

    def sort_key(it):
        box = it[0]
        ys = [float(p[1]) for p in box]
        xs = [float(p[0]) for p in box]
        return (sum(ys) / max(len(ys), 1), sum(xs) / max(len(xs), 1))

    texts = [it[1].strip() for it in sorted(merged, key=sort_key) if it[1].strip()]
    return "\n".join(texts)


def _latin_holder_name(lines: list[str]) -> str:
    """Prefer ALL-CAPS / Title-case Latin blocks common on bilingual UQU certificates."""
    noise = {
        "FULL TIME",
        "GRADUATION CERTIFICATE",
        "MINISTRY OF EDUCATION",
        "STUDENT ID",
        "NATIONAL ID",
        "KINGDOM OF SAUDI ARABIA",
        "UMM AL QURA UNIVERSITY",
        "HERE BY IT IS CERTIFIED THAT",
    }
    for ln in lines:
        s = " ".join(ln.split()).strip()
        if len(s) < 8 or len(s) > 96:
            continue
        if not re.fullmatch(r"[A-Za-z][A-Za-z\s.'-]{6,94}", s):
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        up = re.sub(r"\s+", " ", s.upper())
        if any(up.startswith(x) for x in noise):
            continue
        caps_like = sum(1 for p in parts if p and (p[0].isupper()))
        if caps_like >= len(parts):
            return s
    return ""


def _arabic_name_before_role(lines: list[str]) -> str:
    """Patterns like '… الطالبة منح' on bilingual layouts."""
    pat = re.compile(r"^([\u0600-\u06FF][\u0600-\u06FF\s]{4,100}?)\s+(?:الطالبة|الطالب)\s")
    for ln in lines:
        m = pat.match(normalize_arabic_text(ln.strip()))
        if m:
            cand = normalize_arabic_text(m.group(1))
            if cand and not _line_contains_boilerplate(cand) and not _line_is_university_noise(cand):
                return cand
    return ""


def _extract_name(full_text: str, lines: list[str]) -> str:
    latin = _latin_holder_name(lines)
    if latin:
        return latin

    flat = full_text.replace("\n", " ")
    m = _NAME_LINE.search(flat)
    if m:
        cand = normalize_arabic_text(m.group(1))
        if cand and not _line_contains_boilerplate(cand):
            return cand

    for line in lines:
        em = _EN_STUDENT_NAME.search(line)
        if em:
            eng = em.group(1).strip()
            if len(eng) >= 5 and eng.lower() not in {"student", "full time"}:
                return eng

    ar_role = _arabic_name_before_role(lines)
    if ar_role:
        return ar_role

    for line in lines:
        lm = _NAME_LINE.search(line)
        if lm:
            cand = normalize_arabic_text(lm.group(1))
            if cand and not _line_contains_boilerplate(cand):
                return cand

    after = _name_after_to_whom_marker(lines)
    if after:
        return after

    sid_ctx = _name_before_student_id(lines)
    if sid_ctx:
        return sid_ctx

    conf_ctx = _name_after_conferred(lines)
    if conf_ctx:
        return conf_ctx

    best_line = _best_name_line_from_rows(lines)
    if best_line:
        return best_line

    candidates: list[str] = []
    blob = full_text.replace("\n", " ")
    for mat in _AR_NAME_TOKEN.finditer(blob):
        chunk = normalize_arabic_text(mat.group(0))
        if len(chunk) < 6:
            continue
        if not re.fullmatch(r"[\u0600-\u06FF\s]+", chunk.strip()):
            continue
        if re.search(r"\d{5,}", chunk):
            continue
        if _line_contains_boilerplate(chunk):
            continue
        if _arabic_token_count(chunk) < 2:
            continue
        candidates.append(chunk)
    candidates.sort(key=len, reverse=True)
    return candidates[0] if candidates else ""


def _extract_id(full_text: str) -> str:
    flat = full_text.replace("\n", " ")
    m = _ID_LINE.search(flat)
    if m:
        return normalize_student_id(m.group(1))
    nums = re.findall(r"\b\d{8,12}\b", normalize_digits_to_ascii(full_text))
    return nums[0] if nums else ""


def _extract_gpa(full_text: str) -> str | None:
    flat = full_text.replace("\n", " ")
    m = _GPA_LINE.search(flat)
    if m:
        return normalize_gpa_value(m.group(2))
    for token in re.findall(r"\d+[.,]\d{2}", normalize_digits_to_ascii(flat)):
        g = normalize_gpa_value(token)
        if g is not None:
            return g
    return None


@dataclass
class OcrExtractResult:
    student_name: str
    student_id: str
    gpa: str | None
    confidence_avg: float
    ocr_raw_text: str
    warnings: list[str]


def extract_certificate_fields(raw: bytes, filename: str = "") -> OcrExtractResult:
    validate_issuer_certificate_upload(raw, filename)
    pil_img = render_certificate_rgb(raw, filename, zoom=3.0)
    pil_img = _enhance_image_for_ocr(pil_img)
    try:
        detections, engine = _collect_detections(pil_img)
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(
            "OCR engine failed. Install Tesseract and Arabic/English traineddata in backend/tessdata, "
            "or (Python 3.11/3.12) pip install easyocr opencv-python-headless."
        ) from e

    lines = _joined_sorted_lines(detections).split("\n") if detections else []
    full_text = "\n".join(lines)

    name_band_img = _crop_horizontal_band(pil_img, 0.34, 0.58)
    band_lines: list[str] = []
    try:
        band_det, _ = _collect_detections(name_band_img)
        band_lines = _joined_sorted_lines(band_det).split("\n") if band_det else []
    except Exception:
        band_lines = []

    band_text = "\n".join(band_lines)
    name_guess = _extract_name(band_text, band_lines)
    if not name_guess.strip():
        name_guess = _extract_name(full_text, lines)

    id_guess = _extract_id(full_text)
    gpa_guess = _extract_gpa(full_text)

    warnings: list[str] = []
    warnings.append(f"OCR engine: {engine}.")
    if engine == "tesseract" and not list(_PROJECT_TESSDATA.glob("ara.traineddata")):
        warnings.append(
            "Arabic tessdata missing in backend/tessdata; download ara.traineddata for better UQU certificate accuracy."
        )
    if not name_guess:
        warnings.append(
            "Arabic name could not be read reliably from this layout — "
            "please enter it manually (common when text is stylized or embedded as artwork)."
        )
    if not id_guess:
        warnings.append("Could not confidently detect student ID; please edit manually.")
    if not gpa_guess:
        warnings.append("Could not confidently detect GPA; add manually if required.")

    conf = _avg_confidence(detections)
    if conf < 0.45:
        warnings.append("Low average OCR confidence — verify all fields before signing.")

    raw_preview = full_text[:4000]
    if len(full_text) > 4000:
        raw_preview += "\n…"

    return OcrExtractResult(
        student_name=name_guess or "",
        student_id=id_guess or "",
        gpa=gpa_guess,
        confidence_avg=round(conf, 4),
        ocr_raw_text=raw_preview,
        warnings=warnings,
    )
