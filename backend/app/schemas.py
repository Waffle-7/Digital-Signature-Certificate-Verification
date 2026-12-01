from typing import Any

from pydantic import BaseModel, Field, field_validator


class StudentFields(BaseModel):
    """Fields included in the certificate text digest (extend as needed)."""

    student_name: str = Field(..., min_length=1)
    student_id: str = Field(..., min_length=1)
    gpa: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("gpa", mode="before")
    @classmethod
    def empty_gpa_none(cls, v: Any) -> str | None:
        if v is None:
            return None
        if isinstance(v, str) and not v.strip():
            return None
        return str(v).strip()


class IssueResponse(BaseModel):
    message: str
    text_sha256: str
    layout_phash: str
    embedded_filename: str


class PreviewResponse(BaseModel):
    text_sha256: str
    layout_phash: str


class ExtractResponse(BaseModel):
    student_name: str
    student_id: str
    gpa: str | None = None
    confidence_avg: float
    ocr_raw_text: str
    warnings: list[str] = Field(default_factory=list)


class VerifyResponse(BaseModel):
    genuine: bool
    detail: str
    text_sha256_expected: str | None = None
    layout_phash_expected: str | None = None
    text_sha256_document: str | None = None
    layout_phash_document: str | None = None
