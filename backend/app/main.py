from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from app.crypto_ops import (
    build_plaintext_binding,
    dump_private_key_pem,
    dump_public_key_pem,
    encrypt_and_sign_binding,
    generate_rsa_keypair,
    load_private_key,
    load_public_key,
    parse_binding_plaintext,
    student_text_sha256,
    verify_signature_and_decrypt,
)
from app.ocr_extract import extract_certificate_fields
from app.pdf_ops import (
    EMBEDDED_PROOF_NAME,
    coerce_certificate_upload_to_pdf,
    embed_proof_and_qr,
    envelope_from_proof_dict,
    pdf_first_page_phash,
    read_embedded_proof,
)
from app.schemas import ExtractResponse, IssueResponse, PreviewResponse, StudentFields, VerifyResponse

VERIFY_UNSUPPORTED_NOT_PDF = (
    "Unsupported file: verification only accepts a genuine PDF certificate "
    "(not .exe, .txt, images, or a non-PDF file renamed to .pdf)."
)
VERIFY_CORRUPT_OR_UNREADABLE_PDF = (
    "Could not read this file as a PDF (it may be corrupted or not a PDF). "
    "Upload the signed certificate exactly as issued (.pdf)."
)

DEFAULT_KEYS_DIR = Path(__file__).resolve().parent.parent / "keys"

app = FastAPI(title="UQU Certificate Security API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("UQU_CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _resolve_private_key_path() -> Path:
    p = os.environ.get("UQU_PRIVATE_KEY_PATH")
    return Path(p) if p else DEFAULT_KEYS_DIR / "private.pem"


def _resolve_public_key_path() -> Path:
    p = os.environ.get("UQU_PUBLIC_KEY_PATH")
    return Path(p) if p else DEFAULT_KEYS_DIR / "public.pem"


def ensure_demo_keys() -> None:
    priv_path = _resolve_private_key_path()
    pub_path = _resolve_public_key_path()
    if priv_path.is_file() and pub_path.is_file():
        return
    DEFAULT_KEYS_DIR.mkdir(parents=True, exist_ok=True)
    priv, pub = generate_rsa_keypair()
    priv_path.write_bytes(dump_private_key_pem(priv))
    pub_path.write_bytes(dump_public_key_pem(pub))


@app.on_event("startup")
def _startup() -> None:
    ensure_demo_keys()


# Ensures keys exist when importing without ASGI lifespan (e.g. bare TestClient usage).
ensure_demo_keys()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/extract", response_model=ExtractResponse)
async def extract_student_fields(file: UploadFile = File(...)) -> ExtractResponse:
    """
    OCR (Arabic + English via EasyOCR) over the first PDF page or a raster certificate image.
    Returned fields should be reviewed by the issuer before signing.
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload")

    try:
        result = extract_certificate_fields(raw, file.filename or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCR failed: {e}") from e

    return ExtractResponse(
        student_name=result.student_name,
        student_id=result.student_id,
        gpa=result.gpa,
        confidence_avg=result.confidence_avg,
        ocr_raw_text=result.ocr_raw_text,
        warnings=result.warnings,
    )


@app.post("/api/preview", response_model=PreviewResponse)
async def preview_hashes(
    file: UploadFile = File(...),
    student_json: str = Form(...),
) -> PreviewResponse:
    """Compute T-hash and layout pHash without signing (for issuer UI step 2)."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload")

    try:
        pdf_bytes = coerce_certificate_upload_to_pdf(raw, file.filename or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        fields = json.loads(student_json)
        student = StudentFields.model_validate(fields)
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"Invalid student_json: {e}") from e

    sf = student.model_dump(exclude_none=True)
    layout_phash = pdf_first_page_phash(pdf_bytes)
    return PreviewResponse(
        text_sha256=student_text_sha256(sf),
        layout_phash=layout_phash,
    )


