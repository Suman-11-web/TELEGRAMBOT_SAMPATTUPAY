"""Atomic order creation, verified payment webhook processing, fulfilment updates, and idempotent notifications."""

from __future__ import annotations

import json
import logging
import secrets
import sys
import threading
import time

from django.conf import settings
from django.db import IntegrityError, close_old_connections, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from accounts.models import Merchant, record_audit_log
from catalog.models import Product, ProductVariant
from commerce.models import Cart, Coupon, CustomerAddress, TelegramCustomer
from commerce.pricing import calculate_shipping, validate_and_calculate_coupon
from orders.models import (
    NotificationLog,
    Order,
    OrderItem,
    OrderStatusAudit,
    PaymentWebhookEvent,
)
from orders.sampattupay_service import (
    SampattuPayClient,
    SampattuPayError,
    verify_sampattupay_webhook_signature,
)
from telegram_bots.client import TelegramAPIClient, TelegramAPIError
from telegram_bots.models import TelegramBot

logger = logging.getLogger(__name__)

_WATCHER_LOCK = threading.Lock()
_ACTIVE_WATCHERS: set[str] = set()


def _inr(paise: int) -> str:
    return f"₹{paise / 100.0:.2f}"


def send_idempotent_telegram_notification(
    merchant: Merchant,
    *,
    recipient_type: str,
    chat_id: str | int,
    text: str,
    dedup_key: str,
    event_key: str,
    order: Order | None = None,
    reply_markup: dict | None = None,
) -> bool:
    """Sends a Telegram notification at most once per (merchant, dedup_key)."""
    if not chat_id:
        return False

    try:
        log = NotificationLog.objects.create(
            merchant=merchant,
            order=order,
            recipient_type=recipient_type,
            recipient_chat_id=str(chat_id),
            event_key=event_key,
            dedup_key=dedup_key[:160],
            status=NotificationLog.STATUS_SKIPPED,
        )
    except IntegrityError:
        # Already sent or attempted for this exact dedup_key
        return False

    bot = TelegramBot.objects.filter(merchant=merchant, status=TelegramBot.STATUS_CONNECTED, is_active=True).first()
    if not bot or not bot.token_encrypted:
        log.status = NotificationLog.STATUS_SKIPPED
        log.error_message = "No connected Telegram bot."
        log.save(update_fields=["status", "error_message"])
        return False

    try:
        client = TelegramAPIClient(bot.get_token())
        client.send_message(chat_id, text, reply_markup=reply_markup)
        log.status = NotificationLog.STATUS_SENT
        log.save(update_fields=["status"])
        return True
    except TelegramAPIError as exc:
        log.status = NotificationLog.STATUS_FAILED
        log.error_message = str(exc)[:240]
        log.save(update_fields=["status", "error_message"])
        logger.warning("Notification delivery failed for merchant %s: %s", merchant.id, exc)
        return False


def _notify_merchant_if_enabled(merchant: Merchant, pref_key: str, text: str, dedup_key: str, event_key: str, order=None):
    prefs = merchant.notification_prefs or {}
    chat_id = (prefs.get("merchant_telegram_chat_id") or "").strip()
    if not chat_id or not prefs.get(pref_key, True):
        return False
    return send_idempotent_telegram_notification(
        merchant,
        recipient_type=NotificationLog.RECIPIENT_MERCHANT,
        chat_id=chat_id,
        text=text,
        dedup_key=dedup_key,
        event_key=event_key,
        order=order,
    )


def _restore_order_stock(order: Order) -> None:
    if not order.stock_deducted:
        return
    for item in order.items.select_related("product", "variant"):
        if item.variant_id:
            ProductVariant.objects.filter(id=item.variant_id).update(
                stock_quantity=F("stock_quantity") + item.quantity
            )
        elif item.product_id:
            Product.objects.filter(id=item.product_id).update(
                stock_quantity=F("stock_quantity") + item.quantity
            )
    order.stock_deducted = False
    order.save(update_fields=["stock_deducted", "updated_at"])


