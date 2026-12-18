"""Multi-merchant conversational Telegram shopping bot engine."""

from __future__ import annotations

import base64
import logging
import secrets
import sys
import time

from django.conf import settings
from django.utils import timezone

from catalog.models import Category, Product, ProductVariant
from commerce.models import Cart, CartItem, CustomerAddress, TelegramCustomer
from commerce.pricing import (
    calculate_cart_summary,
    calculate_shipping,
    validate_and_calculate_coupon,
)
from core.validators import validate_indian_pincode, validate_phone
from orders.models import NotificationLog, Order, SupportEnquiry
from orders.services import (
    create_order_from_cart,
    ensure_background_payment_watcher,
    send_idempotent_telegram_notification,
    submit_order_utr_proof,
    sync_order_payment_status_detailed,
)
from telegram_bots.client import TelegramAPIClient, TelegramAPIError
from telegram_bots.models import TelegramBot

logger = logging.getLogger(__name__)


def _inr(paise: int) -> str:
    return f"₹{paise / 100.0:.2f}"


def _main_menu_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "🛍 Browse Shop", "callback_data": "shop:all"},
                {"text": "📂 Categories", "callback_data": "cats:list"},
            ],
            [
                {"text": "🛒 View Cart", "callback_data": "cart:view"},
                {"text": "📦 My Orders", "callback_data": "orders:list"},
            ],
            [{"text": "💬 Customer Support", "callback_data": "support:start"}],
        ]
    }


def _get_or_create_customer(merchant, tg_user: dict, chat_id: int) -> TelegramCustomer:
    tg_user_id = tg_user.get("id")
    first = (tg_user.get("first_name") or "").strip()
    last = (tg_user.get("last_name") or "").strip()
    full_name = f"{first} {last}".strip()
    username = (tg_user.get("username") or "").strip()

    customer, created = TelegramCustomer.objects.get_or_create(
        merchant=merchant,
        telegram_user_id=tg_user_id,
        defaults={
            "telegram_chat_id": chat_id,
            "username": username,
            "full_name": full_name,
            "last_interaction_at": timezone.now(),
        },
    )
    if not created:
        changed = []
        if customer.telegram_chat_id != chat_id:
            customer.telegram_chat_id = chat_id
            changed.append("telegram_chat_id")
        if username and customer.username != username:
            customer.username = username
            changed.append("username")
        if full_name and not customer.full_name:
            customer.full_name = full_name
            changed.append("full_name")
        customer.last_interaction_at = timezone.now()
        changed.append("last_interaction_at")
        customer.save(update_fields=changed)
    return customer


def _get_or_create_cart(merchant, customer: TelegramCustomer) -> Cart:
    cart, _ = Cart.objects.get_or_create(merchant=merchant, customer=customer)
    return cart


def _send_welcome(client: TelegramAPIClient, merchant, chat_id: int) -> None:
    cfg = merchant.bot_config or {}
    welcome = cfg.get("welcome_message") or "Welcome to our store!"
    desc = f"\n\n{merchant.description}" if merchant.description else ""
    text = f"<b>🏪 {merchant.store_name}</b>{desc}\n\n{welcome}"
    client.send_message(chat_id, text, reply_markup=_main_menu_keyboard())


def _send_categories(client: TelegramAPIClient, merchant, chat_id: int) -> None:
    cats = list(Category.objects.filter(merchant=merchant, is_active=True).order_by("sort_order", "name")[:20])
    if not cats:
        _send_products_list(client, merchant, chat_id, category=None)
        return
    rows = [[{"text": f"📂 {c.name}", "callback_data": f"cat:{c.id}"}] for c in cats]
    rows.append([{"text": "🛍 All Products", "callback_data": "shop:all"}])
    rows.append([{"text": "🏠 Main Menu", "callback_data": "menu:home"}])
    client.send_message(
        chat_id,
        f"<b>📂 {merchant.store_name} — Categories</b>\nChoose a category to browse:",
        reply_markup={"inline_keyboard": rows},
    )


