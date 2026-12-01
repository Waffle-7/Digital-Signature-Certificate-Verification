from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import imagehash
import qrcode
from PIL import Image, ImageDraw

from app.crypto_ops import SignedEnvelope

EMBEDDED_PROOF_NAME = "uqu_cert_proof.json"

_OFFICE_EXTENSIONS = frozenset(
    {
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".rtf",
        ".odt",
        ".ods",
        ".odp",
    }
)

_ISSUER_UPLOAD_UNSUPPORTED = (
    "Unsupported file format. Upload a PDF or a clear certificate image (PNG, JPEG, or WebP). "
    "Word/Excel/PowerPoint files are not supported — use Export / Save as PDF in Office."
)


def validate_issuer_certificate_upload(raw: bytes, filename: str = "") -> None:
    """
    Reject unsupported issuer uploads before OCR or PDF conversion.
    Raises ValueError with an end-user-oriented English message.
    """
    ext = Path(filename or "").suffix.lower()
    if ext in _OFFICE_EXTENSIONS:
        raise ValueError(
            f"Word and Office files ({ext}) cannot be processed here. "
            "Export the document as PDF (File -> Save As -> PDF), or upload a PNG/JPEG scan of the certificate."
        )

    if raw.startswith(b"PK\x03\x04"):
        raise ValueError(
            "This file looks like a ZIP-based Office document (for example .docx / .xlsx). "
            "Only PDF or certificate images are supported — export to PDF and upload that file."
        )

    if len(raw) >= 8 and raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError(
            "Legacy Office format (.doc / .xls) is not supported. Open it in Office, export as PDF, then upload."
        )

    if raw.startswith(b"MZ"):
        raise ValueError(
            "Executable files (.exe) cannot be uploaded here. Use a PDF export or a PNG/JPEG scan of the certificate."
        )

    if raw.startswith(b"%PDF"):
        return

    kind = sniff_document_kind(raw, filename)
    if kind in ("png", "jpeg", "webp"):
        return

    _issuer_allowed_ext = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".webp"})
    if ext and ext not in _issuer_allowed_ext:
        raise ValueError(
            f'Unsupported file extension "{ext}". Only .pdf, .png, .jpg, .jpeg, or .webp can be used for signing.'
        )

    if ext == ".pdf":
        raise ValueError(
            "This file is not a valid PDF (it does not contain PDF data). "
            "If you used Word, use Save As / Export to PDF and upload the result."
        )

    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
    except OSError as e:
        raise ValueError(_ISSUER_UPLOAD_UNSUPPORTED) from e


# Placement: bottom-right pocket. PyMuPDF uses top-left–style page coords (y grows downward).
# Fraction = gap from the **bottom** edge of the page to the QR box bottom.
_QR_BR_INSET_RIGHT_FRAC = 0.038
_QR_BR_INSET_BOTTOM_FRAC = 0.15
_QR_BR_SIDE_FRAC = 0.11