def create_order_from_cart(
    merchant: Merchant,
    customer: TelegramCustomer,
    address: CustomerAddress,
    *,
    idempotency_key: str | None = None,
) -> tuple[Order | None, str]:
    """
    Atomically validates cart, stock, coupon, and shipping server-side, creates Order,
    reserves stock, and creates a SampattuPay server-locked checkout session.
    """
    idem = (idempotency_key or "").strip() or f"order-{customer.id}-{secrets.token_hex(8)}"

    existing = Order.objects.filter(merchant=merchant, idempotency_key=idem).first()
    if existing:
        return existing, ""

    low_stock_alerts: list[tuple[str, int]] = []

    with transaction.atomic():
        cart = (
            Cart.objects.select_for_update()
            .filter(merchant=merchant, customer=customer)
            .first()
        )
        if not cart:
            return None, "Your cart is empty."

        cart_items = list(cart.items.select_related("product", "variant").order_by("created_at"))
        if not cart_items:
            return None, "Your cart is empty."

        subtotal_paise = 0
        order_items_to_create: list[OrderItem] = []

        for ci in cart_items:
            product = Product.objects.select_for_update().get(id=ci.product_id)
            if product.merchant_id != merchant.id or product.status != Product.STATUS_ACTIVE or not product.is_available:
                return None, f"{product.name} is no longer available."

            variant = None
            if ci.variant_id:
                variant = ProductVariant.objects.select_for_update().get(id=ci.variant_id)
                if variant.product_id != product.id or not variant.is_active:
                    return None, f"Selected variant for {product.name} is no longer available."
                if variant.stock_quantity < ci.quantity:
                    return None, f"Only {variant.stock_quantity} left for {product.name} ({variant.name})."
                unit_price = variant.effective_price_paise
                variant.stock_quantity -= ci.quantity
                variant.save(update_fields=["stock_quantity", "updated_at"])
                if variant.stock_quantity <= product.low_stock_threshold:
                    low_stock_alerts.append((f"{product.name} ({variant.name})", variant.stock_quantity))
            else:
                if product.stock_quantity < ci.quantity:
                    return None, f"Only {product.stock_quantity} left for {product.name}."
                unit_price = product.price_paise
                product.stock_quantity -= ci.quantity
                product.save(update_fields=["stock_quantity", "updated_at"])
                if product.stock_quantity <= product.low_stock_threshold:
                    low_stock_alerts.append((product.name, product.stock_quantity))

            line_total = unit_price * ci.quantity
            subtotal_paise += line_total
            order_items_to_create.append(
                OrderItem(
                    product=product,
                    variant=variant,
                    product_name=product.name,
                    variant_name=variant.name if variant else "",
                    sku=(variant.sku if variant and variant.sku else product.sku),
                    unit_price_paise=unit_price,
                    quantity=ci.quantity,
                    line_total_paise=line_total,
                    customization_note=ci.customization_note,
                )
            )

        discount_paise = 0
        coupon_code = ""
        if cart.coupon_id:
            locked_coupon = Coupon.objects.select_for_update().filter(id=cart.coupon_id, merchant=merchant).first()
            if locked_coupon:
                c, disc, err = validate_and_calculate_coupon(merchant, locked_coupon.code, subtotal_paise)
                if err:
                    return None, f"Coupon error: {err}"
                discount_paise = disc
                coupon_code = locked_coupon.code
                locked_coupon.uses_count += 1
                locked_coupon.save(update_fields=["uses_count", "updated_at"])

        discounted_subtotal = max(0, subtotal_paise - discount_paise)
        shipping = calculate_shipping(merchant, discounted_subtotal, pincode=address.pincode)
        if not shipping["serviceable"]:
            return None, shipping["message"] or "Delivery is not available for this pincode."

        shipping_paise = shipping["shipping_paise"]
        total_paise = discounted_subtotal + shipping_paise
        if total_paise <= 0:
            return None, "Order total must be greater than ₹0.00."

        order = Order.objects.create(
            merchant=merchant,
            customer=customer,
            idempotency_key=idem,
            currency=(merchant.bot_config or {}).get("currency", "INR"),
            subtotal_paise=subtotal_paise,
            discount_paise=discount_paise,
            shipping_paise=shipping_paise,
            total_paise=total_paise,
            coupon_code=coupon_code,
            payment_status=Order.PAY_PENDING,
            fulfilment_status=Order.FULFIL_PENDING,
            shipping_address_snapshot=address.to_dict(),
            stock_deducted=True,
        )
        for oi in order_items_to_create:
            oi.order = order
        OrderItem.objects.bulk_create(order_items_to_create)

        # Clear cart after order is atomically created
        cart.items.all().delete()
        cart.coupon = None
        cart.save(update_fields=["coupon", "updated_at"])

    # Create SampattuPay payment session outside DB lock
    try:
        sp_client = SampattuPayClient(merchant)
        if merchant.sampattupay_checkout_mode == Merchant.CHECKOUT_MODE_EMBED:
            session_data = sp_client.create_embed_session(order)
        else:
            session_data = sp_client.create_checkout_session(order)

        order.sampattupay_session_token = session_data.get("session_token", "")
        order.sampattupay_status_token = session_data.get("status_token", "")
        order.sampattupay_transaction_ref = session_data.get("transaction_ref", "")
        order.sampattupay_status_url = session_data.get("status_url", "")
        upi_deep_link = session_data.get("upi_deep_link", "")
        payable_amount_paise = int(session_data.get("payable_amount_paise") or order.total_paise)
        unique_paise_applied = bool(session_data.get("unique_paise_applied"))
        order._upi_qr_data_url = session_data.get("upi_qr_data_url", "")
        order._upi_deep_link = upi_deep_link
        order._payable_amount_paise = payable_amount_paise
        order._unique_paise_applied = unique_paise_applied

        public_base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").rstrip("/")
        if merchant.sampattupay_checkout_mode == Merchant.CHECKOUT_MODE_EMBED:
            snap = dict(order.shipping_address_snapshot or {})
            if upi_deep_link:
                snap["_upi_deep_link"] = upi_deep_link
            snap["_payable_amount_paise"] = payable_amount_paise
            snap["_unique_paise_applied"] = unique_paise_applied
            order.shipping_address_snapshot = snap
            order.sampattupay_checkout_url = (
                f"{public_base}/api/pay/{order.id}" if (public_base and upi_deep_link) else session_data.get("checkout_url", "")
            )
        else:
            order.sampattupay_checkout_url = session_data.get("checkout_url", "")

        if session_data.get("expires_at"):
            order.sampattupay_expires_at = parse_datetime(str(session_data["expires_at"]))
        order.save(
            update_fields=[
                "sampattupay_session_token",
                "sampattupay_status_token",
                "sampattupay_transaction_ref",
                "sampattupay_checkout_url",
                "sampattupay_status_url",
                "sampattupay_expires_at",
                "shipping_address_snapshot",
                "updated_at",
            ]
        )
        _start_background_payment_watcher(merchant.id, order.id)
    except SampattuPayError as exc:
        logger.error("SampattuPay session creation failed for order %s: %s", order.order_number, exc)
        # Keep order as pending so merchant/customer can retry; return clear error
        record_audit_log(
            merchant,
            "order.payment_session_failed",
            resource_type="order",
            resource_id=order.id,
            metadata={"order_number": order.order_number, "error": str(exc)[:180]},
        )
        return order, str(exc)

    record_audit_log(
        merchant,
        "order.created",
        actor_email=f"tg:{customer.telegram_user_id}",
        resource_type="order",
        resource_id=order.id,
        metadata={"order_number": order.order_number, "total_paise": order.total_paise},
    )

    _notify_merchant_if_enabled(
        merchant,
        "notify_new_order",
        (
            f"🆕 <b>New Order Received</b>\n"
            f"Order: <code>{order.order_number}</code>\n"
            f"Customer: {address.full_name} ({address.phone})\n"
            f"Total: {_inr(order.total_paise)}\n"
            f"Payment: Pending via SampattuPay"
        ),
        dedup_key=f"merchant:new_order:{order.id}",
        event_key="merchant_new_order",
        order=order,
    )

    for label, qty in low_stock_alerts:
        _notify_merchant_if_enabled(
            merchant,
            "notify_low_stock",
            f"⚠️ <b>Low Stock Alert</b>\nItem: {label}\nRemaining Stock: {qty}",
            dedup_key=f"merchant:low_stock:{order.id}:{label[:60]}",
            event_key="merchant_low_stock",
            order=order,
        )

    return order, ""