def _send_products_list(client: TelegramAPIClient, merchant, chat_id: int, category: Category | None = None) -> None:
    qs = Product.objects.filter(
        merchant=merchant, status=Product.STATUS_ACTIVE, is_available=True
    ).prefetch_related("variants")
    if category:
        qs = qs.filter(category=category)
    products = [p for p in qs.order_by("-created_at")[:25] if p.is_purchasable]

    title = f"📂 {category.name}" if category else "🛍 Available Products"
    if not products:
        client.send_message(
            chat_id,
            f"<b>{title}</b>\n\nNo products are currently in stock here.",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "📂 Categories", "callback_data": "cats:list"}],
                    [{"text": "🏠 Main Menu", "callback_data": "menu:home"}],
                ]
            },
        )
        return

    rows = [
        [{"text": f"{p.name} — {_inr(p.price_paise)}", "callback_data": f"prod:{p.id}"}]
        for p in products
    ]
    rows.append(
        [
            {"text": "📂 Categories", "callback_data": "cats:list"},
            {"text": "🛒 View Cart", "callback_data": "cart:view"},
        ]
    )
    rows.append([{"text": "🏠 Main Menu", "callback_data": "menu:home"}])
    client.send_message(
        chat_id,
        f"<b>{title}</b>\nSelect a product to view details:",
        reply_markup={"inline_keyboard": rows},
    )


def _send_product_detail(client: TelegramAPIClient, merchant, chat_id: int, product_id: str) -> None:
    product = (
        Product.objects.filter(merchant=merchant, id=product_id, status=Product.STATUS_ACTIVE, is_available=True)
        .prefetch_related("images", "variants")
        .first()
    )
    if not product or not product.is_purchasable:
        client.send_message(chat_id, "This product is currently unavailable.", reply_markup=_main_menu_keyboard())
        return

    variants = list(product.variants.filter(is_active=True, stock_quantity__gt=0))
    stock_line = (
        f"In Stock ({sum(v.stock_quantity for v in variants)} across variants)"
        if variants
        else f"In Stock ({product.stock_quantity} available)"
    )
    caption = (
        f"<b>{product.name}</b>\n"
        f"Price: <b>{_inr(product.price_paise)}</b>\n"
        f"Status: {stock_line}\n\n"
        f"{product.description or 'No description provided.'}"
    )

    rows = []
    if variants:
        for v in variants[:10]:
            rows.append(
                [
                    {
                        "text": f"➕ Add {v.name} ({_inr(v.effective_price_paise)})",
                        "callback_data": f"add:{product.id}:{v.id}",
                    }
                ]
            )
    else:
        rows.append([{"text": "➕ Add to Cart (Qty 1)", "callback_data": f"add:{product.id}:none"}])

    rows.append(
        [
            {"text": "🛒 View Cart", "callback_data": "cart:view"},
            {"text": "⬅️ Back to Shop", "callback_data": "shop:all"},
        ]
    )
    markup = {"inline_keyboard": rows}

    # Send primary image if public URL is configured
    primary_img = product.images.filter(is_primary=True).first() or product.images.first()
    public_base = getattr(settings, "PUBLIC_BASE_URL", "")
    if primary_img and primary_img.image and public_base:
        try:
            photo_url = f"{public_base.rstrip('/')}{primary_img.image.url}"
            client.send_photo(chat_id, photo_url, caption=caption[:1000], reply_markup=markup)
            return
        except TelegramAPIError:
            pass

    client.send_message(chat_id, caption, reply_markup=markup)


