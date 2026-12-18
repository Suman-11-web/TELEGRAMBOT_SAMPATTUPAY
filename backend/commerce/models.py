"""Commerce models: TelegramCustomer, CustomerAddress, Coupon, ShippingRule, Cart, CartItem."""

from __future__ import annotations

import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Merchant
from catalog.models import Product, ProductVariant


class TelegramCustomer(models.Model):
    STATE_IDLE = "idle"
    STATE_AWAITING_COUPON = "awaiting_coupon"
    STATE_CHECKOUT_NAME = "checkout_name"
    STATE_CHECKOUT_PHONE = "checkout_phone"
    STATE_CHECKOUT_ADDRESS1 = "checkout_address1"
    STATE_CHECKOUT_CITY_STATE = "checkout_city_state"
    STATE_CHECKOUT_PINCODE = "checkout_pincode"
    STATE_CHECKOUT_NOTES = "checkout_notes"
    STATE_SUPPORT_MESSAGE = "support_message"
    STATE_AWAITING_UTR_PROOF = "awaiting_utr_proof"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="customers")
    telegram_user_id = models.BigIntegerField()
    telegram_chat_id = models.BigIntegerField()
    username = models.CharField(max_length=128, blank=True, default="")
    full_name = models.CharField(max_length=160, blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    email = models.EmailField(blank=True, default="")

    conversation_state = models.CharField(max_length=48, default=STATE_IDLE)
    state_payload = models.JSONField(default=dict)

    last_interaction_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["merchant", "telegram_user_id"],
                name="uniq_customer_merchant_tg_user",
            ),
        ]
        indexes = [
            models.Index(fields=["merchant", "telegram_user_id"]),
            models.Index(fields=["merchant", "-last_interaction_at"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "telegram_user_id": self.telegram_user_id,
            "telegram_chat_id": self.telegram_chat_id,
            "username": self.username,
            "full_name": self.full_name,
            "phone": self.phone,
            "email": self.email,
            "conversation_state": self.conversation_state,
            "last_interaction_at": self.last_interaction_at.isoformat() if self.last_interaction_at else None,
            "created_at": self.created_at.isoformat(),
        }


class CustomerAddress(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="customer_addresses")
    customer = models.ForeignKey(TelegramCustomer, on_delete=models.CASCADE, related_name="addresses")
    full_name = models.CharField(max_length=160)
    phone = models.CharField(max_length=32)
    address_line1 = models.CharField(max_length=240)
    address_line2 = models.CharField(max_length=240, blank=True, default="")
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=12, db_index=True)
    landmark = models.CharField(max_length=160, blank=True, default="")
    delivery_notes = models.CharField(max_length=240, blank=True, default="")
    is_default = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "-updated_at"]
        indexes = [
            models.Index(fields=["merchant", "customer"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "full_name": self.full_name,
            "phone": self.phone,
            "address_line1": self.address_line1,
            "address_line2": self.address_line2,
            "city": self.city,
            "state": self.state,
            "pincode": self.pincode,
            "landmark": self.landmark,
            "delivery_notes": self.delivery_notes,
            "is_default": self.is_default,
        }

    def format_short(self) -> str:
        parts = [self.address_line1]
        if self.address_line2:
            parts.append(self.address_line2)
        parts.append(f"{self.city}, {self.state} - {self.pincode}")
        if self.landmark:
            parts.append(f"Landmark: {self.landmark}")
        return ", ".join(p for p in parts if p)


class Coupon(models.Model):
    TYPE_PERCENT = "percent"
    TYPE_FLAT = "flat"
    TYPE_CHOICES = [
        (TYPE_PERCENT, "Percentage"),
        (TYPE_FLAT, "Flat Amount (Paise)"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="coupons")
    code = models.CharField(max_length=40)
    description = models.CharField(max_length=200, blank=True, default="")
    discount_type = models.CharField(max_length=16, choices=TYPE_CHOICES, default=TYPE_PERCENT)
    discount_value = models.PositiveIntegerField(default=0)  # percent (1-100) or flat paise
    min_order_paise = models.PositiveIntegerField(default=0)
    max_discount_paise = models.PositiveIntegerField(null=True, blank=True)
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    uses_count = models.PositiveIntegerField(default=0)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "code"], name="uniq_coupon_merchant_code"),
        ]
        indexes = [
            models.Index(fields=["merchant", "code", "is_active"]),
        ]

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "code": self.code,
            "description": self.description,
            "discount_type": self.discount_type,
            "discount_value": self.discount_value,
            "min_order_paise": self.min_order_paise,
            "max_discount_paise": self.max_discount_paise,
            "max_uses": self.max_uses,
            "uses_count": self.uses_count,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_until": self.valid_until.isoformat() if self.valid_until else None,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat(),
        }


class ShippingRule(models.Model):
    RULE_EXACT = "pincode_exact"
    RULE_PREFIX = "pincode_prefix"
    RULE_DEFAULT = "flat_default"
    RULE_CHOICES = [
        (RULE_EXACT, "Exact Pincode Match"),
        (RULE_PREFIX, "Pincode Prefix Match"),
        (RULE_DEFAULT, "Flat / Default Rule"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="shipping_rules")
    name = models.CharField(max_length=120)
    rule_type = models.CharField(max_length=24, choices=RULE_CHOICES, default=RULE_DEFAULT)
    pincode_pattern = models.CharField(max_length=300, blank=True, default="*")
    is_serviceable = models.BooleanField(default=True)
    shipping_charge_paise = models.PositiveIntegerField(default=0)
    free_above_paise = models.PositiveIntegerField(null=True, blank=True)
    estimated_days = models.CharField(max_length=64, blank=True, default="3-5 business days")
    priority = models.PositiveIntegerField(default=10)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "created_at"]
        indexes = [
            models.Index(fields=["merchant", "is_active", "priority"]),
        ]

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "rule_type": self.rule_type,
            "pincode_pattern": self.pincode_pattern,
            "is_serviceable": self.is_serviceable,
            "shipping_charge_paise": self.shipping_charge_paise,
            "shipping_charge_inr": round(self.shipping_charge_paise / 100.0, 2),
            "free_above_paise": self.free_above_paise,
            "estimated_days": self.estimated_days,
            "priority": self.priority,
            "is_active": self.is_active,
        }


class Cart(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="carts")
    customer = models.ForeignKey(TelegramCustomer, on_delete=models.CASCADE, related_name="carts")
    coupon = models.ForeignKey(Coupon, on_delete=models.SET_NULL, null=True, blank=True, related_name="carts")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["merchant", "customer"], name="uniq_cart_merchant_customer"),
        ]


class CartItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    customization_note = models.CharField(max_length=240, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["cart", "product"]),
        ]

    @property
    def unit_price_paise(self) -> int:
        if self.variant_id and self.variant:
            return self.variant.effective_price_paise
        return self.product.price_paise

    @property
    def available_stock(self) -> int:
        if self.variant_id and self.variant:
            return self.variant.stock_quantity if self.variant.is_active else 0
        return self.product.stock_quantity