def _transition_payment_status(
    merchant: Merchant,
    order: Order,
    new_payment_status: str,
    *,
    actor: str = "sampattupay_webhook",
    note: str = "",
    utr: str = "",
    verification_source: str = "",
    event_id: str = "",
) -> bool:
    """Applies verified payment status transitions with audit trail and idempotent notifications."""
    old_pay = order.payment_status
    if old_pay == Order.PAY_PAID and new_payment_status != Order.PAY_REFUNDED:
        # Never downgrade a verified paid order to failed/expired
        return False

    changed = old_pay != new_payment_status
    order.payment_status = new_payment_status
    if utr:
        order.sampattupay_utr = utr[:120]
    if verification_source:
        order.sampattupay_verification_source = verification_source[:64]

    if new_payment_status == Order.PAY_PAID:
        if not order.sampattupay_paid_at:
            order.sampattupay_paid_at = timezone.now()
        if order.fulfilment_status == Order.FULFIL_PENDING:
            old_fulfil = order.fulfilment_status
            order.fulfilment_status = Order.FULFIL_CONFIRMED
            OrderStatusAudit.objects.create(
                merchant=merchant,
                order=order,
                field_changed="fulfilment_status",
                old_value=old_fulfil,
                new_value=Order.FULFIL_CONFIRMED,
                actor=actor,
                note="Auto-confirmed upon verified SampattuPay payment.",
            )
    elif new_payment_status in (Order.PAY_FAILED, Order.PAY_EXPIRED, Order.PAY_CANCELLED):
        _restore_order_stock(order)

    order.save(
        update_fields=[
            "payment_status",
            "fulfilment_status",
            "sampattupay_utr",
            "sampattupay_verification_source",
            "sampattupay_paid_at",
            "updated_at",
        ]
    )

    if changed:
        OrderStatusAudit.objects.create(
            merchant=merchant,
            order=order,
            field_changed="payment_status",
            old_value=old_pay,
            new_value=new_payment_status,
            actor=actor,
            note=note[:240],
        )

    # Idempotent customer & merchant notifications
    if new_payment_status == Order.PAY_PAID:
        utr_line = f"\nUTR: <code>{order.sampattupay_utr}</code>" if order.sampattupay_utr else ""
        send_idempotent_telegram_notification(
            merchant,
            recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
            chat_id=order.customer.telegram_chat_id,
            text=(
                f"✅ <b>Payment Confirmed!</b>\n"
                f"Order: <code>{order.order_number}</code>\n"
                f"Amount Paid: {_inr(order.total_paise)}{utr_line}\n"
                f"Status: Confirmed — we're preparing your order."
            ),
            dedup_key=f"customer:paid:{order.id}",
            event_key="customer_payment_confirmed",
            order=order,
        )
        _notify_merchant_if_enabled(
            merchant,
            "notify_payment_success",
            (
                f"💰 <b>Payment Verified (SampattuPay)</b>\n"
                f"Order: <code>{order.order_number}</code>\n"
                f"Amount: {_inr(order.total_paise)}{utr_line}\n"
                f"Source: {order.sampattupay_verification_source or 'SampattuPay'}"
            ),
            dedup_key=f"merchant:paid:{order.id}",
            event_key="merchant_payment_success",
            order=order,
        )
    elif new_payment_status in (Order.PAY_FAILED, Order.PAY_EXPIRED):
        label = "Expired" if new_payment_status == Order.PAY_EXPIRED else "Failed"
        send_idempotent_telegram_notification(
            merchant,
            recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
            chat_id=order.customer.telegram_chat_id,
            text=(
                f"❌ <b>Payment {label}</b>\n"
                f"Order: <code>{order.order_number}</code>\n"
                f"Amount: {_inr(order.total_paise)}\n"
                f"Your reserved items were released. Use /shop to place a new order anytime."
            ),
            dedup_key=f"customer:{new_payment_status}:{order.id}",
            event_key=f"customer_payment_{new_payment_status}",
            order=order,
        )
        _notify_merchant_if_enabled(
            merchant,
            "notify_payment_failed",
            f"⚠️ <b>Payment {label}</b>\nOrder: <code>{order.order_number}</code> ({_inr(order.total_paise)})",
            dedup_key=f"merchant:{new_payment_status}:{order.id}",
            event_key=f"merchant_payment_{new_payment_status}",
            order=order,
        )
    elif new_payment_status == Order.PAY_UNDER_REVIEW:
        send_idempotent_telegram_notification(
            merchant,
            recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
            chat_id=order.customer.telegram_chat_id,
            text=(
                f"⏳ <b>Payment Under Verification</b>\n"
                f"Order: <code>{order.order_number}</code>\n"
                f"We received your UTR submission and SampattuPay is verifying it."
            ),
            dedup_key=f"customer:under_review:{order.id}:{event_id}",
            event_key="customer_payment_under_review",
            order=order,
        )

    return changed