def _send_cart(client: TelegramAPIClient, merchant, customer: TelegramCustomer, chat_id: int) -> None:
    cart = _get_or_create_cart(merchant, customer)
    default_addr = customer.addresses.filter(is_default=True).first() or customer.addresses.first()
    summary = calculate_cart_summary(cart, pincode=default_addr.pincode if default_addr else None)

    if not summary["items"]:
        client.send_message(
            chat_id,
            "🛒 <b>Your cart is empty.</b>\nTap Browse Shop to add products.",
            reply_markup=_main_menu_keyboard(),
        )
        return

    lines = ["🛒 <b>Your Shopping Cart</b>\n"]
    rows = []
    for item in summary["items"]:
        v_str = f" ({item['variant_name']})" if item["variant_name"] else ""
        lines.append(
            f"• <b>{item['product_name']}{v_str}</b>\n"
            f"  {item['quantity']} × {_inr(item['unit_price_paise'])} = {_inr(item['line_total_paise'])}"
        )
        rows.append(
            [
                {"text": f"➖ {item['product_name'][:14]}", "callback_data": f"cdec:{item['id']}"},
                {"text": f"➕ {item['product_name'][:14]}", "callback_data": f"cinc:{item['id']}"},
                {"text": "🗑", "callback_data": f"cdel:{item['id']}"},
            ]
        )

    lines.append(f"\nSubtotal: {_inr(summary['subtotal_paise'])}")
    if summary["discount_paise"]:
        lines.append(f"Discount ({summary['coupon_code']}): -{_inr(summary['discount_paise'])}")
    if summary["coupon_error"]:
        lines.append(f"⚠️ Coupon: {summary['coupon_error']}")
    if default_addr:
        if summary["serviceable"]:
            lines.append(f"Shipping ({default_addr.pincode}): {_inr(summary['shipping_paise'])}")
        else:
            lines.append(f"⚠️ {summary['shipping_message']}")
    lines.append(f"<b>Estimated Total: {_inr(summary['total_paise'])}</b>")

    if summary["issues"]:
        lines.append("\n⚠️ <b>Issues:</b>\n" + "\n".join(f"• {i}" for i in summary["issues"]))

    rows.append(
        [
            {"text": "🎟 Apply Coupon", "callback_data": "cart:coupon"},
            {"text": "🧹 Clear Cart", "callback_data": "cart:clear"},
        ]
    )
    rows.append([{"text": "✅ Proceed to Checkout", "callback_data": "checkout:start"}])
    rows.append([{"text": "🛍 Continue Shopping", "callback_data": "shop:all"}])

    client.send_message(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": rows})


def _send_orders(client: TelegramAPIClient, merchant, customer: TelegramCustomer, chat_id: int) -> None:
    """Strictly ownership-verified: auto-syncs recent pending orders and returns only this customer's orders."""
    orders = list(
        Order.objects.filter(merchant=merchant, customer=customer)
        .prefetch_related("items")
        .order_by("-created_at")[:10]
    )
    if not orders:
        client.send_message(
            chat_id,
            "📦 <b>Your Orders</b>\n\nYou haven't placed any orders yet.",
            reply_markup=_main_menu_keyboard(),
        )
        return

    # Auto-recheck up to 3 most recent pending orders so /orders always reflects live SampattuPay status
    synced_pending = 0
    for o in orders:
        if o.payment_status == Order.PAY_PENDING and o.sampattupay_session_token and synced_pending < 3:
            synced_pending += 1
            sync_order_payment_status_detailed(merchant, o, actor_email=f"tg_orders:{customer.telegram_user_id}")
            o.refresh_from_db()

    lines = ["📦 <b>Your Recent Orders</b>\n"]
    rows = []
    for o in orders:
        lines.append(
            f"• <code>{o.order_number}</code> — <b>{_inr(o.total_paise)}</b>\n"
            f"  Payment: <b>{o.payment_status.upper()}</b> | Fulfilment: <b>{o.fulfilment_status.title()}</b>"
        )
        if o.payment_status == Order.PAY_PENDING:
            btn_row = []
            if (o.sampattupay_checkout_url or "").startswith(("http://", "https://")):
                btn_row.append({"text": f"💳 Pay {o.order_number}", "url": o.sampattupay_checkout_url})
            btn_row.append({"text": "✅ Verify", "callback_data": f"paycheck:{o.id}"})
            rows.append(btn_row)

    rows.append([{"text": "🏠 Main Menu", "callback_data": "menu:home"}])
    client.send_message(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": rows})


def _start_checkout(client: TelegramAPIClient, merchant, customer: TelegramCustomer, chat_id: int) -> None:
    cart = _get_or_create_cart(merchant, customer)
    summary = calculate_cart_summary(cart)
    if not summary["items"]:
        client.send_message(chat_id, "Your cart is empty.", reply_markup=_main_menu_keyboard())
        return
    if summary["issues"]:
        client.send_message(
            chat_id,
            "⚠️ Please resolve these cart issues first:\n" + "\n".join(f"• {i}" for i in summary["issues"]),
        )
        return

    saved_addr = customer.addresses.filter(is_default=True).first() or customer.addresses.first()
    if saved_addr:
        shipping = calculate_shipping(merchant, max(0, summary["subtotal_paise"] - summary["discount_paise"]), saved_addr.pincode)
        ship_line = (
            f"Shipping: {_inr(shipping['shipping_paise'])} ({shipping['estimated_days']})"
            if shipping["serviceable"]
            else f"⚠️ {shipping['message']}"
        )
        client.send_message(
            chat_id,
            (
                f"📍 <b>Confirm Delivery Address</b>\n\n"
                f"<b>{saved_addr.full_name}</b> ({saved_addr.phone})\n"
                f"{saved_addr.format_short()}\n\n{ship_line}"
            ),
            reply_markup={
                "inline_keyboard": [
                    [{"text": "✅ Use This Address & Pay", "callback_data": f"checkout:confirm:{saved_addr.id}"}],
                    [{"text": "✏️ Enter New Address", "callback_data": "checkout:new_address"}],
                    [{"text": "🛒 Back to Cart", "callback_data": "cart:view"}],
                ]
            },
        )
        return

    customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_NAME
    customer.state_payload = {}
    customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
    client.send_message(chat_id, "📝 <b>Checkout (Step 1/5)</b>\nPlease enter your <b>Full Name</b>:")


def _finalize_checkout_with_address(
    client: TelegramAPIClient, merchant, customer: TelegramCustomer, address: CustomerAddress, chat_id: int
) -> None:
    order, err = create_order_from_cart(
        merchant,
        customer,
        address,
        idempotency_key=f"tg-{customer.id}-{secrets.token_hex(6)}",
    )
    if not order:
        client.send_message(chat_id, f"⚠️ Could not place order: {err}", reply_markup=_main_menu_keyboard())
        return

    if err and not order.sampattupay_checkout_url:
        client.send_message(
            chat_id,
            (
                f"Order <code>{order.order_number}</code> was created, but payment link generation failed:\n"
                f"<i>{err}</i>\nPlease contact store support."
            ),
            reply_markup=_main_menu_keyboard(),
        )
        return

    payable_paise = int(
        getattr(order, "_payable_amount_paise", 0)
        or (order.shipping_address_snapshot or {}).get("_payable_amount_paise")
        or order.total_paise
    )
    unique_paise_note = (
        f"\n<i>Exact UPI QR Amount: <b>{_inr(payable_paise)}</b> (pay exact paise for instant AutoSync!)</i>"
        if payable_paise != order.total_paise
        else ""
    )

    rows = []
    checkout_url = order.sampattupay_checkout_url or ""
    status_url = order.sampattupay_status_url or ""
    if checkout_url.startswith(("http://", "https://")):
        rows.append([{"text": f"💳 Pay {_inr(payable_paise)} via SampattuPay", "url": checkout_url}])
    if status_url.startswith(("http://", "https://")):
        rows.append([{"text": "🔎 Live Payment Status", "url": status_url}])
    rows.append([{"text": "✅ I've Paid — Verify Now", "callback_data": f"paycheck:{order.id}"}])
    rows.append([{"text": "📦 My Orders", "callback_data": "orders:list"}])
    markup = {"inline_keyboard": rows}

    ref_line = f"Ref: <code>{order.sampattupay_transaction_ref}</code>\n" if order.sampattupay_transaction_ref else ""
    caption = (
        f"🧾 <b>Order Created — Payment Pending</b>\n\n"
        f"Order: <code>{order.order_number}</code>\n"
        f"{ref_line}"
        f"Subtotal: {_inr(order.subtotal_paise)}\n"
        f"Discount: -{_inr(order.discount_paise)}\n"
        f"Shipping: {_inr(order.shipping_paise)}\n"
        f"<b>Total Payable: {_inr(payable_paise)}</b>{unique_paise_note}\n\n"
        f"Scan this QR with any UPI app (GPay, PhonePe, Paytm, BHIM, FamApp) or tap below to pay via <b>SampattuPay</b>."
    )

    qr_data_url = getattr(order, "_upi_qr_data_url", "") or ""
    if qr_data_url.startswith("data:image") and "," in qr_data_url:
        try:
            b64_part = qr_data_url.split(",", 1)[1]
            qr_bytes = base64.b64decode(b64_part)
            client.send_photo_bytes(
                chat_id,
                qr_bytes,
                filename=f"{order.order_number}_upi_qr.png",
                caption=caption,
                reply_markup=markup,
            )
            return
        except Exception as exc:
            logger.warning("Failed to send UPI QR photo for order %s: %s", order.order_number, exc)

    client.send_message(chat_id, caption, reply_markup=markup)


def _handle_stateful_text(
    client: TelegramAPIClient, merchant, customer: TelegramCustomer, chat_id: int, text: str
) -> None:
    state = customer.conversation_state
    payload = dict(customer.state_payload or {})

    if state == TelegramCustomer.STATE_AWAITING_UTR_PROOF:
        oid = payload.get("order_id")
        order = Order.objects.filter(id=oid, merchant=merchant, customer=customer).first() if oid else None
        if not order:
            customer.conversation_state = TelegramCustomer.STATE_IDLE
            customer.state_payload = {}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            client.send_message(chat_id, "Order not found. Use /orders to view your orders.", reply_markup=_main_menu_keyboard())
            return
        if order.payment_status == Order.PAY_PAID:
            customer.conversation_state = TelegramCustomer.STATE_IDLE
            customer.state_payload = {}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            client.send_message(chat_id, f"✅ Order <code>{order.order_number}</code> is already <b>PAID</b>!")
            return
        order, err, meta = submit_order_utr_proof(merchant, order, text, actor_email=f"tg:{customer.telegram_user_id}")
        order.refresh_from_db()
        if order.payment_status == Order.PAY_PAID:
            customer.conversation_state = TelegramCustomer.STATE_IDLE
            customer.state_payload = {}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            if not meta.get("status_changed"):
                client.send_message(chat_id, f"✅ Payment confirmed for <code>{order.order_number}</code>!")
            return
        if meta.get("under_review"):
            customer.conversation_state = TelegramCustomer.STATE_IDLE
            customer.state_payload = {}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            if not meta.get("status_changed"):
                client.send_message(chat_id, f"⏳ {meta.get('message') or 'Submitted for merchant verification.'}")
            return
        client.send_message(
            chat_id,
            (
                f"⚠️ <b>Could not match yet:</b> {err}\n"
                f"Please double-check and reply with the <b>last 4 digits of your UTR</b> or your <b>UPI sender name</b>, "
                f"or tap below to recheck."
            ),
            reply_markup={
                "inline_keyboard": [
                    [{"text": "🔄 Recheck Payment", "callback_data": f"paycheck:{order.id}"}],
                    [{"text": "📦 My Orders", "callback_data": "orders:list"}],
                ]
            },
        )
        return

    if state == TelegramCustomer.STATE_AWAITING_COUPON:
        cart = _get_or_create_cart(merchant, customer)
        summary = calculate_cart_summary(cart)
        coupon, disc, err = validate_and_calculate_coupon(merchant, text, summary["subtotal_paise"])
        customer.conversation_state = TelegramCustomer.STATE_IDLE
        customer.state_payload = {}
        customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        if err or not coupon:
            client.send_message(chat_id, f"❌ {err or 'Invalid coupon.'}")
        else:
            cart.coupon = coupon
            cart.save(update_fields=["coupon", "updated_at"])
            client.send_message(chat_id, f"🎉 Coupon <b>{coupon.code}</b> applied! Discount: {_inr(disc)}")
        _send_cart(client, merchant, customer, chat_id)
        return

    if state == TelegramCustomer.STATE_SUPPORT_MESSAGE:
        customer.conversation_state = TelegramCustomer.STATE_IDLE
        customer.state_payload = {}
        customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        enquiry = SupportEnquiry.objects.create(merchant=merchant, customer=customer, message=text[:1500])
        client.send_message(
            chat_id,
            "✅ Your message has been sent to the store owner. We will reply here shortly!",
            reply_markup=_main_menu_keyboard(),
        )
        prefs = merchant.notification_prefs or {}
        m_chat = (prefs.get("merchant_telegram_chat_id") or "").strip()
        if m_chat and prefs.get("notify_customer_enquiry", True):
            send_idempotent_telegram_notification(
                merchant,
                recipient_type=NotificationLog.RECIPIENT_MERCHANT,
                chat_id=m_chat,
                text=f"💬 <b>Customer Enquiry</b>\nFrom: {customer.full_name} (@{customer.username or customer.telegram_user_id})\n\n{text[:500]}",
                dedup_key=f"merchant:enquiry:{enquiry.id}",
                event_key="merchant_customer_enquiry",
            )
        return

    if state == TelegramCustomer.STATE_CHECKOUT_NAME:
        if len(text) < 2:
            client.send_message(chat_id, "Please enter a valid full name:")
            return
        payload["full_name"] = text[:160]
        customer.full_name = text[:160]
        customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_PHONE
        customer.state_payload = payload
        customer.save(update_fields=["full_name", "conversation_state", "state_payload", "updated_at"])
        client.send_message(chat_id, "📱 <b>Checkout (Step 2/5)</b>\nEnter your <b>Phone Number</b> (10 digits):")
        return

    if state == TelegramCustomer.STATE_CHECKOUT_PHONE:
        if not validate_phone(text):
            client.send_message(chat_id, "⚠️ Please enter a valid 10-15 digit phone number:")
            return
        payload["phone"] = text[:32]
        customer.phone = text[:32]
        customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_ADDRESS1
        customer.state_payload = payload
        customer.save(update_fields=["phone", "conversation_state", "state_payload", "updated_at"])
        client.send_message(chat_id, "🏠 <b>Checkout (Step 3/5)</b>\nEnter your <b>Street Address / House / Flat No.</b>:")
        return

    if state == TelegramCustomer.STATE_CHECKOUT_ADDRESS1:
        payload["address_line1"] = text[:240]
        customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_CITY_STATE
        customer.state_payload = payload
        customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        client.send_message(chat_id, "🏙 <b>Checkout (Step 4/5)</b>\nEnter <b>City, State</b> (e.g., Bengaluru, Karnataka):")
        return

    if state == TelegramCustomer.STATE_CHECKOUT_CITY_STATE:
        parts = [p.strip() for p in text.split(",")]
        payload["city"] = parts[0][:100]
        payload["state"] = parts[1][:100] if len(parts) > 1 else parts[0][:100]
        customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_PINCODE
        customer.state_payload = payload
        customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        client.send_message(chat_id, "📮 <b>Checkout (Step 5/5)</b>\nEnter your <b>6-digit Pincode</b>:")
        return

    if state == TelegramCustomer.STATE_CHECKOUT_PINCODE:
        if not validate_indian_pincode(text):
            client.send_message(chat_id, "⚠️ Please enter a valid 6-digit Indian pincode:")
            return
        pin = text.strip()
        cart = _get_or_create_cart(merchant, customer)
        summary = calculate_cart_summary(cart, pincode=pin)
        if not summary["serviceable"]:
            client.send_message(
                chat_id,
                f"❌ {summary['shipping_message']}\nPlease enter a different serviceable pincode or send /cart:",
            )
            return

        CustomerAddress.objects.filter(merchant=merchant, customer=customer, is_default=True).update(is_default=False)
        addr = CustomerAddress.objects.create(
            merchant=merchant,
            customer=customer,
            full_name=payload.get("full_name", customer.full_name or "Customer"),
            phone=payload.get("phone", customer.phone or ""),
            address_line1=payload.get("address_line1", ""),
            city=payload.get("city", ""),
            state=payload.get("state", ""),
            pincode=pin,
            is_default=True,
        )
        customer.conversation_state = TelegramCustomer.STATE_IDLE
        customer.state_payload = {}
        customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
        _finalize_checkout_with_address(client, merchant, customer, addr, chat_id)
        return


def handle_telegram_update(bot: TelegramBot, update: dict) -> None:
    """Entry point called by the verified Telegram webhook view."""
    merchant = bot.merchant
    client = TelegramAPIClient(bot.get_token())

    if "callback_query" in update:
        cb = update["callback_query"]
        cb_id = cb.get("id", "")
        data = (cb.get("data") or "").strip()
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        tg_user = cb.get("from") or {}
        if not chat_id or not tg_user.get("id"):
            return

        customer = _get_or_create_customer(merchant, tg_user, chat_id)
        try:
            if cb_id:
                client.answer_callback_query(cb_id)
        except TelegramAPIError:
            pass

        if data == "menu:home":
            _send_welcome(client, merchant, chat_id)
        elif data == "shop:all":
            _send_products_list(client, merchant, chat_id, category=None)
        elif data == "cats:list":
            _send_categories(client, merchant, chat_id)
        elif data.startswith("cat:"):
            cat_id = data.split(":", 1)[1]
            cat = Category.objects.filter(merchant=merchant, id=cat_id, is_active=True).first()
            _send_products_list(client, merchant, chat_id, category=cat)
        elif data.startswith("prod:"):
            _send_product_detail(client, merchant, chat_id, data.split(":", 1)[1])
        elif data.startswith("add:"):
            parts = data.split(":")
            if len(parts) >= 3:
                prod_id, var_id = parts[1], parts[2]
                product = Product.objects.filter(
                    merchant=merchant, id=prod_id, status=Product.STATUS_ACTIVE, is_available=True
                ).first()
                variant = (
                    ProductVariant.objects.filter(product=product, id=var_id, is_active=True).first()
                    if product and var_id != "none"
                    else None
                )
                if not product or not product.is_purchasable:
                    client.send_message(chat_id, "⚠️ Product is out of stock or unavailable.")
                    return
                cart = _get_or_create_cart(merchant, customer)
                item, created = CartItem.objects.get_or_create(
                    cart=cart, product=product, variant=variant, defaults={"quantity": 1}
                )
                if not created:
                    if item.quantity + 1 > item.available_stock:
                        client.send_message(chat_id, f"⚠️ Only {item.available_stock} unit(s) available in stock.")
                        return
                    item.quantity += 1
                    item.save(update_fields=["quantity", "updated_at"])
                client.send_message(chat_id, f"✅ Added <b>{product.name}</b> to your cart!")
                _send_cart(client, merchant, customer, chat_id)
        elif data == "cart:view":
            _send_cart(client, merchant, customer, chat_id)
        elif data.startswith("cinc:"):
            item = CartItem.objects.filter(id=data.split(":", 1)[1], cart__merchant=merchant, cart__customer=customer).first()
            if item and item.quantity + 1 <= item.available_stock:
                item.quantity += 1
                item.save(update_fields=["quantity", "updated_at"])
            _send_cart(client, merchant, customer, chat_id)
        elif data.startswith("cdec:"):
            item = CartItem.objects.filter(id=data.split(":", 1)[1], cart__merchant=merchant, cart__customer=customer).first()
            if item:
                if item.quantity <= 1:
                    item.delete()
                else:
                    item.quantity -= 1
                    item.save(update_fields=["quantity", "updated_at"])
            _send_cart(client, merchant, customer, chat_id)
        elif data.startswith("cdel:"):
            CartItem.objects.filter(id=data.split(":", 1)[1], cart__merchant=merchant, cart__customer=customer).delete()
            _send_cart(client, merchant, customer, chat_id)
        elif data == "cart:clear":
            cart = _get_or_create_cart(merchant, customer)
            cart.items.all().delete()
            cart.coupon = None
            cart.save(update_fields=["coupon", "updated_at"])
            client.send_message(chat_id, "🧹 Cart cleared.", reply_markup=_main_menu_keyboard())
        elif data == "cart:coupon":
            customer.conversation_state = TelegramCustomer.STATE_AWAITING_COUPON
            customer.save(update_fields=["conversation_state", "updated_at"])
            client.send_message(chat_id, "🎟 Please type your coupon code:")
        elif data == "checkout:start":
            _start_checkout(client, merchant, customer, chat_id)
        elif data == "checkout:new_address":
            customer.conversation_state = TelegramCustomer.STATE_CHECKOUT_NAME
            customer.state_payload = {}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            client.send_message(chat_id, "📝 <b>Checkout (Step 1/5)</b>\nPlease enter your <b>Full Name</b>:")
        elif data.startswith("checkout:confirm:"):
            addr_id = data.split(":", 2)[2]
            addr = CustomerAddress.objects.filter(id=addr_id, merchant=merchant, customer=customer).first()
            if not addr:
                client.send_message(chat_id, "Address not found. Please enter a new address.")
                return
            _finalize_checkout_with_address(client, merchant, customer, addr, chat_id)
        elif data == "orders:list":
            _send_orders(client, merchant, customer, chat_id)
        elif data.startswith("utrprompt:"):
            oid = data.split(":", 1)[1]
            order = Order.objects.filter(id=oid, merchant=merchant, customer=customer).first()
            if not order:
                client.send_message(chat_id, "Order not found.")
                return
            if order.payment_status == Order.PAY_PAID:
                client.send_message(chat_id, f"✅ Order <code>{order.order_number}</code> is already <b>PAID</b>!")
                return
            customer.conversation_state = TelegramCustomer.STATE_AWAITING_UTR_PROOF
            customer.state_payload = {"order_id": str(order.id)}
            customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
            client.send_message(
                chat_id,
                (
                    f"🔑 <b>Verify Payment for {order.order_number}</b>\n\n"
                    f"Reply here with the <b>last 4 digits of your UPI UTR / Reference No.</b> "
                    f"or your <b>UPI sender name</b>:"
                ),
            )
        elif data.startswith("paycheck:"):
            oid = data.split(":", 1)[1]
            order = Order.objects.filter(id=oid, merchant=merchant, customer=customer).first()
            if not order:
                client.send_message(chat_id, "Order not found.")
                return
            if order.payment_status == Order.PAY_PAID:
                client.send_message(chat_id, f"✅ Order <code>{order.order_number}</code> is already <b>PAID</b>!")
                return
            # Retry up to 3 times across typical 2-4s Android AutoSync latency so 1 tap catches freshly-paid UPI transfers
            max_attempts = 1 if "test" in sys.argv else 3
            err = ""
            meta: dict = {}
            for attempt in range(max_attempts):
                order, err, meta = sync_order_payment_status_detailed(
                    merchant, order, actor_email=f"tg:{customer.telegram_user_id}"
                )
                order.refresh_from_db()
                if order.payment_status != Order.PAY_PENDING or err or meta.get("needs_utr_challenge"):
                    break
                if attempt < max_attempts - 1:
                    time.sleep(2)

            if order.payment_status == Order.PAY_PAID:
                if customer.conversation_state == TelegramCustomer.STATE_AWAITING_UTR_PROOF:
                    customer.conversation_state = TelegramCustomer.STATE_IDLE
                    customer.state_payload = {}
                    customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
                # _transition_payment_status already sends the idempotent 'Payment Confirmed!' message when status changes
                if not meta.get("status_changed"):
                    client.send_message(chat_id, f"✅ Payment verified for <code>{order.order_number}</code>! Thank you for shopping with {merchant.store_name}.")
            elif meta.get("needs_utr_challenge"):
                src_label = meta.get("utr_challenge_source") or "UPI / Bank"
                mode = meta.get("challenge_mode") or "both"
                ask = (
                    "the <b>last 4 digits of your UTR</b>"
                    if mode == "utr"
                    else "your <b>UPI sender name</b>"
                    if mode == "name"
                    else "the <b>last 4 digits of your UTR</b> or your <b>UPI sender name</b>"
                )
                customer.conversation_state = TelegramCustomer.STATE_AWAITING_UTR_PROOF
                customer.state_payload = {"order_id": str(order.id)}
                customer.save(update_fields=["conversation_state", "state_payload", "updated_at"])
                client.send_message(
                    chat_id,
                    (
                        f"🔔 <b>Payment Detected via {src_label}!</b>\n"
                        f"Order: <code>{order.order_number}</code>\n\n"
                        f"To confirm ownership instantly, reply here with {ask}:"
                    ),
                )
            elif order.payment_status in (Order.PAY_EXPIRED, Order.PAY_FAILED, Order.PAY_CANCELLED):
                if not meta.get("status_changed"):
                    client.send_message(
                        chat_id,
                        f"❌ Order <code>{order.order_number}</code> is <b>{order.payment_status.upper()}</b>. Use /shop to place a new order.",
                    )
            elif err:
                client.send_message(chat_id, f"⚠️ Could not check payment status right now: {err}")
            else:
                ensure_background_payment_watcher(merchant.id, order.id)
                rem = meta.get("remaining_seconds")
                rem_line = f"\nSession time left: ~{int(rem)}s" if isinstance(rem, (int, float)) and rem > 0 else ""
                client.send_message(
                    chat_id,
                    (
                        f"⏳ Payment for <code>{order.order_number}</code> is still <b>{order.payment_status.upper()}</b>.{rem_line}\n"
                        f"If you just paid, wait 2–3 seconds for AutoSync or tap below to enter your UTR / sender name."
                    ),
                    reply_markup={
                        "inline_keyboard": [
                            [{"text": "🔄 Check Again", "callback_data": f"paycheck:{order.id}"}],
                            [{"text": "🔑 Enter UTR / Sender Name", "callback_data": f"utrprompt:{order.id}"}],
                        ]
                    },
                )
        elif data == "support:start":
            customer.conversation_state = TelegramCustomer.STATE_SUPPORT_MESSAGE
            customer.save(update_fields=["conversation_state", "updated_at"])
            support_msg = (merchant.bot_config or {}).get(
                "support_message", "Send your question here and our team will reply."
            )
            handle = f"\nDirect Telegram: @{merchant.support_telegram_handle.lstrip('@')}" if merchant.support_telegram_handle else ""
            client.send_message(chat_id, f"💬 <b>Customer Support</b>\n\n{support_msg}{handle}")
        return

    if "message" in update:
        msg = update["message"]
        chat_id = (msg.get("chat") or {}).get("id")
        tg_user = msg.get("from") or {}
        text = (msg.get("text") or "").strip()
        if not chat_id or not tg_user.get("id") or not text:
            return

        customer = _get_or_create_customer(merchant, tg_user, chat_id)
        cmd = text.split()[0].lower().split("@")[0]

        if cmd == "/start":
            customer.conversation_state = TelegramCustomer.STATE_IDLE
            customer.save(update_fields=["conversation_state", "updated_at"])
            _send_welcome(client, merchant, chat_id)
        elif cmd == "/shop":
            _send_products_list(client, merchant, chat_id)
        elif cmd == "/categories":
            _send_categories(client, merchant, chat_id)
        elif cmd == "/cart":
            _send_cart(client, merchant, customer, chat_id)
        elif cmd == "/orders":
            _send_orders(client, merchant, customer, chat_id)
        elif cmd == "/help":
            client.send_message(
                chat_id,
                (
                    f"<b>ℹ️ {merchant.store_name} — Commands</b>\n\n"
                    "/start — Store home\n"
                    "/shop — Browse all products\n"
                    "/categories — Browse by category\n"
                    "/cart — View shopping cart\n"
                    "/orders — View your order history\n"
                    "/help — Show this help message"
                ),
                reply_markup=_main_menu_keyboard(),
            )
        elif customer.conversation_state != TelegramCustomer.STATE_IDLE:
            _handle_stateful_text(client, merchant, customer, chat_id, text)
        else:
            _send_welcome(client, merchant, chat_id)
