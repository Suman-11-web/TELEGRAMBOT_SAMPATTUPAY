"""Orders, SampattuPay Webhook Receiver, Support Enquiries, Notifications, and Analytics APIs."""

from __future__ import annotations

from django.db.models import Count, Sum
from django.http import HttpResponse
from django.utils.html import escape
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts.auth import IsMerchantMember
from accounts.models import Merchant, MerchantUser, record_audit_log
from catalog.models import Category, Product
from commerce.models import Coupon, TelegramCustomer
from orders.models import NotificationLog, Order, SupportEnquiry
from orders.services import (
    process_sampattupay_webhook,
    send_idempotent_telegram_notification,
    sync_order_payment_status,
    update_order_fulfilment,
)


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def orders_list_view(request):
    merchant = request.user.merchant
    qs = Order.objects.filter(merchant=merchant).select_related("customer").prefetch_related("items", "status_audits")
    pay_status = request.query_params.get("payment_status")
    fulfil_status = request.query_params.get("fulfilment_status")
    if pay_status:
        qs = qs.filter(payment_status=pay_status)
    if fulfil_status:
        qs = qs.filter(fulfilment_status=fulfil_status)
    return Response({"orders": [o.to_dict() for o in qs[:200]]})


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def order_detail_view(request, order_id):
    merchant = request.user.merchant
    order = (
        Order.objects.filter(merchant=merchant, id=order_id)
        .select_related("customer")
        .prefetch_related("items", "status_audits")
        .first()
    )
    if not order:
        return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response({"order": order.to_dict()})