def process_sampattupay_webhook(merchant: Merchant, headers: dict, raw_body_bytes: bytes) -> tuple[int, dict]:
    """
    Verifies and processes SampattuPay signed webhooks:
      1. Verify X-PayLoom-Signature-V2 (+ timestamp) or X-PayLoom-Signature using merchant's secret.
      2. Deduplicate on (merchant, X-PayLoom-Event-Id).
      3. Verify order ownership, amount_paise, and currency match before transitioning state.
    """
    secret = merchant.get_sampattupay_webhook_secret()
    sig_v2 = headers.get("HTTP_X_PAYLOOM_SIGNATURE_V2", "")
    ts = headers.get("HTTP_X_PAYLOOM_TIMESTAMP", "")
    sig_v1 = headers.get("HTTP_X_PAYLOOM_SIGNATURE", "")
    event_type = headers.get("HTTP_X_PAYLOOM_EVENT", "")
    event_id = headers.get("HTTP_X_PAYLOOM_EVENT_ID", "")
    delivery_id = headers.get("HTTP_X_PAYLOOM_DELIVERY_ID", "")

    sig_ok, sig_err = verify_sampattupay_webhook_signature(
        secret, raw_body_bytes, signature_v2=sig_v2, timestamp_str=ts, signature_v1=sig_v1
    )
    if not sig_ok:
        return 401, {"detail": sig_err}

    try:
        payload = json.loads(raw_body_bytes.decode("utf-8"))
    except ValueError:
        return 400, {"detail": "Invalid JSON webhook payload."}

    event_type = event_type or payload.get("event", "")
    event_id = event_id or payload.get("event_id") or f"evt-{secrets.token_hex(8)}"

    if event_type == "webhook.test_ping":
        return 200, {"ok": True, "event": "webhook.test_ping"}

    with transaction.atomic():
        try:
            evt_record = PaymentWebhookEvent.objects.create(
                merchant=merchant,
                event_id=event_id[:160],
                delivery_id=delivery_id[:160],
                event_type=event_type[:64],
                signature_valid=True,
                processed=False,
                payload_summary={
                    "event": event_type,
                    "order_id": payload.get("order_id") or payload.get("merchant_order_id", ""),
                    "transaction_ref": payload.get("transaction_ref", ""),
                },
            )
        except IntegrityError:
            return 200, {"ok": True, "duplicate": True}

        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        order_ref = (
            data.get("merchant_order_id")
            or data.get("order_id")
            or payload.get("merchant_order_id")
            or payload.get("order_id")
            or ""
        )
        tx_ref = data.get("transaction_ref") or payload.get("transaction_ref") or ""
        session_tok = data.get("session_token") or payload.get("session_token") or ""

        order = None
        if order_ref:
            order = Order.objects.select_for_update().filter(merchant=merchant, order_number=order_ref).first()
        if order is None and tx_ref:
            order = Order.objects.select_for_update().filter(merchant=merchant, sampattupay_transaction_ref=tx_ref).first()
        if order is None and session_tok:
            order = Order.objects.select_for_update().filter(merchant=merchant, sampattupay_session_token=session_tok).first()

        if order is None:
            evt_record.processing_result = "order_not_found_for_merchant"
            evt_record.save(update_fields=["processing_result"])
            return 404, {"detail": "Order not found for this merchant."}

        # Strict amount & currency verification (never trust mismatched webhook amounts)
        incoming_amount_paise = data.get("amount_paise")
        if incoming_amount_paise is None and data.get("amount") is not None:
            try:
                incoming_amount_paise = int(round(float(data["amount"]) * 100))
            except (TypeError, ValueError):
                incoming_amount_paise = None

        expected_payable_paise = int((order.shipping_address_snapshot or {}).get("_payable_amount_paise") or order.total_paise)
        if incoming_amount_paise is not None and int(incoming_amount_paise) not in (order.total_paise, expected_payable_paise):
            evt_record.order = order
            evt_record.processing_result = f"amount_mismatch:{incoming_amount_paise}!={order.total_paise}"
            evt_record.save(update_fields=["order", "processing_result"])
            return 400, {"detail": "Webhook amount does not match order total."}

        incoming_currency = (data.get("currency") or "").upper()
        if incoming_currency and incoming_currency != (order.currency or "INR").upper():
            evt_record.order = order
            evt_record.processing_result = f"currency_mismatch:{incoming_currency}!={order.currency}"
            evt_record.save(update_fields=["order", "processing_result"])
            return 400, {"detail": "Webhook currency does not match order currency."}

        utr = str(data.get("utr") or data.get("bank_utr") or "")
        source = str(data.get("verification_source") or event_type)

        if event_type in ("payment.approved", "payment.test_approved", "payment.cod_confirmed"):
            target_status = Order.PAY_PAID
        elif event_type == "payment.utr_submitted":
            target_status = Order.PAY_UNDER_REVIEW
        elif event_type == "checkout.expired":
            target_status = Order.PAY_EXPIRED
        elif event_type in ("payment.failed", "payment.rejected"):
            target_status = Order.PAY_FAILED
        elif event_type == "payment.refunded":
            target_status = Order.PAY_REFUNDED
        else:
            evt_record.order = order
            evt_record.processed = True
            evt_record.processing_result = f"ignored_event:{event_type}"
            evt_record.save(update_fields=["order", "processed", "processing_result"])
            return 200, {"ok": True, "ignored": True}

        _transition_payment_status(
            merchant,
            order,
            target_status,
            actor=f"sampattupay:{event_type}",
            note=f"Verified webhook {event_id}",
            utr=utr,
            verification_source=source,
            event_id=event_id,
        )
        evt_record.order = order
        evt_record.processed = True
        evt_record.processing_result = f"transitioned:{target_status}"
        evt_record.save(update_fields=["order", "processed", "processing_result"])

    return 200, {"ok": True, "order_number": order.order_number, "payment_status": order.payment_status}


