"""Order, PaymentWebhookEvent, NotificationLog, OrderStatusAudit, and SupportEnquiry models."""

from __future__ import annotations

import secrets
import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Merchant
from catalog.models import Product, ProductVariant
from commerce.models import TelegramCustomer


def generate_order_number() -> str:
    return f"PLS-{timezone.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


class Order(models.Model):
    PAY_PENDING = "pending"
    PAY_UNDER_REVIEW = "under_review"
    PAY_PAID = "paid"
    PAY_FAILED = "failed"
    PAY_EXPIRED = "expired"
    PAY_CANCELLED = "cancelled"
    PAY_REFUNDED = "refunded"
    PAYMENT_STATUS_CHOICES = [
        (PAY_PENDING, "Pending"),
        (PAY_UNDER_REVIEW, "Under Review"),
        (PAY_PAID, "Paid"),
        (PAY_FAILED, "Failed"),
        (PAY_EXPIRED, "Expired"),
        (PAY_CANCELLED, "Cancelled"),
        (PAY_REFUNDED, "Refunded"),
    ]

    FULFIL_PENDING = "pending"
    FULFIL_CONFIRMED = "confirmed"
    FULFIL_PACKED = "packed"
    FULFIL_SHIPPED = "shipped"
    FULFIL_DELIVERED = "delivered"
    FULFIL_CANCELLED = "cancelled"
    FULFILMENT_STATUS_CHOICES = [
        (FULFIL_PENDING, "Pending"),
        (FULFIL_CONFIRMED, "Confirmed"),
        (FULFIL_PACKED, "Packed"),
        (FULFIL_SHIPPED, "Shipped"),
        (FULFIL_DELIVERED, "Delivered"),
        (FULFIL_CANCELLED, "Cancelled"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="orders")
    customer = models.ForeignKey(TelegramCustomer, on_delete=models.PROTECT, related_name="orders")
    order_number = models.CharField(max_length=40, default=generate_order_number)
    idempotency_key = models.CharField(max_length=128)

    currency = models.CharField(max_length=8, default="INR")
    subtotal_paise = models.PositiveIntegerField(default=0)
    discount_paise = models.PositiveIntegerField(default=0)
    shipping_paise = models.PositiveIntegerField(default=0)
    total_paise = models.PositiveIntegerField(default=0)
    coupon_code = models.CharField(max_length=40, blank=True, default="")

    payment_status = models.CharField(max_length=24, choices=PAYMENT_STATUS_CHOICES, default=PAY_PENDING)
    fulfilment_status = models.CharField(
        max_length=24, choices=FULFILMENT_STATUS_CHOICES, default=FULFIL_PENDING
    )

    shipping_address_snapshot = models.JSONField(default=dict)
    tracking_number = models.CharField(max_length=120, blank=True, default="")
    tracking_carrier = models.CharField(max_length=120, blank=True, default="")
    merchant_notes = models.TextField(blank=True, default="")

    # SampattuPay external payment session metadata (never duplicates payment engine)
    sampattupay_session_token = models.CharField(max_length=160, blank=True, default="", db_index=True)
    sampattupay_status_token = models.CharField(max_length=160, blank=True, default="")
    sampattupay_transaction_ref = models.CharField(max_length=160, blank=True, default="", db_index=True)
    sampattupay_checkout_url = models.URLField(max_length=500, blank=True, default="")
    sampattupay_status_url = models.URLField(max_length=500, blank=True, default="")
    sampattupay_utr = models.CharField(max_length=120, blank=True, default="")
    sampattupay_verification_source = models.CharField(max_length=64, blank=True, default="")
    sampattupay_paid_at = models.DateTimeField(null=True, blank=True)
    sampattupay_expires_at = models.DateTimeField(null=True, blank=True)

    stock_deducted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "order_number"], name="uniq_order_merchant_number"),
            models.UniqueConstraint(fields=["merchant", "idempotency_key"], name="uniq_order_merchant_idem"),
        ]
        indexes = [
            models.Index(fields=["merchant", "-created_at"]),
            models.Index(fields=["merchant", "payment_status"]),
            models.Index(fields=["merchant", "fulfilment_status"]),
            models.Index(fields=["merchant", "customer"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "order_number": self.order_number,
            "customer_id": str(self.customer_id),
            "customer_name": self.customer.full_name or self.shipping_address_snapshot.get("full_name", ""),
            "customer_telegram_user_id": self.customer.telegram_user_id,
            "customer_phone": self.shipping_address_snapshot.get("phone", self.customer.phone),
            "currency": self.currency,
            "subtotal_paise": self.subtotal_paise,
            "discount_paise": self.discount_paise,
            "shipping_paise": self.shipping_paise,
            "total_paise": self.total_paise,
            "total_inr": round(self.total_paise / 100.0, 2),
            "coupon_code": self.coupon_code,
            "payment_status": self.payment_status,
            "fulfilment_status": self.fulfilment_status,
            "shipping_address": self.shipping_address_snapshot,
            "tracking_number": self.tracking_number,
            "tracking_carrier": self.tracking_carrier,
            "merchant_notes": self.merchant_notes,
            "sampattupay_session_token": self.sampattupay_session_token,
            "sampattupay_transaction_ref": self.sampattupay_transaction_ref,
            "sampattupay_checkout_url": self.sampattupay_checkout_url,
            "sampattupay_status_url": self.sampattupay_status_url,
            "sampattupay_utr": self.sampattupay_utr,
            "sampattupay_verification_source": self.sampattupay_verification_source,
            "sampattupay_paid_at": self.sampattupay_paid_at.isoformat() if self.sampattupay_paid_at else None,
            "items": [i.to_dict() for i in self.items.all()],
            "audits": [a.to_dict() for a in self.status_audits.all()[:20]],
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class OrderItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    product_name = models.CharField(max_length=200)
    variant_name = models.CharField(max_length=160, blank=True, default="")
    sku = models.CharField(max_length=80, blank=True, default="")
    unit_price_paise = models.PositiveIntegerField(default=0)
    quantity = models.PositiveIntegerField(default=1)
    line_total_paise = models.PositiveIntegerField(default=0)
    customization_note = models.CharField(max_length=240, blank=True, default="")

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "product_id": str(self.product_id) if self.product_id else None,
            "variant_id": str(self.variant_id) if self.variant_id else None,
            "product_name": self.product_name,
            "variant_name": self.variant_name,
            "sku": self.sku,
            "unit_price_paise": self.unit_price_paise,
            "quantity": self.quantity,
            "line_total_paise": self.line_total_paise,
            "customization_note": self.customization_note,
        }


class OrderStatusAudit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="order_audits")
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_audits")
    field_changed = models.CharField(max_length=32)  # payment_status | fulfilment_status
    old_value = models.CharField(max_length=32)
    new_value = models.CharField(max_length=32)
    actor = models.CharField(max_length=160, default="system")
    note = models.CharField(max_length=240, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "field_changed": self.field_changed,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "actor": self.actor,
            "note": self.note,
            "created_at": self.created_at.isoformat(),
        }


class PaymentWebhookEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="payment_webhook_events")
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="webhook_events")
    event_id = models.CharField(max_length=160)
    delivery_id = models.CharField(max_length=160, blank=True, default="")
    event_type = models.CharField(max_length=64, blank=True, default="")
    signature_valid = models.BooleanField(default=False)
    processed = models.BooleanField(default=False)
    processing_result = models.CharField(max_length=240, blank=True, default="")
    payload_summary = models.JSONField(default=dict)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-received_at"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "event_id"], name="uniq_webhook_merchant_event"),
        ]
        indexes = [
            models.Index(fields=["merchant", "-received_at"]),
        ]


