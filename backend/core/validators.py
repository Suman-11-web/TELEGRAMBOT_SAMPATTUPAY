"""Input, password, pincode, phone, and image upload validators."""

from __future__ import annotations

import io
import re

from django.conf import settings
from PIL import Image

PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
PHONE_RE = re.compile(r"^\+?[0-9]{10,15}$")
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def validate_strong_password(password: str) -> tuple[bool, str]:
    raw = str(password or "")
    if (
        len(raw) < 8
        or not re.search(r"[A-Z]", raw)
        or not re.search(r"[a-z]", raw)
        or not re.search(r"\d", raw)
        or not re.search(r"[^A-Za-z0-9]", raw)
    ):
        return (
            False,
            "Password must be 8+ characters with uppercase, lowercase, a digit, and a special character.",
        )
    return True, ""


def validate_indian_pincode(pincode: str) -> bool:
    return bool(PINCODE_RE.match(str(pincode or "").strip()))


def normalize_phone(phone: str) -> str:
    cleaned = re.sub(r"[\s\-()]", "", str(phone or "").strip())
    return cleaned


def validate_phone(phone: str) -> bool:
    return bool(PHONE_RE.match(normalize_phone(phone)))


def validate_uploaded_image(uploaded_file) -> tuple[bool, str]:
    """Validate uploaded image size, magic bytes, format (JPEG/PNG/WEBP), and dimensions."""
    if not uploaded_file:
        return False, "No image file provided."
    max_bytes = getattr(settings, "MAX_UPLOAD_IMAGE_BYTES", 5 * 1024 * 1024)
    if getattr(uploaded_file, "size", 0) > max_bytes:
        return False, f"Image exceeds maximum size of {max_bytes // (1024 * 1024)} MB."
    try:
        pos = uploaded_file.tell()
    except Exception:
        pos = None
    try:
        raw_bytes = uploaded_file.read()
        if len(raw_bytes) > max_bytes:
            return False, f"Image exceeds maximum size of {max_bytes // (1024 * 1024)} MB."
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img2:
            if (img2.format or "").upper() not in ALLOWED_IMAGE_FORMATS:
                return False, "Unsupported image format. Only JPEG, PNG, and WEBP are allowed."
            width, height = img2.size
            if width < 16 or height < 16 or width > 8000 or height > 8000:
                return False, "Image dimensions must be between 16x16 and 8000x8000 pixels."
        return True, ""
    except Exception:
        return False, "Invalid or corrupted image file."
    finally:
        if pos is not None:
            try:
                uploaded_file.seek(pos)
            except Exception:
                pass