def update_order_fulfilment(
    merchant: Merchant,
    order: Order,
    new_status: str,
    *,
    actor_email: str,
    tracking_number: str = "",
    tracking_carrier: str = "",
    note: str = "",
) -> Order:
    old_status = order.fulfilment_status
    order.fulfilment_status = new_status
    if tracking_number:
        order.tracking_number = tracking_number[:120]
    if tracking_carrier:
        order.tracking_carrier = tracking_carrier[:120]
    if note:
        order.merchant_notes = note
    if new_status == Order.FULFIL_CANCELLED and order.payment_status != Order.PAY_PAID:
        _restore_order_stock(order)

    order.save(
        update_fields=[
            "fulfilment_status",
            "tracking_number",
            "tracking_carrier",
            "merchant_notes",
            "updated_at",
        ]
    )
    if old_status != new_status:
        OrderStatusAudit.objects.create(
            merchant=merchant,
            order=order,
            field_changed="fulfilment_status",
            old_value=old_status,
            new_value=new_status,
            actor=actor_email,
            note=note[:240],
        )
        tracking_line = ""
        if order.tracking_number:
            tracking_line = f"\nTracking: {order.tracking_carrier or 'Courier'} — <code>{order.tracking_number}</code>"
        send_idempotent_telegram_notification(
            merchant,
            recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
            chat_id=order.customer.telegram_chat_id,
            text=(
                f"📦 <b>Order Update</b>\n"
                f"Order: <code>{order.order_number}</code>\n"
                f"Status: <b>{new_status.title()}</b>{tracking_line}"
            ),
            dedup_key=f"customer:fulfil:{order.id}:{new_status}",
            event_key=f"customer_fulfilment_{new_status}",
            order=order,
        )
    return order


