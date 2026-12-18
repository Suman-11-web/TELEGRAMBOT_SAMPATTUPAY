"""Authoritative server-side pricing, coupon, stock, and shipping engine."""

from __future__ import annotations

from django.utils import timezone

from accounts.models import Merchant
from catalog.models import Product
from commerce.models import Cart, Coupon, ShippingRule
from core.validators import validate_indian_pincode


def validate_and_calculate_coupon(
    merchant: Merchant, code: str, subtotal_paise: int
) -> tuple[Coupon | None, int, str]:
    cleaned = (code or "").strip().upper()
    if not cleaned:
        return None, 0, "Coupon code is required."
    coupon = Coupon.objects.filter(merchant=merchant, code=cleaned, is_active=True).first()
    if not coupon:
        return None, 0, "Invalid or inactive coupon code."

    now = timezone.now()
    if coupon.valid_from and now < coupon.valid_from:
        return None, 0, "This coupon is not active yet."
    if coupon.valid_until and now > coupon.valid_until:
        return None, 0, "This coupon has expired."
    if coupon.max_uses is not None and coupon.uses_count >= coupon.max_uses:
        return None, 0, "This coupon has reached its usage limit."
    if subtotal_paise < coupon.min_order_paise:
        min_inr = coupon.min_order_paise / 100.0
        return None, 0, f"Minimum order amount for {coupon.code} is ₹{min_inr:.2f}."

    if coupon.discount_type == Coupon.TYPE_PERCENT:
        pct = min(max(coupon.discount_value, 0), 100)
        discount = (subtotal_paise * pct) // 100
        if coupon.max_discount_paise is not None:
            discount = min(discount, coupon.max_discount_paise)
    else:
        discount = min(coupon.discount_value, subtotal_paise)

    discount = max(0, min(discount, subtotal_paise))
    return coupon, discount, ""


def calculate_shipping(
    merchant: Merchant, subtotal_paise: int, pincode: str | None = None
) -> dict:
    rules = list(ShippingRule.objects.filter(merchant=merchant, is_active=True).order_by("priority", "created_at"))
    if not rules:
        return {
            "serviceable": True,
            "shipping_paise": 0,
            "rule_name": "Standard Free Shipping",
            "estimated_days": "3-5 business days",
            "message": "",
        }

    pin = (pincode or "").strip()
    if pin:
        if not validate_indian_pincode(pin):
            return {
                "serviceable": False,
                "shipping_paise": 0,
                "rule_name": "",
                "estimated_days": "",
                "message": "Please enter a valid 6-digit Indian pincode.",
            }

    matched: ShippingRule | None = None
    # 1. Exact pincode rules
    if pin:
        for rule in rules:
            if rule.rule_type == ShippingRule.RULE_EXACT:
                tokens = [t.strip() for t in rule.pincode_pattern.split(",") if t.strip()]
                if pin in tokens:
                    matched = rule
                    break
    # 2. Prefix pincode rules
    if matched is None and pin:
        for rule in rules:
            if rule.rule_type == ShippingRule.RULE_PREFIX:
                tokens = [t.strip() for t in rule.pincode_pattern.split(",") if t.strip()]
                if any(pin.startswith(prefix) for prefix in tokens):
                    matched = rule
                    break
    # 3. Default / flat rule
    if matched is None:
        for rule in rules:
            if rule.rule_type == ShippingRule.RULE_DEFAULT:
                matched = rule
                break

    if matched is None:
        return {
            "serviceable": False,
            "shipping_paise": 0,
            "rule_name": "",
            "estimated_days": "",
            "message": f"Sorry, delivery is currently not available for pincode {pin}." if pin else "Enter your pincode to check delivery availability.",
        }

    if not matched.is_serviceable:
        return {
            "serviceable": False,
            "shipping_paise": 0,
            "rule_name": matched.name,
            "estimated_days": "",
            "message": f"Sorry, delivery is currently unavailable for pincode {pin}.",
        }

    charge = matched.shipping_charge_paise
    if matched.free_above_paise is not None and subtotal_paise >= matched.free_above_paise:
        charge = 0

    return {
        "serviceable": True,
        "shipping_paise": charge,
        "rule_name": matched.name,
        "estimated_days": matched.estimated_days,
        "message": "",
    }


def calculate_cart_summary(cart: Cart, pincode: str | None = None) -> dict:
    """Server-authoritative cart pricing & stock verification."""
    items_qs = cart.items.select_related("product", "variant").order_by("created_at")
    items_out = []
    issues = []
    subtotal_paise = 0

    for item in items_qs:
        product = item.product
        variant = item.variant
        if product.merchant_id != cart.merchant_id:
            issues.append(f"{product.name} does not belong to this store.")
            continue
        if product.status != Product.STATUS_ACTIVE or not product.is_available:
            issues.append(f"{product.name} is currently unavailable.")
        if variant and (variant.product_id != product.id or not variant.is_active):
            issues.append(f"Selected variant for {product.name} is unavailable.")
        if item.quantity <= 0:
            issues.append(f"Invalid quantity for {product.name}.")
        if item.available_stock < item.quantity:
            issues.append(
                f"Only {item.available_stock} unit(s) left for {product.name}"
                + (f" ({variant.name})" if variant else "")
                + "."
            )

        unit_price = item.unit_price_paise
        line_total = unit_price * item.quantity
        subtotal_paise += line_total
        items_out.append(
            {
                "id": str(item.id),
                "product_id": str(product.id),
                "product_name": product.name,
                "variant_id": str(variant.id) if variant else None,
                "variant_name": variant.name if variant else "",
                "quantity": item.quantity,
                "unit_price_paise": unit_price,
                "line_total_paise": line_total,
                "available_stock": item.available_stock,
                "customization_note": item.customization_note,
            }
        )

    discount_paise = 0
    coupon_code = ""
    coupon_error = ""
    if cart.coupon_id and cart.coupon:
        c, disc, err = validate_and_calculate_coupon(cart.merchant, cart.coupon.code, subtotal_paise)
        if err:
            coupon_error = err
        else:
            discount_paise = disc
            coupon_code = c.code if c else ""

    discounted_subtotal = max(0, subtotal_paise - discount_paise)
    shipping = calculate_shipping(cart.merchant, discounted_subtotal, pincode=pincode)
    shipping_paise = shipping["shipping_paise"] if shipping["serviceable"] else 0
    total_paise = discounted_subtotal + shipping_paise

    return {
        "items": items_out,
        "item_count": sum(i["quantity"] for i in items_out),
        "subtotal_paise": subtotal_paise,
        "discount_paise": discount_paise,
        "coupon_code": coupon_code,
        "coupon_error": coupon_error,
        "shipping_paise": shipping_paise,
        "shipping_rule_name": shipping["rule_name"],
        "estimated_days": shipping["estimated_days"],
        "serviceable": shipping["serviceable"],
        "shipping_message": shipping["message"],
        "total_paise": total_paise,
        "issues": issues,
        "can_checkout": bool(items_out) and not issues and shipping["serviceable"],
    }