@app.post("/api/issue")
async def issue_certificate(
    file: UploadFile = File(...),
    student_json: str = Form(...),
) -> Response:
    """
    Accepts a certificate PDF or image; coerces images to a single-page PDF internally.
    Returns the signed PDF with an embedded proof file and an on‑certificate QR code
    (bottom-right pocket). Layout hashing masks that region so issuance stays consistent.
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload")

    try:
        pdf_bytes = coerce_certificate_upload_to_pdf(raw, file.filename or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        fields = json.loads(student_json)
        student = StudentFields.model_validate(fields)
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"Invalid student_json: {e}") from e

    sf = student.model_dump(exclude_none=True)
    layout_phash = pdf_first_page_phash(pdf_bytes)

    plaintext = build_plaintext_binding(student_fields=sf, layout_phash_hex=layout_phash)
    priv = load_private_key(str(_resolve_private_key_path()))
    envelope = encrypt_and_sign_binding(plaintext=plaintext, private_key=priv)
    qr_payload = envelope.to_qr_dict()

    try:
        out_pdf = embed_proof_and_qr(pdf_bytes, qr_payload=qr_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"PDF processing failed: {e}") from e

    meta = IssueResponse(
        message="Issued signed PDF with AES-GCM binding and RSA signature.",
        text_sha256=student_text_sha256(sf),
        layout_phash=layout_phash,
        embedded_filename=EMBEDDED_PROOF_NAME,
    )
    return Response(
        content=out_pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="certificate_signed.pdf"',
            "X-UQU-Meta-JSON": meta.model_dump_json(),
            "X-UQU-Text-SHA256": student_text_sha256(sf),
            "X-UQU-Layout-pHash": layout_phash,
        },
    )


@app.post("/api/verify", response_model=VerifyResponse)
async def verify_certificate(file: UploadFile = File(...)) -> VerifyResponse:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload")

    # Require PDF magic bytes — do not trust filename alone (e.g. .txt renamed to .pdf).
    if not raw.startswith(b"%PDF"):
        return VerifyResponse(genuine=False, detail=VERIFY_UNSUPPORTED_NOT_PDF)

    try:
        proof = read_embedded_proof(raw)
        envelope = envelope_from_proof_dict(proof)
    except FileNotFoundError:
        return VerifyResponse(
            genuine=False,
            detail="No embedded proof attachment found on this PDF.",
        )
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        return VerifyResponse(
            genuine=False,
            detail=f"Malformed embedded proof: {e}",
        )
    except Exception:
        return VerifyResponse(genuine=False, detail=VERIFY_CORRUPT_OR_UNREADABLE_PDF)

    pub = load_public_key(str(_resolve_public_key_path()))
    try:
        decrypted = verify_signature_and_decrypt(envelope=envelope, public_key=pub)
        binding = parse_binding_plaintext(decrypted)
    except ValueError as e:
        return VerifyResponse(genuine=False, detail=str(e))

    expected_text = binding["text_sha256"]
    expected_layout = binding["layout_phash"]
    sf = binding["student_fields"]
    doc_text_sha = student_text_sha256(sf)
    try:
        doc_layout_phash = pdf_first_page_phash(raw)
    except Exception:
        return VerifyResponse(genuine=False, detail=VERIFY_CORRUPT_OR_UNREADABLE_PDF)

    text_ok = doc_text_sha == expected_text
    layout_ok = doc_layout_phash == expected_layout

    genuine = text_ok and layout_ok
    parts = []
    if not text_ok:
        parts.append(
            "Mismatch in signed text/content (the student data digest does not match — "
            "words or fields may have been edited)."
        )
    if not layout_ok:
        parts.append(
            "Mismatch in layout/structure (the first-page visual fingerprint does not match — "
            "design, stamps, or formatting may have been altered)."
        )
    detail = (
        "Document is genuine. RSA signature verified; AES-GCM binding decrypted successfully."
        if genuine
        else "Verification failed: " + " ".join(parts)
    )

    return VerifyResponse(
        genuine=genuine,
        detail=detail,
        text_sha256_expected=expected_text,
        layout_phash_expected=expected_layout,
        text_sha256_document=doc_text_sha,
        layout_phash_document=doc_layout_phash,
    )
