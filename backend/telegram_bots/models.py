"""TelegramBot model with encrypted token storage and webhook secret authentication."""

from __future__ import annotations

import secrets
import uuid

from django.db import models

from accounts.models import Merchant
from core.crypto import decrypt_secret, encrypt_secret


def generate_webhook_secret_token() -> str:
    # Telegram allows 1-256 chars from [A-Za-z0-9_-]
    return secrets.token_urlsafe(36)


class TelegramBot(models.Model):
    STATUS_CONNECTED = "connected"
    STATUS_DISCONNECTED = "disconnected"
    STATUS_ERROR = "error"
    STATUS_CHOICES = [
        (STATUS_CONNECTED, "Connected"),
        (STATUS_DISCONNECTED, "Disconnected"),
        (STATUS_ERROR, "Error"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.OneToOneField(Merchant, on_delete=models.CASCADE, related_name="telegram_bot")
    public_uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    token_encrypted = models.TextField(blank=True, default="")
    webhook_secret_token = models.CharField(
        max_length=128, default=generate_webhook_secret_token
    )

    bot_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    bot_username = models.CharField(max_length=128, blank=True, default="", db_index=True)
    bot_first_name = models.CharField(max_length=160, blank=True, default="")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DISCONNECTED)
    webhook_url = models.URLField(max_length=400, blank=True, default="")
    last_webhook_at = models.DateTimeField(null=True, blank=True)
    last_health_check_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["public_uid"]),
            models.Index(fields=["merchant", "status"]),
        ]

    def set_token(self, raw_token: str) -> None:
        self.token_encrypted = encrypt_secret(raw_token)

    def get_token(self) -> str:
        return decrypt_secret(self.token_encrypted)

    def to_safe_dict(self) -> dict:
        """Never exposes the bot token or webhook secret token."""
        return {
            "id": str(self.id),
            "public_uid": str(self.public_uid),
            "bot_id": self.bot_id,
            "bot_username": self.bot_username,
            "bot_first_name": self.bot_first_name,
            "status": self.status,
            "webhook_url": self.webhook_url,
            "has_token": bool(self.token_encrypted),
            "is_active": self.is_active,
            "last_webhook_at": self.last_webhook_at.isoformat() if self.last_webhook_at else None,
            "last_health_check_at": self.last_health_check_at.isoformat() if self.last_health_check_at else None,
            "last_error": self.last_error,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