AUTHORITATIVE_VERIFICATION_SOURCES = {
    "provider_verified",
    "merchant_approved",
    "sms_unique_paise_verified",
    "utr_tail_verified",
    "payer_name_verified",
    "plain_amount_direct_approved",
}


def sync_order_payment_status_detailed(merchant: Merchant, order: Order, actor_email: str) -> tuple[Order, str, dict]:
    """Rechecks a SampattuPay embed live-intent or checkout session and returns (order, err, meta)."""
    meta: dict = {
        "matched": False,
        "expired": False,
        "needs_utr_challenge": False,
        "challenge_mode": "",
        "utr_challenge_source": "",
        "remaining_seconds": None,
        "reconciliation_status": "",
        "status_changed": False,
    }
    if not order.sampattupay_session_token:
        return order, "Order does not have a SampattuPay session token.", meta
    client = SampattuPayClient(merchant)
    is_embed = (
        merchant.sampattupay_checkout_mode == Merchant.CHECKOUT_MODE_EMBED
        or order.sampattupay_session_token.startswith("li_")
    )
    try:
        if is_embed:
            res = client.check_embed_live_status(order.sampattupay_session_token)
        else:
            res = client.recheck_checkout_session(order.sampattupay_session_token)
    except SampattuPayError as exc:
        return order, str(exc), meta

    session = res.get("session") or res
    matched = bool(session.get("matched"))
    expired = bool(session.get("expired"))
    cancelled = bool(session.get("cancelled"))
    remote_status = str(session.get("status") or "").strip().lower()
    reconcil = str(session.get("reconciliation_status") or "").strip().lower()
    utr = str(session.get("utr") or session.get("reference_code") or "")
    v_src = str(session.get("verification_source") or "sampattupay_live_sync")

    meta["matched"] = matched
    meta["expired"] = expired
    meta["needs_utr_challenge"] = bool(session.get("needs_utr_challenge"))
    meta["challenge_mode"] = str(session.get("challenge_mode") or "")
    meta["utr_challenge_source"] = str(session.get("utr_challenge_source") or "")
    meta["remaining_seconds"] = session.get("remaining_seconds")
    meta["reconciliation_status"] = reconcil.upper()

    is_confirmed = (
        matched
        or reconcil in ("success", "matched", "approved")
        or remote_status in ("paid", "approved", "completed")
        or "approved" in remote_status
        or v_src in AUTHORITATIVE_VERIFICATION_SOURCES
    )

    if is_confirmed:
        meta["matched"] = True
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_PAID,
            actor=f"sync:{actor_email}",
            note="Verified via SampattuPay live status sync.",
            utr=utr,
            verification_source=v_src,
        )
    elif cancelled or remote_status == "cancelled" or reconcil == "cancelled":
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_CANCELLED,
            actor=f"sync:{actor_email}",
            note="Cancelled via SampattuPay live status sync.",
        )
    elif expired or remote_status == "expired" or reconcil == "expired":
        meta["expired"] = True
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_EXPIRED,
            actor=f"sync:{actor_email}",
            note="Expired via SampattuPay live status sync.",
        )
    elif remote_status == "failed" or reconcil == "failed":
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_FAILED,
            actor=f"sync:{actor_email}",
            note="Failed via SampattuPay live status sync.",
        )
    elif reconcil == "under_review" and order.payment_status == Order.PAY_PENDING:
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_UNDER_REVIEW,
            actor=f"sync:{actor_email}",
            note="Under review via SampattuPay live status sync.",
        )
    return order, "", meta