class NotificationLog(models.Model):
    RECIPIENT_CUSTOMER = "customer"
    RECIPIENT_MERCHANT = "merchant"

    STATUS_SENT = "sent"
    STATUS_FAILED = "failed"
    STATUS_SKIPPED = "skipped"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="notification_logs")
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="notifications")
    recipient_type = models.CharField(max_length=16)
    recipient_chat_id = models.CharField(max_length=64, blank=True, default="")
    event_key = models.CharField(max_length=64)
    dedup_key = models.CharField(max_length=160)
    status = models.CharField(max_length=16, default=STATUS_SENT)
    error_message = models.CharField(max_length=240, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "dedup_key"], name="uniq_notif_merchant_dedup"),
        ]
        indexes = [
            models.Index(fields=["merchant", "-created_at"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "order_id": str(self.order_id) if self.order_id else None,
            "recipient_type": self.recipient_type,
            "recipient_chat_id": self.recipient_chat_id,
            "event_key": self.event_key,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat(),
        }


class SupportEnquiry(models.Model):
    STATUS_OPEN = "open"
    STATUS_REPLIED = "replied"
    STATUS_CLOSED = "closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="support_enquiries")
    customer = models.ForeignKey(TelegramCustomer, on_delete=models.CASCADE, related_name="support_enquiries")
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True)
    message = models.TextField()
    merchant_reply = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, default=STATUS_OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "customer_id": str(self.customer_id),
            "customer_name": self.customer.full_name,
            "customer_telegram_user_id": self.customer.telegram_user_id,
            "order_id": str(self.order_id) if self.order_id else None,
            "message": self.message,
            "merchant_reply": self.merchant_reply,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
