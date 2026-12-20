"""Document validation, encryption and decryption.

The plaintext exists only inside this module: it is read from the upload,
checked, encrypted, then dropped. On download it is decrypted only after the
caller has been authorised and the access journalled.
"""

from __future__ import annotations

import os
import re
import uuid
from typing import TYPE_CHECKING

from apps.documents import antivirus
from apps.patients import crypto

if TYPE_CHECKING:
    from apps.documents.models import Document
    from apps.patients.models import PatientProfile

#: Maximum accepted document size, as required by PAT-04.
MAX_DOCUMENT_SIZE = 10 * 1024 * 1024

#: Documents are excluded from the emergency sheet and only support the
#: formats of the specification (real type checked against magic bytes).
ALLOWED_TYPES = {
    "application/pdf": b"%PDF-",
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
}

#: Display names are capped and stripped of control characters.
MAX_NAME_LENGTH = 120
_NAME_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")


class DocumentError(Exception):
    """The document cannot be stored; the message stays generic."""


class DocumentTooLarge(DocumentError):
    """The upload exceeds the maximum size."""


class DocumentTypeError(DocumentError):
    """The real content type is not allowed."""


class DocumentInfected(DocumentError):
    """The antivirus scanner rejected the uploaded bytes."""


class DocumentScanUnavailable(DocumentError):
    """A configured antivirus scanner could not answer."""


def build_content_aad(profile: PatientProfile, uid: uuid.UUID) -> bytes:
    """Bind a document's bytes to its patient and its identifier."""
    return crypto.build_aad("patient", profile.pk, "document", uid, "content")


def build_metadata_aad(profile: PatientProfile, uid: uuid.UUID) -> bytes:
    """Bind a document's metadata to its patient and its identifier."""
    return crypto.build_aad("patient", profile.pk, "document", uid, "metadata")


def detect_mime(head: bytes) -> str | None:
    """Return the real MIME type from the magic bytes, or ``None``."""
    for mime, signature in ALLOWED_TYPES.items():
        if head.startswith(signature):
            return mime
    return None


def sanitize_name(raw_name: str | None, mime: str) -> str:
    """Return a safe display name, without any path component."""
    base = os.path.basename((raw_name or "").replace("\\", "/"))
    base = _NAME_FORBIDDEN.sub("", base).strip()
    if not base or base in {".", ".."}:
        base = "document"

    stem, _extension = os.path.splitext(base)
    expected = {
        "application/pdf": ".pdf",
        "image/jpeg": ".jpg",
        "image/png": ".png",
    }[mime]
    # A hidden file such as ".pdf" has no stem: keep a readable display name.
    if stem.startswith(".") and "." not in stem[1:]:
        stem = ""
    if not stem:
        stem = "document"
    return f"{stem[: MAX_NAME_LENGTH - len(expected)]}{expected}"


def store_document(profile: PatientProfile, uploaded_file) -> Document:
    """Validate, encrypt and persist an uploaded document."""
    from apps.documents.models import Document

    declared_size = getattr(uploaded_file, "size", None)
    if isinstance(declared_size, int) and declared_size > MAX_DOCUMENT_SIZE:
        raise DocumentTooLarge("The document is too large.")

    data = uploaded_file.read()
    if not data:
        raise DocumentError("The document is empty.")
    if len(data) > MAX_DOCUMENT_SIZE:
        raise DocumentTooLarge("The document is too large.")

    mime = detect_mime(data[:16])
    if mime is None:
        raise DocumentTypeError("Unsupported document type.")

    try:
        antivirus.scan(data)
    except antivirus.VirusDetected as exc:
        raise DocumentInfected("The document was rejected.") from exc
    except antivirus.AntivirusUnavailable as exc:
        raise DocumentScanUnavailable("Document scanning is unavailable.") from exc

    name = sanitize_name(getattr(uploaded_file, "name", ""), mime)
    document = Document(patient=profile, size=len(data))
    key = profile.get_data_key()
    document.ciphertext = crypto.seal(
        key,
        data,
        aad=build_content_aad(profile, document.uid),
    )
    document.metadata = crypto.encrypt_json(
        key,
        {"name": name, "mime": mime},
        aad=build_metadata_aad(profile, document.uid),
    )
    document.save()
    return document


def read_metadata(document: Document) -> dict[str, str]:
    """Decrypt the display metadata of one document."""
    data = crypto.decrypt_json(
        document.patient.get_data_key(),
        document.metadata,
        aad=build_metadata_aad(document.patient, document.uid),
    )
    return {
        "name": str(data.get("name") or "document"),
        "mime": str(data.get("mime") or "application/octet-stream"),
    }


def read_content(document: Document) -> bytes:
    """Decrypt the bytes of one document."""
    return crypto.unseal(
        document.patient.get_data_key(),
        document.ciphertext,
        aad=build_content_aad(document.patient, document.uid),
    )