def sniff_document_kind(raw: bytes, filename: str = "") -> str:
    if raw.startswith(b"%PDF"):
        return "pdf"
    if raw.startswith(b"\x89PNG"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if raw.startswith(b"RIFF") and len(raw) >= 12 and raw[8:12] == b"WEBP":
        return "webp"
    ext = Path(filename or "").suffix.lower()
    return {".pdf": "pdf", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}.get(
        ext, "unknown"
    )


def render_certificate_rgb(raw: bytes, filename: str = "", zoom: float = 2.5) -> Image.Image:
    """First PDF page or raster image as RGB (OCR / previews)."""
    kind = sniff_document_kind(raw, filename)
    if kind == "pdf":
        return _render_pdf_first_page_rgb(raw, zoom)
    try:
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except OSError as e:
        raise ValueError("Unsupported or corrupted certificate bytes") from e


def image_bytes_to_pdf(image_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    doc = fitz.open()
    try:
        page = doc.new_page(width=w, height=h)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        page.insert_image(page.rect, stream=buf.getvalue())
        return doc.tobytes()
    finally:
        doc.close()


def certificate_qr_rect_page(page_rect: fitz.Rect) -> fitz.Rect:
    """
    PDF page coordinates (PyMuPDF: y increases downward; page_rect.y0 is the top edge).
    Bottom-right clear area above the footer / date line.
    """
    r = page_rect.normalize()
    w = r.width
    h = r.height

    sid = min(w * _QR_BR_SIDE_FRAC, h * (_QR_BR_SIDE_FRAC * 1.35))
    sid = max(42.0, sid)

    bx1 = r.x1 - w * _QR_BR_INSET_RIGHT_FRAC
    bx0 = bx1 - sid
    by1 = r.y1 - h * _QR_BR_INSET_BOTTOM_FRAC
    by0 = by1 - sid

    qr = fitz.Rect(bx0, by0, bx1, by1)

    clipped = qr & r
    if clipped.is_empty:
        return qr.normalize()

    clipped = clipped.normalize()
    if clipped.width <= 4 or clipped.height <= 4:
        return clipped
    cw, ch = clipped.width, clipped.height
    shrink = sid / max(cw, ch)
    cx = clipped.x0 + cw / 2.0
    cy = clipped.y0 + ch / 2.0
    ws = cw * shrink
    hs = ch * shrink
    return fitz.Rect(cx - ws / 2, cy - hs / 2, cx + ws / 2, cy + hs / 2)


def coerce_certificate_upload_to_pdf(raw: bytes, filename: str = "") -> bytes:
    validate_issuer_certificate_upload(raw, filename)
    kind = sniff_document_kind(raw, filename)
    if kind == "pdf":
        return raw
    if kind in ("png", "jpeg", "webp", "unknown"):
        try:
            return image_bytes_to_pdf(raw)
        except OSError as e:
            raise ValueError("Could not decode certificate image") from e
    raise ValueError(f"Unsupported certificate format ({kind})")


def _render_pdf_first_page_rgb(pdf_bytes: bytes, zoom: float) -> Image.Image:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = doc.load_page(0)
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


def _whiten_pdf_rect_on_pil_rgb(
    img: Image.Image,
    *,
    rect_pdf: fitz.Rect,
    zoom: float,
) -> None:
    """Erase the QR ROI (flat white) so layout hashing ignores barcode pixels."""
    r = rect_pdf * fitz.Matrix(zoom, zoom)
    x0 = max(0, int(math.floor(min(r.x0, r.x1))))
    y0 = max(0, int(math.floor(min(r.y0, r.y1))))
    x1 = min(img.width, int(math.ceil(max(r.x0, r.x1))))
    y1 = min(img.height, int(math.ceil(max(r.y0, r.y1))))
    if x0 >= x1 or y0 >= y1:
        return
    ImageDraw.Draw(img).rectangle((x0, y0, x1, y1), fill=(255, 255, 255))


def _layout_fingerprint_config() -> tuple[float, str, int]:
    """
    Tune layout tamper sensitivity via env (same values required at issue and verify).

    UQU_LAYOUT_HASH_MODE:
      phash — default perceptual hash (fairly forgiving of tiny visual noise).
      dhash — difference hash; often reacts to smaller local edits than phash.
      sha256 — digest of raw rendered RGB pixels at UQU_LAYOUT_RENDER_ZOOM (strict).

    UQU_LAYOUT_RENDER_ZOOM — rasterization scale before hashing (higher = finer detail).

    UQU_LAYOUT_HASH_SIZE — phash/dhash matrix side (only phash/dhash); 8 is default,
      larger values (e.g. 12–16) add bits and usually increase sensitivity.

    Changing any of these after issuing certificates breaks verification unless you keep
    the old settings when verifying archived documents.
    """
    zoom = float(os.environ.get("UQU_LAYOUT_RENDER_ZOOM", "2.0"))
    mode = os.environ.get("UQU_LAYOUT_HASH_MODE", "phash").strip().lower()
    size = int(os.environ.get("UQU_LAYOUT_HASH_SIZE", "8"))
    zoom = max(0.5, min(zoom, 8.0))
    size = max(4, min(size, 16))
    return zoom, mode, size


def pdf_first_page_phash(pdf_bytes: bytes, zoom: float | None = None) -> str:
    """
    Fingerprint of the first PDF page (field name stays layout_phash in the binding).

    When zoom is omitted, uses UQU_LAYOUT_RENDER_ZOOM and UQU_LAYOUT_HASH_MODE.
    """
    z_default, mode, hash_size = _layout_fingerprint_config()
    z = z_default if zoom is None else zoom

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = doc.load_page(0)
        qr_rect_pdf = certificate_qr_rect_page(page.rect)
        mat = fitz.Matrix(z, z)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()

    im2 = img.copy()
    _whiten_pdf_rect_on_pil_rgb(im2, rect_pdf=qr_rect_pdf, zoom=z)

    if mode == "phash":
        return str(imagehash.phash(im2, hash_size=hash_size))
    if mode == "dhash":
        return str(imagehash.dhash(im2, hash_size=hash_size))
    if mode == "sha256":
        return hashlib.sha256(im2.tobytes()).hexdigest()
    raise ValueError(
        f"Unknown UQU_LAYOUT_HASH_MODE={mode!r}; use phash, dhash, or sha256."
    )


def embed_proof_and_qr(
    pdf_bytes: bytes,
    *,
    qr_payload: dict[str, Any],
) -> bytes:
    """
    Attach cryptographic proof and draw the QR on page 0 in the bottom-right pocket.
    The QR region is omitted from layout fingerprinting (masked to white during hashing).
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        proof_bytes = json.dumps(qr_payload, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )

        for i in range(doc.embfile_count() - 1, -1, -1):
            info = doc.embfile_info(i)
            if info and info.get("filename") == EMBEDDED_PROOF_NAME:
                doc.embfile_del(i)

        doc.embfile_add(
            EMBEDDED_PROOF_NAME,
            proof_bytes,
            filename=EMBEDDED_PROOF_NAME,
            ufilename=EMBEDDED_PROOF_NAME,
            desc="UQU certificate cryptographic proof",
        )

        qr_str = json.dumps(qr_payload, separators=(",", ":"), ensure_ascii=False)
        qr_img = qrcode.make(
            qr_str,
            border=2,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
        ).convert("RGB")
        buf = io.BytesIO()
        qr_img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        page0 = doc.load_page(0)
        qr_rect = certificate_qr_rect_page(page0.rect)
        page0.insert_image(qr_rect, stream=png_bytes, keep_proportion=False)

        return doc.tobytes()
    finally:
        doc.close()


def read_embedded_proof(pdf_bytes: bytes) -> dict[str, Any]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        for i in range(doc.embfile_count()):
            info = doc.embfile_info(i)
            if info and info.get("filename") == EMBEDDED_PROOF_NAME:
                data = doc.embfile_get(i)
                return json.loads(data.decode("utf-8"))
    finally:
        doc.close()
    raise FileNotFoundError(f"Embedded file {EMBEDDED_PROOF_NAME} not found")


def envelope_from_proof_dict(d: dict[str, Any]) -> SignedEnvelope:
    return SignedEnvelope.from_qr_dict(d)