def sync_order_payment_status(merchant: Merchant, order: Order, actor_email: str) -> tuple[Order, str]:
    """Backward-compatible wrapper returning (order, err)."""
    order, err, _meta = sync_order_payment_status_detailed(merchant, order, actor_email)
    return order, err


def submit_order_utr_proof(merchant: Merchant, order: Order, proof: str, actor_email: str) -> tuple[Order, str, dict]:
    """Submits last-4 UTR digits or UPI sender name to SampattuPay verify-utr-tail to unlock payment."""
    meta: dict = {"matched": False, "under_review": False, "status_changed": False, "message": ""}
    if not order.sampattupay_session_token:
        return order, "Order does not have an active SampattuPay live session.", meta
    cleaned = (proof or "").strip()
    if len(cleaned) < 3:
        return order, "Please enter at least 3 characters (last 4 digits of UTR or your UPI sender name).", meta
    client = SampattuPayClient(merchant)
    try:
        res = client.verify_embed_utr_tail(order.sampattupay_session_token, cleaned)
    except SampattuPayError as exc:
        return order, str(exc), meta

    reconcil = str(res.get("reconciliation_status") or "").strip().lower()
    matched = bool(res.get("matched")) or reconcil == "success"
    utr = str(res.get("utr") or res.get("reference_code") or "")
    v_src = str(res.get("verification_source") or "utr_tail_verified")

    if matched:
        meta["matched"] = True
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_PAID,
            actor=f"utr_unlock:{actor_email}",
            note="Verified via SampattuPay UTR/Payer ownership unlock.",
            utr=utr,
            verification_source=v_src,
        )
        return order, "", meta

    if reconcil == "under_review":
        meta["under_review"] = True
        meta["message"] = str(res.get("message") or "Submitted for merchant verification.")
        meta["status_changed"] = _transition_payment_status(
            merchant,
            order,
            Order.PAY_UNDER_REVIEW,
            actor=f"utr_unlock:{actor_email}",
            note="Submitted to SampattuPay for manual verification.",
        )
        return order, "", meta

    return order, str(res.get("error") or res.get("message") or "Proof did not match an incoming payment yet."), meta


