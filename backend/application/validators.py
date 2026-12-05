from __future__ import annotations

from pathlib import Path
from rest_framework.exceptions import ValidationError

MAX_RESUME_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt"}
ALLOWED_MIME_PREFIXES = {"application/pdf", "application/vnd.openxmlformats-officedocument", "application/msword", "text/plain", "application/octet-stream"}

def validate_resume_upload(file_obj) -> None:
    """Validates resume file size, extension, and binary signature.

    Raises rest_framework.exceptions.ValidationError on invalid uploads.
    """
    if not file_obj:
        return

    # 1. Size Validation
    size = getattr(file_obj, "size", 0)
    if size > MAX_RESUME_SIZE_BYTES:
        raise ValidationError(
            f"Uploaded resume exceeds maximum allowed size of 10 MB (File size: {size / (1024 * 1024):.1f} MB)."
        )

    # 2. Extension Validation
    name = getattr(file_obj, "name", "") or ""
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"Unsupported file format '{suffix}'. Allowed formats: PDF, DOCX, DOC, TXT."
        )

    # 3. Magic Header Validation
    header = b""
    if hasattr(file_obj, "read"):
        header = file_obj.read(16)
        if hasattr(file_obj, "seek"):
            file_obj.seek(0)

    if suffix == ".pdf" and not header.startswith(b"%PDF"):
        raise ValidationError("Invalid PDF file: corrupted or invalid file header signature.")
    if suffix == ".docx" and not header.startswith(b"PK\x03\x04"):
        raise ValidationError("Invalid DOCX document: corrupted or invalid ZIP structure.")
    if suffix == ".doc" and not header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise ValidationError("Invalid DOC document: corrupted or invalid file header signature.")


# Content types the resume download endpoint is allowed to emit. Anything else
# (e.g. legacy .html/.svg uploads) is forced to an inert attachment download.
SAFE_RESUME_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".txt": "text/plain; charset=utf-8",
}


def safe_resume_content_type(filename: str) -> tuple[str, bool]:
    """Return (content_type, inline_allowed) for a stored resume filename."""
    ctype = SAFE_RESUME_CONTENT_TYPES.get(Path(filename or "").suffix.lower())
    if ctype is None:
        return "application/octet-stream", False
    return ctype, True


UNREADABLE_RESUME_MESSAGE = (
    "We couldn't find any text in this resume. It may be a scanned image or a photo. "
    "Please upload a text-based PDF or DOCX (export it from Word or Google Docs)."
)


def validate_resume_readable(file_obj) -> None:
    """Rejects profile resumes the AI features cannot read (scanned, damaged or empty).

    Used for the profile resume only: it drives resume checks and recommendations,
    which previously failed later with a generic 500 for such files.
    """
    if not file_obj:
        return
    from application.ai.pipeline import AIServiceError, _decode_resume

    data = file_obj.read()
    if hasattr(file_obj, "seek"):
        file_obj.seek(0)
    try:
        text = _decode_resume(data, getattr(file_obj, "name", "") or "")
    except AIServiceError as exc:
        message = str(exc)
        raise ValidationError(message if "damaged" in message else UNREADABLE_RESUME_MESSAGE)
    if len((text or "").split()) < 20:
        raise ValidationError(UNREADABLE_RESUME_MESSAGE)
