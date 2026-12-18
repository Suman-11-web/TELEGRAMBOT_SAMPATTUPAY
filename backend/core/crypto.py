"""Authenticated Fernet encryption at rest for Telegram bot tokens and SampattuPay secrets."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet() -> Fernet:
    raw_key = getattr(settings, "PAYLOOM_STORE_ENCRYPTION_KEY", "") or ""
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            pass
    # Deterministic fallback derived from DJANGO_SECRET_KEY for local dev/tests
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(f"payloom-store:fernet:{settings.SECRET_KEY}".encode("utf-8")).digest()
    )
    return Fernet(derived)


def encrypt_secret(plaintext: str) -> str:
    value = (plaintext or "").strip()
    if not value:
        return ""
    return "enc:v1:" + _get_fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    raw = (ciphertext or "").strip()
    if not raw:
        return ""
    if not raw.startswith("enc:v1:"):
        return ""
    token = raw[len("enc:v1:") :].encode("ascii")
    try:
        return _get_fernet().decrypt(token).decode("utf-8")
    except InvalidToken:
        return ""


def mask_secret(plaintext: str, visible_tail: int = 4) -> str:
    val = (plaintext or "").strip()
    if not val:
        return ""
    if len(val) <= visible_tail + 4:
        return "••••••••"
    return f"{val[:4]}••••{val[-visible_tail:]}"