def ensure_background_payment_watcher(merchant_id, order_id) -> None:
    """Ensures a single background poller thread is watching this pending order."""
    _start_background_payment_watcher(merchant_id, order_id)


def _start_background_payment_watcher(merchant_id, order_id) -> None:
    """Polls SampattuPay live-status rapidly (2s for 2m, then 4s for 4m) and prompts UTR challenge if needed."""
    if "test" in sys.argv:
        return
    key = f"{merchant_id}:{order_id}"
    with _WATCHER_LOCK:
        if key in _ACTIVE_WATCHERS:
            return
        _ACTIVE_WATCHERS.add(key)

    def _worker():
        close_old_connections()
        try:
            for attempt in range(120):  # 60*2s (2m) + 60*4s (4m) = 6 minutes
                time.sleep(2 if attempt < 60 else 4)
                close_old_connections()
                order = Order.objects.select_related("merchant", "customer").filter(id=order_id, merchant_id=merchant_id).first()
                if not order or order.payment_status != Order.PAY_PENDING:
                    return
                order, _err, meta = sync_order_payment_status_detailed(order.merchant, order, actor_email="auto_poller")
                if order.payment_status != Order.PAY_PENDING:
                    return
                if meta.get("needs_utr_challenge"):
                    src_label = meta.get("utr_challenge_source") or "UPI / Bank"
                    mode = meta.get("challenge_mode") or "both"
                    if mode == "utr":
                        ask = "the <b>last 4 digits of your UTR</b>"
                    elif mode == "name":
                        ask = "your <b>UPI sender name</b>"
                    else:
                        ask = "the <b>last 4 digits of your UTR</b> or your <b>UPI sender name</b>"
                    payable_paise = int((order.shipping_address_snapshot or {}).get("_payable_amount_paise") or order.total_paise)
                    sent = send_idempotent_telegram_notification(
                        order.merchant,
                        recipient_type=NotificationLog.RECIPIENT_CUSTOMER,
                        chat_id=order.customer.telegram_chat_id,
                        text=(
                            f"🔔 <b>Payment Detected ({_inr(payable_paise)})</b>\n"
                            f"Order: <code>{order.order_number}</code>\n"
                            f"Source: {src_label}\n\n"
                            f"To confirm instantly, reply here with {ask}:"
                        ),
                        dedup_key=f"customer:utr_challenge:{order.id}",
                        event_key="customer_utr_challenge",
                        order=order,
                    )
                    if sent:
                        order.customer.conversation_state = TelegramCustomer.STATE_AWAITING_UTR_PROOF
                        order.customer.state_payload = {"order_id": str(order.id)}
                        order.customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        except Exception as exc:
            logger.warning("Background payment watcher error for order %s: %s", order_id, exc)
        finally:
            with _WATCHER_LOCK:
                _ACTIVE_WATCHERS.discard(key)
            close_old_connections()

    t = threading.Thread(target=_worker, daemon=True, name=f"paywatch-{order_id}")
    t.start()
