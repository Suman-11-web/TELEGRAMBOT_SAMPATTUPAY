"""Core multi-merchant models: Merchant, MerchantUser (RBAC), and AuditLog."""

from __future__ import annotations

import secrets
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from core.crypto import decrypt_secret, encrypt_secret, mask_secret


def default_notification_prefs() -> dict:
    return {
        "merchant_telegram_chat_id": "",
        "notify_new_order": True,
        "notify_payment_success": True,
        "notify_payment_failed": True,
        "notify_low_stock": True,
        "notify_order_cancelled": True,
        "notify_customer_enquiry": True,
    }


def default_bot_config() -> dict:
    return {
        "welcome_message": "Welcome to our Telegram Store! Tap Browse Shop to explore products.",
        "support_message": "Need help with a product or order? Send your question here and our team will reply.",
        "currency": "INR",
        "show_out_of_stock": False,
        "require_phone_at_checkout": True,
    }


class Merchant(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_PENDING = "pending"
    STATUS_SUSPENDED = "suspended"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_PENDING, "Pending"),
        (STATUS_SUSPENDED, "Suspended"),
    ]

    CHECKOUT_MODE_SESSION = "checkout_session"
    CHECKOUT_MODE_EMBED = "embed_upi"
    CHECKOUT_MODE_CHOICES = [
        (CHECKOUT_MODE_SESSION, "Server-Locked Checkout Session"),
        (CHECKOUT_MODE_EMBED, "Direct UPI AutoSync Embed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    store_name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, unique=True)
    description = models.TextField(blank=True, default="")
    logo = models.ImageField(upload_to="merchant_logos/", blank=True, null=True)
    contact_email = models.EmailField(blank=True, default="")
    contact_phone = models.CharField(max_length=32, blank=True, default="")
    support_telegram_handle = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)

    # Encrypted SampattuPay integration credentials (read-only external payment engine)
    sampattupay_base_url = models.URLField(max_length=300, default="https://payloom.pythonanywhere.com")
    sampattupay_api_key_encrypted = models.TextField(blank=True, default="")
    sampattupay_webhook_secret_encrypted = models.TextField(blank=True, default="")
    sampattupay_checkout_mode = models.CharField(
        max_length=32, choices=CHECKOUT_MODE_CHOICES, default=CHECKOUT_MODE_SESSION
    )
    webhook_uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    notification_prefs = models.JSONField(default=default_notification_prefs)
    bot_config = models.JSONField(default=default_bot_config)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["slug"]),
            models.Index(fields=["webhook_uid"]),
            models.Index(fields=["status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.store_name)[:140] or "store"
            candidate = base
            while Merchant.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base}-{secrets.token_hex(3)}"
            self.slug = candidate
        super().save(*args, **kwargs)

    def set_sampattupay_api_key(self, raw_key: str) -> None:
        self.sampattupay_api_key_encrypted = encrypt_secret(raw_key)

    def get_sampattupay_api_key(self) -> str:
        return decrypt_secret(self.sampattupay_api_key_encrypted)

    def set_sampattupay_webhook_secret(self, raw_secret: str) -> None:
        self.sampattupay_webhook_secret_encrypted = encrypt_secret(raw_secret)

    def get_sampattupay_webhook_secret(self) -> str:
        return decrypt_secret(self.sampattupay_webhook_secret_encrypted)

    def to_profile_dict(self, request=None) -> dict:
        logo_url = ""
        if self.logo:
            try:
                logo_url = request.build_absolute_uri(self.logo.url) if request else self.logo.url
            except Exception:
                logo_url = ""
        return {
            "id": str(self.id),
            "store_name": self.store_name,
            "slug": self.slug,
            "description": self.description,
            "logo_url": logo_url,
            "contact_email": self.contact_email,
            "contact_phone": self.contact_phone,
            "support_telegram_handle": self.support_telegram_handle,
            "status": self.status,
            "sampattupay_checkout_mode": self.sampattupay_checkout_mode,
            "sampattupay_configured": bool(self.sampattupay_api_key_encrypted and self.sampattupay_webhook_secret_encrypted),
            "notification_prefs": self.notification_prefs,
            "bot_config": self.bot_config,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    def to_sampattupay_config_dict(self, public_base_url: str = "") -> dict:
        raw_key = self.get_sampattupay_api_key()
        raw_secret = self.get_sampattupay_webhook_secret()
        webhook_path = f"/api/payments/sampattupay/webhook/{self.webhook_uid}"
        webhook_url = f"{public_base_url.rstrip('/')}{webhook_path}" if public_base_url else webhook_path
        return {
            "sampattupay_base_url": self.sampattupay_base_url,
            "checkout_mode": self.sampattupay_checkout_mode,
            "api_key_masked": mask_secret(raw_key),
            "has_api_key": bool(raw_key),
            "webhook_secret_masked": mask_secret(raw_secret),
            "has_webhook_secret": bool(raw_secret),
            "payloom_store_webhook_url": webhook_url,
            "integration_target": "SampattuPay v6.0 / Engine v5.0 / Universal UPI AutoSync v1.5",
        }


class MerchantUserManager(BaseUserManager):
    def create_user(self, email: str, password: str, merchant: Merchant | None = None, **extra_fields):
        if not email:
            raise ValueError("Email is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, merchant=merchant, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", MerchantUser.ROLE_OWNER)
        extra_fields.setdefault("email_verified", True)
        return self.create_user(email=email, password=password, **extra_fields)


class MerchantUser(AbstractBaseUser, PermissionsMixin):
    ROLE_OWNER = "owner"
    ROLE_MANAGER = "manager"
    ROLE_STAFF = "staff"
    ROLE_CHOICES = [
        (ROLE_OWNER, "Owner"),
        (ROLE_MANAGER, "Manager"),
        (ROLE_STAFF, "Staff"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name="users", null=True, blank=True
    )
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=120, blank=True, default="")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_OWNER)
    email_verified = models.BooleanField(default=False)
    email_verification_token_hash = models.CharField(max_length=128, blank=True, default="")
    token_version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    last_login_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MerchantUserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        indexes = [
            models.Index(fields=["merchant", "role"]),
            models.Index(fields=["email"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "email": self.email,
            "full_name": self.full_name,
            "role": self.role,
            "email_verified": self.email_verified,
            "merchant_id": str(self.merchant_id) if self.merchant_id else None,
            "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None,
            "created_at": self.created_at.isoformat(),
        }


class AuditLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="audit_logs")
    actor_email = models.CharField(max_length=255, blank=True, default="system")
    action = models.CharField(max_length=80)
    resource_type = models.CharField(max_length=64, blank=True, default="")
    resource_id = models.CharField(max_length=64, blank=True, default="")
    ip_address = models.CharField(max_length=64, blank=True, default="")
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["merchant", "-created_at"]),
            models.Index(fields=["merchant", "action"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "actor_email": self.actor_email,
            "action": self.action,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "ip_address": self.ip_address,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
        }


def record_audit_log(
    merchant: Merchant,
    action: str,
    *,
    actor_email: str = "system",
    resource_type: str = "",
    resource_id: str = "",
    request=None,
    metadata: dict | None = None,
) -> AuditLog:
    ip = ""
    if request is not None:
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = xff.split(",")[0].strip()[:64] if xff else (request.META.get("REMOTE_ADDR") or "")[:64]
    safe_meta = {}
    if isinstance(metadata, dict):
        for k, v in metadata.items():
            lk = str(k).lower()
            if any(bad in lk for bad in ("token", "secret", "password", "api_key")):
                continue
            safe_meta[str(k)[:64]] = v
    return AuditLog.objects.create(
        merchant=merchant,
        actor_email=actor_email[:255],
        action=action[:80],
        resource_type=resource_type[:64],
        resource_id=str(resource_id)[:64],
        ip_address=ip,
        metadata=safe_meta,
    )
