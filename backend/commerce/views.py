"""Merchant-scoped APIs for Coupons, Shipping Rules, and Customers."""

from __future__ import annotations

from django.db.models import Count
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.auth import IsMerchantMember
from accounts.models import MerchantUser, record_audit_log
from commerce.models import Coupon, ShippingRule, TelegramCustomer


def _check_role(request, allowed_roles):
    if request.user.role not in allowed_roles:
        return Response({"detail": "Insufficient permissions."}, status=status.HTTP_403_FORBIDDEN)
    return None


@api_view(["GET", "POST"])
@permission_classes([IsMerchantMember])
def coupons_view(request):
    merchant = request.user.merchant
    if request.method == "GET":
        coupons = Coupon.objects.filter(merchant=merchant).order_by("-created_at")
        return Response({"coupons": [c.to_dict() for c in coupons]})

    denied = _check_role(request, (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER))
    if denied:
        return denied

    code = (request.data.get("code") or "").strip().upper()
    if not code or len(code) < 2:
        return Response({"detail": "Coupon code is required (min 2 characters)."}, status=status.HTTP_400_BAD_REQUEST)
    if Coupon.objects.filter(merchant=merchant, code=code).exists():
        return Response({"detail": "Coupon code already exists."}, status=status.HTTP_409_CONFLICT)

    discount_type = (request.data.get("discount_type") or Coupon.TYPE_PERCENT).strip()
    if discount_type not in (Coupon.TYPE_PERCENT, Coupon.TYPE_FLAT):
        return Response({"detail": "discount_type must be 'percent' or 'flat'."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        discount_value = int(request.data.get("discount_value", 0))
        min_order_paise = int(request.data.get("min_order_paise", 0))
        max_discount_paise = (
            int(request.data["max_discount_paise"])
            if request.data.get("max_discount_paise") not in (None, "")
            else None
        )
        max_uses = (
            int(request.data["max_uses"])
            if request.data.get("max_uses") not in (None, "")
            else None
        )
    except (TypeError, ValueError):
        return Response({"detail": "Numeric coupon fields must be integers."}, status=status.HTTP_400_BAD_REQUEST)

    if discount_value <= 0 or (discount_type == Coupon.TYPE_PERCENT and discount_value > 100):
        return Response({"detail": "Invalid discount_value."}, status=status.HTTP_400_BAD_REQUEST)

    valid_from = parse_datetime(request.data["valid_from"]) if request.data.get("valid_from") else None
    valid_until = parse_datetime(request.data["valid_until"]) if request.data.get("valid_until") else None

    coupon = Coupon.objects.create(
        merchant=merchant,
        code=code,
        description=(request.data.get("description") or "").strip()[:200],
        discount_type=discount_type,
        discount_value=discount_value,
        min_order_paise=max(0, min_order_paise),
        max_discount_paise=max_discount_paise,
        max_uses=max_uses,
        valid_from=valid_from,
        valid_until=valid_until,
        is_active=bool(request.data.get("is_active", True)),
    )
    record_audit_log(
        merchant,
        "coupon.created",
        actor_email=request.user.email,
        resource_type="coupon",
        resource_id=coupon.id,
        request=request,
        metadata={"code": coupon.code},
    )
    return Response({"coupon": coupon.to_dict()}, status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsMerchantMember])
def coupon_detail_view(request, coupon_id):
    merchant = request.user.merchant
    coupon = Coupon.objects.filter(merchant=merchant, id=coupon_id).first()
    if not coupon:
        return Response({"detail": "Coupon not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        return Response({"coupon": coupon.to_dict()})

    denied = _check_role(request, (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER))
    if denied:
        return denied

    if request.method == "DELETE":
        code = coupon.code
        coupon.delete()
        record_audit_log(
            merchant,
            "coupon.deleted",
            actor_email=request.user.email,
            resource_type="coupon",
            resource_id=coupon_id,
            request=request,
            metadata={"code": code},
        )
        return Response({"deleted": True})

    for field in ("description", "discount_type"):
        if field in request.data:
            setattr(coupon, field, str(request.data[field]).strip())
    for int_field in ("discount_value", "min_order_paise", "max_discount_paise", "max_uses"):
        if int_field in request.data:
            val = request.data[int_field]
            setattr(coupon, int_field, int(val) if val not in (None, "") else None)
    if "is_active" in request.data:
        coupon.is_active = bool(request.data["is_active"])
    if "valid_from" in request.data:
        coupon.valid_from = parse_datetime(request.data["valid_from"]) if request.data["valid_from"] else None
    if "valid_until" in request.data:
        coupon.valid_until = parse_datetime(request.data["valid_until"]) if request.data["valid_until"] else None
    coupon.save()
    return Response({"coupon": coupon.to_dict()})


@api_view(["GET", "POST"])
@permission_classes([IsMerchantMember])
def shipping_rules_view(request):
    merchant = request.user.merchant
    if request.method == "GET":
        rules = ShippingRule.objects.filter(merchant=merchant).order_by("priority", "created_at")
        return Response({"shipping_rules": [r.to_dict() for r in rules]})

    denied = _check_role(request, (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER))
    if denied:
        return denied

    name = (request.data.get("name") or "").strip()
    if not name:
        return Response({"detail": "Shipping rule name is required."}, status=status.HTTP_400_BAD_REQUEST)
    rule_type = (request.data.get("rule_type") or ShippingRule.RULE_DEFAULT).strip()
    if rule_type not in (ShippingRule.RULE_EXACT, ShippingRule.RULE_PREFIX, ShippingRule.RULE_DEFAULT):
        return Response({"detail": "Invalid rule_type."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        charge = int(request.data.get("shipping_charge_paise", 0))
        free_above = (
            int(request.data["free_above_paise"])
            if request.data.get("free_above_paise") not in (None, "")
            else None
        )
        priority = int(request.data.get("priority", 10))
    except (TypeError, ValueError):
        return Response({"detail": "Numeric shipping fields must be integers."}, status=status.HTTP_400_BAD_REQUEST)

    rule = ShippingRule.objects.create(
        merchant=merchant,
        name=name[:120],
        rule_type=rule_type,
        pincode_pattern=(request.data.get("pincode_pattern") or "*").strip()[:300],
        is_serviceable=bool(request.data.get("is_serviceable", True)),
        shipping_charge_paise=max(0, charge),
        free_above_paise=free_above,
        estimated_days=(request.data.get("estimated_days") or "3-5 business days").strip()[:64],
        priority=max(0, priority),
        is_active=bool(request.data.get("is_active", True)),
    )
    record_audit_log(
        merchant,
        "shipping_rule.created",
        actor_email=request.user.email,
        resource_type="shipping_rule",
        resource_id=rule.id,
        request=request,
        metadata={"name": rule.name, "rule_type": rule.rule_type},
    )
    return Response({"shipping_rule": rule.to_dict()}, status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsMerchantMember])
def shipping_rule_detail_view(request, rule_id):
    merchant = request.user.merchant
    rule = ShippingRule.objects.filter(merchant=merchant, id=rule_id).first()
    if not rule:
        return Response({"detail": "Shipping rule not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        return Response({"shipping_rule": rule.to_dict()})

    denied = _check_role(request, (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER))
    if denied:
        return denied

    if request.method == "DELETE":
        rule.delete()
        return Response({"deleted": True})

    for field in ("name", "rule_type", "pincode_pattern", "estimated_days"):
        if field in request.data:
            setattr(rule, field, str(request.data[field]).strip())
    for int_field in ("shipping_charge_paise", "free_above_paise", "priority"):
        if int_field in request.data:
            val = request.data[int_field]
            setattr(rule, int_field, int(val) if val not in (None, "") else None)
    for bool_field in ("is_serviceable", "is_active"):
        if bool_field in request.data:
            setattr(rule, bool_field, bool(request.data[bool_field]))
    rule.save()
    return Response({"shipping_rule": rule.to_dict()})


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def customers_view(request):
    merchant = request.user.merchant
    qs = (
        TelegramCustomer.objects.filter(merchant=merchant)
        .annotate(order_count=Count("orders"))
        .order_by("-last_interaction_at")
    )
    data = []
    for c in qs[:200]:
        d = c.to_dict()
        d["order_count"] = c.order_count
        d["addresses"] = [a.to_dict() for a in c.addresses.all()[:5]]
        data.append(d)
    return Response({"customers": data})
