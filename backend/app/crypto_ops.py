from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.text_normalize import normalize_arabic_text, normalize_gpa_value, normalize_student_id


def normalized_student_fields_dict(student_fields: dict[str, Any]) -> dict[str, Any]:
    """Canonical student record for hashing / binding (Arabic + digit normalization)."""
    extra = dict(sorted((student_fields.get("extra") or {}).items()))
    out: dict[str, Any] = {
        "student_name": normalize_arabic_text(student_fields.get("student_name", "")),
        "student_id": normalize_student_id(student_fields.get("student_id", "")),
        "extra": extra,
    }
    raw_gpa = student_fields.get("gpa")
    ng = normalize_gpa_value(str(raw_gpa)) if raw_gpa not in (None, "") else None
    if ng:
        out["gpa"] = ng
    return out


def canonical_student_json(student_fields: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 JSON for hashing (sorted keys, compact separators)."""
    norm = normalized_student_fields_dict(student_fields)
    payload: dict[str, Any] = {
        "student_name": norm["student_name"],
        "student_id": norm["student_id"],
        "extra": norm["extra"],
    }
    if norm.get("gpa"):
        payload["gpa"] = norm["gpa"]
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def student_text_sha256(student_fields: dict[str, Any]) -> str:
    return sha256_hex(canonical_student_json(student_fields))


def generate_rsa_keypair(bits: int = 2048) -> tuple[rsa.RSAPrivateKey, rsa.RSAPublicKey]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    return priv, priv.public_key()


def load_private_key(pem_path: str) -> rsa.RSAPrivateKey:
    with open(pem_path, "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("Private key must be RSA")
    return key


def load_public_key(pem_path: str) -> rsa.RSAPublicKey:
    with open(pem_path, "rb") as f:
        key = serialization.load_pem_public_key(f.read())
    if not isinstance(key, rsa.RSAPublicKey):
        raise ValueError("Public key must be RSA")
    return key


def dump_private_key_pem(priv: rsa.RSAPrivateKey) -> bytes:
    return priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def dump_public_key_pem(pub: rsa.RSAPublicKey) -> bytes:
    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


@dataclass(frozen=True)
class SignedEnvelope:
    """Wire format stored in QR / embedded JSON."""

    version: int
    nonce: bytes
    ciphertext_with_tag: bytes
    aes_key: bytes
    rsa_signature: bytes

    def pack_signed_bytes(self) -> bytes:
        return self.nonce + self.ciphertext_with_tag + self.aes_key

    def to_qr_dict(self) -> dict[str, Any]:
        return {
            "v": self.version,
            "n": base64.b64encode(self.nonce).decode("ascii"),
            "c": base64.b64encode(self.ciphertext_with_tag).decode("ascii"),
            "k": base64.b64encode(self.aes_key).decode("ascii"),
            "s": base64.b64encode(self.rsa_signature).decode("ascii"),
        }

    @classmethod
    def from_qr_dict(cls, d: dict[str, Any]) -> SignedEnvelope:
        return cls(
            version=int(d["v"]),
            nonce=base64.b64decode(d["n"]),
            ciphertext_with_tag=base64.b64decode(d["c"]),
            aes_key=base64.b64decode(d["k"]),
            rsa_signature=base64.b64decode(d["s"]),
        )


def build_plaintext_binding(
    *, student_fields: dict[str, Any], layout_phash_hex: str
) -> bytes:
    t_hash = student_text_sha256(student_fields)
    norm = normalized_student_fields_dict(student_fields)
    inner_sf: dict[str, Any] = {
        "student_name": norm["student_name"],
        "student_id": norm["student_id"],
        "extra": norm["extra"],
    }
    if norm.get("gpa"):
        inner_sf["gpa"] = norm["gpa"]
    inner = {
        "student_fields": inner_sf,
        "text_sha256": t_hash,
        "layout_phash": layout_phash_hex,
    }
    return json.dumps(inner, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def encrypt_and_sign_binding(
    *,
    plaintext: bytes,
    private_key: rsa.RSAPrivateKey,
) -> SignedEnvelope:
    aes_key = os.urandom(32)
    nonce = os.urandom(12)
    aesgcm = AESGCM(aes_key)
    ciphertext_with_tag = aesgcm.encrypt(nonce, plaintext, associated_data=None)

    envelope = SignedEnvelope(
        version=1,
        nonce=nonce,
        ciphertext_with_tag=ciphertext_with_tag,
        aes_key=aes_key,
        rsa_signature=b"",  # filled below
    )
    to_sign = envelope.pack_signed_bytes()
    signature = private_key.sign(
        to_sign,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
        hashes.SHA256(),
    )
    return SignedEnvelope(
        version=envelope.version,
        nonce=envelope.nonce,
        ciphertext_with_tag=envelope.ciphertext_with_tag,
        aes_key=envelope.aes_key,
        rsa_signature=signature,
    )


def verify_signature_and_decrypt(
    *,
    envelope: SignedEnvelope,
    public_key: rsa.RSAPublicKey,
) -> bytes:
    to_sign = envelope.pack_signed_bytes()
    try:
        public_key.verify(
            envelope.rsa_signature,
            to_sign,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
            hashes.SHA256(),
        )
    except InvalidSignature as e:
        raise ValueError("RSA signature verification failed") from e

    aesgcm = AESGCM(envelope.aes_key)
    return aesgcm.decrypt(
        envelope.nonce, envelope.ciphertext_with_tag, associated_data=None
    )


def parse_binding_plaintext(plaintext: bytes) -> dict[str, Any]:
    return json.loads(plaintext.decode("utf-8"))
