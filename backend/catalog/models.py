"""Category, Product, ProductImage (4-5+ gallery), and ProductVariant models."""

from __future__ import annotations

import secrets
import uuid

from django.db import models
from django.utils.text import slugify

from accounts.models import Merchant


class Category(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=150)
    description = models.TextField(blank=True, default="")
    image = models.ImageField(upload_to="category_images/", blank=True, null=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "slug"], name="uniq_category_merchant_slug"),
        ]
        indexes = [
            models.Index(fields=["merchant", "is_active", "sort_order"]),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:120] or "category"
            candidate = base
            while Category.objects.filter(merchant=self.merchant, slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base}-{secrets.token_hex(2)}"
            self.slug = candidate
        super().save(*args, **kwargs)

    def to_dict(self, request=None) -> dict:
        img_url = ""
        if self.image:
            try:
                img_url = request.build_absolute_uri(self.image.url) if request else self.image.url
            except Exception:
                img_url = ""
        return {
            "id": str(self.id),
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "image_url": img_url,
            "sort_order": self.sort_order,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class Product(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_DRAFT = "draft"
    STATUS_ARCHIVED = "archived"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_DRAFT, "Draft"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="products")
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="products"
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220)
    description = models.TextField(blank=True, default="")
    sku = models.CharField(max_length=80, blank=True, default="")
    price_paise = models.PositiveIntegerField(default=0)
    stock_quantity = models.PositiveIntegerField(default=0)
    low_stock_threshold = models.PositiveIntegerField(default=5)
    is_available = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    customization_options = models.JSONField(default=list)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["merchant", "slug"], name="uniq_product_merchant_slug"),
        ]
        indexes = [
            models.Index(fields=["merchant", "status", "is_available"]),
            models.Index(fields=["merchant", "category"]),
            models.Index(fields=["merchant", "sku"]),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:180] or "product"
            candidate = base
            while Product.objects.filter(merchant=self.merchant, slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base}-{secrets.token_hex(2)}"
            self.slug = candidate
        super().save(*args, **kwargs)

    @property
    def is_purchasable(self) -> bool:
        if self.status != self.STATUS_ACTIVE or not self.is_available:
            return False
        active_variants = list(self.variants.filter(is_active=True))
        if active_variants:
            return any(v.stock_quantity > 0 for v in active_variants)
        return self.stock_quantity > 0

    def to_dict(self, request=None) -> dict:
        images = [img.to_dict(request) for img in self.images.all().order_by("sort_order", "created_at")]
        variants = [v.to_dict() for v in self.variants.all().order_by("created_at")]
        return {
            "id": str(self.id),
            "category_id": str(self.category_id) if self.category_id else None,
            "category_name": self.category.name if self.category else "",
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "sku": self.sku,
            "price_paise": self.price_paise,
            "price_inr": round(self.price_paise / 100.0, 2),
            "stock_quantity": self.stock_quantity,
            "low_stock_threshold": self.low_stock_threshold,
            "is_available": self.is_available,
            "status": self.status,
            "is_purchasable": self.is_purchasable,
            "customization_options": self.customization_options,
            "images": images,
            "variants": variants,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class ProductImage(models.Model):
    MAX_IMAGES_PER_PRODUCT = 8

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="product_images/")
    alt_text = models.CharField(max_length=160, blank=True, default="")
    sort_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "created_at"]
        indexes = [
            models.Index(fields=["product", "sort_order"]),
        ]

    def to_dict(self, request=None) -> dict:
        url = ""
        if self.image:
            try:
                url = request.build_absolute_uri(self.image.url) if request else self.image.url
            except Exception:
                url = ""
        return {
            "id": str(self.id),
            "url": url,
            "alt_text": self.alt_text,
            "sort_order": self.sort_order,
            "is_primary": self.is_primary,
        }


class ProductVariant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    name = models.CharField(max_length=160)
    size = models.CharField(max_length=64, blank=True, default="")
    color = models.CharField(max_length=64, blank=True, default="")
    quantity_label = models.CharField(max_length=64, blank=True, default="")
    custom_options = models.JSONField(default=dict)
    sku = models.CharField(max_length=80, blank=True, default="")
    price_paise = models.PositiveIntegerField(null=True, blank=True)
    stock_quantity = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["product", "is_active"]),
        ]

    @property
    def effective_price_paise(self) -> int:
        return self.price_paise if self.price_paise is not None else self.product.price_paise

    def to_dict(self) -> dict:
        eff = self.effective_price_paise
        return {
            "id": str(self.id),
            "product_id": str(self.product_id),
            "name": self.name,
            "size": self.size,
            "color": self.color,
            "quantity_label": self.quantity_label,
            "custom_options": self.custom_options,
            "sku": self.sku,
            "price_paise": self.price_paise,
            "effective_price_paise": eff,
            "effective_price_inr": round(eff / 100.0, 2),
            "stock_quantity": self.stock_quantity,
            "is_active": self.is_active,
        }