@api_view(["PATCH"])
@permission_classes([IsMerchantMember])
def order_fulfilment_update_view(request, order_id):
    if request.user.role not in (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER, MerchantUser.ROLE_STAFF):
        return Response({"detail": "Insufficient permissions."}, status=status.HTTP_403_FORBIDDEN)

    merchant = request.user.merchant
    order = Order.objects.filter(merchant=merchant, id=order_id).select_related("customer").first()
    if not order:
        return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

    new_status = (request.data.get("fulfilment_status") or "").strip().lower()
    valid = {c[0] for c in Order.FULFILMENT_STATUS_CHOICES}
    if new_status not in valid:
        return Response(
            {"detail": f"Invalid fulfilment_status. Must be one of: {', '.join(sorted(valid))}."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    order = update_order_fulfilment(
        merchant,
        order,
        new_status,
        actor_email=request.user.email,
        tracking_number=(request.data.get("tracking_number") or "").strip(),
        tracking_carrier=(request.data.get("tracking_carrier") or "").strip(),
        note=(request.data.get("note") or "").strip(),
    )
    record_audit_log(
        merchant,
        "order.fulfilment_updated",
        actor_email=request.user.email,
        resource_type="order",
        resource_id=order.id,
        request=request,
        metadata={"order_number": order.order_number, "fulfilment_status": new_status},
    )
    return Response({"order": order.to_dict()})


@api_view(["POST"])
@permission_classes([IsMerchantMember])
def order_payment_sync_view(request, order_id):
    merchant = request.user.merchant
    order = Order.objects.filter(merchant=merchant, id=order_id).select_related("customer").first()
    if not order:
        return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

    order, err = sync_order_payment_status(merchant, order, actor_email=request.user.email)
    if err:
        return Response({"detail": err, "order": order.to_dict()}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({"order": order.to_dict()})


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def pay_launcher_view(request, order_id):
    """Hosted HTTPS UPI launcher page for Telegram's 'Pay via SampattuPay' button."""
    order = Order.objects.select_related("merchant").filter(id=order_id).first()
    if not order:
        return HttpResponse("<h2>Order not found.</h2>", status=404)
    if order.payment_status == Order.PAY_PENDING:
        sync_order_payment_status(order.merchant, order, actor_email="pay_page")
        order.refresh_from_db()
    upi_link = (order.shipping_address_snapshot or {}).get("_upi_deep_link") or ""
    payable_paise = int((order.shipping_address_snapshot or {}).get("_payable_amount_paise") or order.total_paise)
    amt = f"{payable_paise / 100.0:.2f}"
    store = escape(order.merchant.store_name)
    order_num = escape(order.order_number)
    ref = escape(order.sampattupay_transaction_ref or "")
    is_paid = order.payment_status == Order.PAY_PAID
    status_badge = (
        '<div style="background:#d1fae5;color:#065f46;padding:12px;border-radius:10px;font-weight:700;margin:16px 0">✅ Payment Confirmed! You can return to Telegram.</div>'
        if is_paid
        else f'<a href="{escape(upi_link)}" style="display:block;background:#4f46e5;color:#fff;text-decoration:none;padding:14px 20px;border-radius:10px;font-weight:700;margin:16px 0">📱 Open UPI App (GPay / PhonePe / Paytm / FamApp)</a>'
        if upi_link
        else '<div style="padding:12px;background:#fef3c7;border-radius:10px">Scan the QR code sent in Telegram to complete payment.</div>'
    )
    refresh_meta = "" if is_paid else '<meta http-equiv="refresh" content="5">'
    html = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">{refresh_meta}<title>Pay {store}</title></head><body style="font-family:-apple-system,BlinkMacSystemFont,sans-serif;background:#0f172a;color:#0f172a;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;padding:16px"><div style="background:#fff;border-radius:16px;padding:24px;max-width:400px;width:100%;text-align:center;box-shadow:0 20px 40px rgba(0,0,0,.3)"><div style="font-size:13px;color:#64748b;font-weight:600">SampattuPay v6.0 • Universal UPI AutoSync</div><h2 style="margin:8px 0 4px">{store}</h2><div style="font-size:32px;font-weight:800;color:#4f46e5;margin:8px 0">₹{amt}</div><div style="font-size:12px;color:#475569">Order: <b>{order_num}</b><br>Ref: <b>{ref}</b></div>{status_badge}<div style="font-size:11px;color:#94a3b8;margin-top:12px">Status: <b>{escape(order.payment_status.upper())}</b> • Auto-refreshes every 5s</div></div></body></html>"""
    return HttpResponse(html)


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def sampattupay_webhook_view(request, webhook_uid):
    """Per-merchant signed SampattuPay webhook endpoint."""
    merchant = Merchant.objects.filter(webhook_uid=webhook_uid, status=Merchant.STATUS_ACTIVE).first()
    if not merchant:
        return Response({"detail": "Unknown webhook endpoint."}, status=status.HTTP_404_NOT_FOUND)

    code, body = process_sampattupay_webhook(merchant, request.META, request.body or b"")
    return Response(body, status=code)


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def notifications_log_view(request):
    merchant = request.user.merchant
    logs = NotificationLog.objects.filter(merchant=merchant).order_by("-created_at")[:100]
    return Response({"notifications": [n.to_dict() for n in logs]})


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def support_enquiries_view(request):
    merchant = request.user.merchant
    enquiries = SupportEnquiry.objects.filter(merchant=merchant).select_related("customer").order_by("-created_at")[:100]
    return Response({"enquiries": [e.to_dict() for e in enquiries]})


@api_view(["POST"])
@permission_classes([IsMerchantMember])
def support_enquiry_reply_view(request, enquiry_id):
    merchant = request.user.merchant
    enquiry = SupportEnquiry.objects.filter(merchant=merchant, id=enquiry_id).select_related("customer").first()
    if not enquiry:
        return Response({"detail": "Enquiry not found."}, status=status.HTTP_404_NOT_FOUND)

    reply_text = (request.data.get("reply") or "").strip()
    if not reply_text:
        return Response({"detail": "Reply text is required."}, status=status.HTTP_400_BAD_REQUEST)

    enquiry.merchant_reply = reply_text
    enquiry.status = SupportEnquiry.STATUS_REPLIED
    enquiry.save(update_fields=["merchant_reply", "status", "updated_at"])

    send_idempotent_telegram_notification(
        merchant,
        recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
        chat_id=enquiry.customer.telegram_chat_id,
        text=f"💬 <b>Reply from {merchant.store_name} Support</b>\n\n{reply_text}",
        dedup_key=f"customer:support_reply:{enquiry.id}:{enquiry.updated_at.timestamp()}",
        event_key="customer_support_reply",
    )
    return Response({"enquiry": enquiry.to_dict()})


@api_view(["GET"])
@permission_classes([IsMerchantMember])
def analytics_overview_view(request):
    merchant = request.user.merchant
    orders_qs = Order.objects.filter(merchant=merchant)
    paid_qs = orders_qs.filter(payment_status=Order.PAY_PAID)

    total_orders = orders_qs.count()
    paid_orders = paid_qs.count()
    pending_orders = orders_qs.filter(payment_status=Order.PAY_PENDING).count()
    revenue_paise = paid_qs.aggregate(total=Sum("total_paise"))["total"] or 0

    fulfilment_breakdown = dict(
        orders_qs.values_list("fulfilment_status").annotate(c=Count("id"))
    )
    payment_breakdown = dict(
        orders_qs.values_list("payment_status").annotate(c=Count("id"))
    )

    products_count = Product.objects.filter(merchant=merchant).exclude(status=Product.STATUS_ARCHIVED).count()
    low_stock_products = (
        Product.objects.filter(merchant=merchant, status=Product.STATUS_ACTIVE, stock_quantity__lte=5).count()
    )
    categories_count = Category.objects.filter(merchant=merchant, is_active=True).count()
    customers_count = TelegramCustomer.objects.filter(merchant=merchant).count()
    active_coupons_count = Coupon.objects.filter(merchant=merchant, is_active=True).count()
    open_enquiries_count = SupportEnquiry.objects.filter(merchant=merchant, status=SupportEnquiry.STATUS_OPEN).count()

    return Response(
        {
            "analytics": {
                "total_orders": total_orders,
                "paid_orders": paid_orders,
                "pending_orders": pending_orders,
                "revenue_paise": revenue_paise,
                "revenue_inr": round(revenue_paise / 100.0, 2),
                "average_order_value_inr": round((revenue_paise / paid_orders) / 100.0, 2) if paid_orders else 0.0,
                "products_count": products_count,
                "low_stock_products": low_stock_products,
                "categories_count": categories_count,
                "customers_count": customers_count,
                "active_coupons_count": active_coupons_count,
                "open_enquiries_count": open_enquiries_count,
                "fulfilment_breakdown": fulfilment_breakdown,
                "payment_breakdown": payment_breakdown,
            }
        }
    )
