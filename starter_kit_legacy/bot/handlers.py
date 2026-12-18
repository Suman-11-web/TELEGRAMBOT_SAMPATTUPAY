"""Interactive Telegram Bot handlers, background live-status poller, and automatic fulfillment."""

from __future__ import annotations

import html
import logging
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from typing import Any

from bot.catalog import CATALOG, PROMO_RULES, calculate_price, format_inr, get_product
from bot.config import Settings
from bot.sampattupay_client import SampattuPayClient
from bot.storage import OrderRecord, OrderStore
from bot.telegram_api import TelegramBotAPI

logger = logging.getLogger(__name__)


class TelegramBotController:
    def __init__(
        self,
        settings: Settings,
        store: OrderStore,
        gateway: SampattuPayClient,
        telegram: TelegramBotAPI,
    ) -> None:
        self.settings = settings
        self.store = store
        self.gateway = gateway
        self.telegram = telegram
        self._stop_event = threading.Event()
        self._active_pollers: set[str] = set()
        self._poller_lock = threading.Lock()

    def stop(self) -> None:
        self._stop_event.set()

    # ------------------------------------------------------------------
    # Update dispatcher
    # ------------------------------------------------------------------
    def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            self._handle_callback(update["callback_query"])
        elif "message" in update:
            self._handle_message(update["message"])

    def _handle_message(self, message: dict[str, Any]) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return
        text = str(message.get("text") or "").strip()
        user = message.get("from") or {}
        username = str(user.get("username") or "")
        first_name = str(user.get("first_name") or "Friend")

        if not text:
            return

        lower = text.lower()
        if lower.startswith("/start"):
            self._send_welcome(chat_id, first_name)
        elif lower.startswith("/shop") or lower.startswith("/store"):
            self._send_catalog(chat_id)
        elif lower.startswith("/orders"):
            self._send_orders(chat_id)
        elif lower.startswith("/promo"):
            parts = text.split(maxsplit=1)
            code = parts[1].strip().upper() if len(parts) > 1 else ""
            self._handle_promo_command(chat_id, code)
        elif lower.startswith("/test1"):
            self._start_checkout(chat_id, username, first_name, "live-upi-test-pass")
        elif lower.startswith("/help"):
            self._send_help(chat_id)
        else:
            self.telegram.send_message(
                chat_id,
                "Use /shop to browse products, /orders to view your orders, or /help for commands.",
                reply_markup=self._main_menu_keyboard(),
            )

    def _handle_callback(self, callback: dict[str, Any]) -> None:
        cb_id = str(callback.get("id") or "")
        data = str(callback.get("data") or "")
        msg = callback.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        user = callback.get("from") or {}
        username = str(user.get("username") or "")
        first_name = str(user.get("first_name") or "Customer")

        if chat_id is None:
            return

        if data == "menu:shop":
            self.telegram.answer_callback_query(cb_id)
            self._send_catalog(chat_id)
        elif data == "menu:orders":
            self.telegram.answer_callback_query(cb_id)
            self._send_orders(chat_id)
        elif data == "menu:promos":
            self.telegram.answer_callback_query(cb_id)
            self._send_promos(chat_id)
        elif data == "menu:help":
            self.telegram.answer_callback_query(cb_id)
            self._send_help(chat_id)
        elif data.startswith("buy:"):
            slug = data.split(":", 1)[1]
            self.telegram.answer_callback_query(cb_id, "Creating SampattuPay UPI checkout...")
            self._start_checkout(chat_id, username, first_name, slug)
        elif data.startswith("check:"):
            order_id = data.split(":", 1)[1]
            self.telegram.answer_callback_query(cb_id, "Checking live payment status...")
            self._check_order_status(chat_id, order_id)
        elif data.startswith("sim:"):
            order_id = data.split(":", 1)[1]
            if not self.settings.is_test_or_sandbox:
                self.telegram.answer_callback_query(cb_id, "Simulation is disabled in live mode.")
                return
            self.telegram.answer_callback_query(cb_id, "Simulating confirmed payment...")
            sim_utr = f"TESTUTR{uuid.uuid4().hex[:8].upper()}"
            self.fulfill_paid_order(order_id=order_id, utr=sim_utr, reference_code=f"PLM-TG-{order_id[-6:]}")
        else:
            self.telegram.answer_callback_query(cb_id)

    # ------------------------------------------------------------------
    # Screens & commands
    # ------------------------------------------------------------------
    def _main_menu_keyboard(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "🛍 Browse Store", "callback_data": "menu:shop"},
                    {"text": "⚡ ₹1 Live UPI Test", "callback_data": "buy:live-upi-test-pass"},
                ],
                [
                    {"text": "📦 My Orders", "callback_data": "menu:orders"},
                    {"text": "🎟 Promo Codes", "callback_data": "menu:promos"},
                ],
                [{"text": "❓ Help & Webhook Info", "callback_data": "menu:help"}],
            ]
        }

    def _send_welcome(self, chat_id: int, first_name: str) -> None:
        mode_badge = (
            "🟢 <b>Live SampattuPay Gateway Connected</b>"
            if self.settings.is_live_gateway_configured
            else "🟡 <b>Sandbox Mode</b> (add <code>SAMPATTUPAY_API_KEY</code> in <code>.env</code>)"
        )
        safe_name = html.escape(first_name)
        safe_store = html.escape(self.settings.merchant_name)
        text = (
            f"👋 Welcome, <b>{safe_name}</b>!\n\n"
            f"<b>{safe_store}</b> — powered by <b>SampattuPay Zero-MDR UPI</b>.\n"
            f"{mode_badge}\n\n"
            "• Pay directly via UPI QR or any UPI app (PhonePe, GPay, Paytm, BHIM)\n"
            "• Instant auto-verification via SampattuPay AutoSync + HMAC webhooks\n"
            "• Automatic VIP channel invite link or digital delivery on payment"
        )
        self.telegram.send_message(chat_id, text, reply_markup=self._main_menu_keyboard())

    def _send_catalog(self, chat_id: int) -> None:
        active_promo = self.store.get_user_promo(chat_id)
        lines = ["<b>🛍 SampattuPay Telegram Store</b>"]
        if active_promo:
            lines.append(f"🎟 Active Promo: <code>{html.escape(active_promo)}</code>")
        lines.append("")

        buttons: list[list[dict[str, Any]]] = []
        for item in CATALOG:
            pricing = calculate_price(item, active_promo)
            price_str = format_inr(pricing.total_paise)
            if pricing.discount_paise > 0:
                price_str = f"<s>{format_inr(pricing.subtotal_paise)}</s> <b>{price_str}</b>"
            else:
                price_str = f"<b>{price_str}</b>"
            lines.append(
                f"• <b>{html.escape(item.name)}</b> [{html.escape(item.badge)}] — {price_str}\n"
                f"  <i>{html.escape(item.description)}</i>"
            )
            buttons.append(
                [
                    {
                        "text": f"💳 Buy {item.name} ({format_inr(pricing.total_paise)})",
                        "callback_data": f"buy:{item.slug}",
                    }
                ]
            )

        buttons.append(
            [
                {"text": "🎟 Promo Codes", "callback_data": "menu:promos"},
                {"text": "📦 My Orders", "callback_data": "menu:orders"},
            ]
        )
        self.telegram.send_message(
            chat_id,
            "\n".join(lines),
            reply_markup={"inline_keyboard": buttons},
        )

    def _send_promos(self, chat_id: int) -> None:
        lines = ["<b>🎟 Available Promo Codes</b>\n"]
        for rule in PROMO_RULES.values():
            lines.append(f"• <code>{rule.code}</code> — {html.escape(rule.label)}")
        lines.append("\nApply with: <code>/promo TELE10</code> (or <code>/promo clear</code> to remove).")
        self.telegram.send_message(chat_id, "\n".join(lines), reply_markup=self._main_menu_keyboard())

    def _handle_promo_command(self, chat_id: int, code: str) -> None:
        if not code:
            self._send_promos(chat_id)
            return
        if code in ("CLEAR", "NONE", "OFF"):
            self.store.set_user_promo(chat_id, "")
            self.telegram.send_message(chat_id, "✅ Promo code cleared.", reply_markup=self._main_menu_keyboard())
            return
        if code not in PROMO_RULES:
            self.telegram.send_message(
                chat_id,
                f"❌ Unknown promo code <code>{html.escape(code)}</code>. Try <code>TELE10</code> or <code>WELCOME100</code>.",
            )
            return
        self.store.set_user_promo(chat_id, code)
        self.telegram.send_message(
            chat_id,
            f"✅ Applied promo <code>{html.escape(code)}</code> ({html.escape(PROMO_RULES[code].label)}). Open /shop to buy!",
            reply_markup=self._main_menu_keyboard(),
        )

    def _send_orders(self, chat_id: int) -> None:
        orders = self.store.list_orders_for_chat(chat_id, limit=8)
        if not orders:
            self.telegram.send_message(
                chat_id,
                "📦 You have no orders yet. Tap <b>Browse Store</b> to place one!",
                reply_markup=self._main_menu_keyboard(),
            )
            return
        lines = ["<b>📦 Your Recent Orders</b>\n"]
        for o in orders:
            icon = {
                "PAID": "✅",
                "PENDING": "⏳",
                "UNDER_REVIEW": "🔎",
                "EXPIRED": "⌛",
                "FAILED": "❌",
            }.get(o.status, "⏳")
            utr_line = f" | UTR: <code>{html.escape(o.utr)}</code>" if o.utr else ""
            lines.append(
                f"{icon} <b>{html.escape(o.order_id)}</b> — {html.escape(o.product_name)}\n"
                f"   Amount: <b>{format_inr(o.amount_paise)}</b> | Status: <b>{html.escape(o.status)}</b>{utr_line}"
            )
        self.telegram.send_message(chat_id, "\n".join(lines), reply_markup=self._main_menu_keyboard())

    def _send_help(self, chat_id: int) -> None:
        text = (
            "<b>❓ Commands & Help</b>\n\n"
            "/start — Main menu\n"
            "/shop — Browse digital products & VIP memberships\n"
            "/test1 — Quick ₹1 Live UPI test checkout\n"
            "/promo CODE — Apply a discount code\n"
            "/orders — View order history & UTRs\n\n"
            "<b>Merchant Webhook Endpoint</b>:\n"
            "<code>POST /api/webhooks/payloom</code> (verified via HMAC-SHA256 <code>X-PayLoom-Signature</code>)"
        )
        self.telegram.send_message(chat_id, text, reply_markup=self._main_menu_keyboard())

    # ------------------------------------------------------------------
    # Checkout & Payment Verification
    # ------------------------------------------------------------------
    def _start_checkout(self, chat_id: int, username: str, first_name: str, slug: str) -> None:
        product = get_product(slug)
        if not product:
            self.telegram.send_message(chat_id, "❌ Product not found.")
            return

        active_promo = self.store.get_user_promo(chat_id)
        pricing = calculate_price(product, active_promo)
        date_str = datetime.now().strftime("%Y%m%d")
        order_id = f"TG-{date_str}-{uuid.uuid4().hex[:6].upper()}"

        session = self.gateway.create_live_checkout(
            order_id=order_id,
            amount_paise=pricing.total_paise,
            title=product.name,
            customer_name=first_name,
        )

        order = self.store.create_order(
            order_id=order_id,
            chat_id=chat_id,
            username=username,
            customer_name=first_name,
            product_slug=product.slug,
            product_name=product.name,
            amount_paise=session.effective_amount_paise,
            promo_code=pricing.applied_promo,
            live_intent_token=session.live_intent_token,
            transaction_ref=session.transaction_ref,
            upi_deep_link=session.upi_deep_link,
        )

        # Build inline buttons (Telegram requires https:// for URL buttons; upi:// goes in message body)
        buttons: list[list[dict[str, Any]]] = []
        if self.settings.is_live_gateway_configured:
            hosted_query = urllib.parse.urlencode(
                {
                    "amount": f"{order.amount_paise / 100.0:.2f}",
                    "order_id": order.order_id,
                    "title": product.name,
                }
            )
            hosted_url = (
                f"{self.settings.sampattupay_base_url}/pay/"
                f"{urllib.parse.quote(self.settings.sampattupay_api_key, safe='')}?{hosted_query}"
            )
            buttons.append([{"text": "🌐 Open Hosted UPI Checkout", "url": hosted_url}])

        buttons.append([{"text": "🔄 Check Payment Status", "callback_data": f"check:{order.order_id}"}])
        if self.settings.is_test_or_sandbox:
            buttons.append([{"text": "🧪 Simulate Paid (Test Mode)", "callback_data": f"sim:{order.order_id}"}])

        unique_paise_note = ""
        if session.effective_amount_paise != pricing.total_paise:
            unique_paise_note = "\n<i>(Exact paise assigned by SampattuPay Unique-Paise Guard for instant auto-match.)</i>"

        caption = (
            f"<b>🧾 Order {html.escape(order.order_id)}</b>\n"
            f"Item: <b>{html.escape(product.name)}</b>\n"
            f"Pay Exact Amount: <b>{format_inr(order.amount_paise)}</b>{unique_paise_note}\n"
            f"Ref: <code>{html.escape(order.transaction_ref)}</code>\n\n"
            "Scan this UPI QR in PhonePe, Google Pay, Paytm, or BHIM.\n"
            "Your order unlocks automatically as soon as payment is received!"
        )

        markup = {"inline_keyboard": buttons}
        if session.upi_qr_png_bytes:
            self.telegram.send_photo_bytes(chat_id, session.upi_qr_png_bytes, caption, reply_markup=markup)
        else:
            fallback_text = (
                f"{caption}\n\n"
                f"<b>UPI URI:</b>\n<code>{html.escape(order.upi_deep_link)}</code>\n\n"
                f"<i>{html.escape(session.message)}</i>"
            )
            self.telegram.send_message(chat_id, fallback_text, reply_markup=markup)

        if session.synced_with_gateway and session.live_intent_token:
            self._spawn_live_poller(order.order_id, session.live_intent_token)

    def _check_order_status(self, chat_id: int, order_id: str) -> None:
        order = self.store.get_order(order_id)
        if not order:
            self.telegram.send_message(chat_id, f"❌ Order <code>{html.escape(order_id)}</code> not found.")
            return
        if order.status == "PAID":
            self.telegram.send_message(
                chat_id,
                f"✅ Order <b>{html.escape(order.order_id)}</b> is already <b>PAID</b> (UTR: <code>{html.escape(order.utr or 'verified')}</code>).",
            )
            return

        if order.live_intent_token:
            res = self.gateway.poll_live_status(order.live_intent_token)
            if res and res.status == "PAID":
                self.fulfill_paid_order(order.order_id, utr=res.utr, reference_code=res.reference_code)
                return
            if res and res.status in ("EXPIRED", "FAILED"):
                self.store.mark_order_status(order.order_id, res.status)
                self.telegram.send_message(
                    chat_id,
                    f"⌛ Order <b>{html.escape(order.order_id)}</b> is <b>{html.escape(res.status)}</b>. Start a fresh checkout from /shop.",
                )
                return

        self.telegram.send_message(
            chat_id,
            f"⏳ Order <b>{html.escape(order.order_id)}</b> is still awaiting payment confirmation.",
        )

    def _spawn_live_poller(self, order_id: str, live_intent_token: str) -> None:
        with self._poller_lock:
            if order_id in self._active_pollers:
                return
            self._active_pollers.add(order_id)

        def _worker() -> None:
            try:
                # Poll every 3 seconds for up to 5 minutes (100 polls)
                for _ in range(100):
                    if self._stop_event.wait(3.0):
                        return
                    current = self.store.get_order(order_id)
                    if not current or current.status in ("PAID", "EXPIRED", "FAILED"):
                        return
                    res = self.gateway.poll_live_status(live_intent_token)
                    if not res:
                        continue
                    if res.status == "PAID":
                        self.fulfill_paid_order(order_id, utr=res.utr, reference_code=res.reference_code)
                        return
                    if res.status in ("EXPIRED", "FAILED"):
                        self.store.mark_order_status(order_id, res.status)
                        try:
                            self.telegram.send_message(
                                current.chat_id,
                                f"⌛ Checkout for <b>{html.escape(order_id)}</b> expired. Use /shop to start a new payment.",
                            )
                        except Exception:
                            pass
                        return
            finally:
                with self._poller_lock:
                    self._active_pollers.discard(order_id)

        threading.Thread(target=_worker, name=f"poll-{order_id}", daemon=True).start()

    # ------------------------------------------------------------------
    # Idempotent Fulfillment (called by EITHER live polling OR HMAC webhook)
    # ------------------------------------------------------------------
    def fulfill_paid_order(
        self,
        order_id: str,
        utr: str = "",
        reference_code: str = "",
    ) -> bool:
        order, should_fulfill = self.store.mark_paid_and_claim_fulfillment(
            order_id=order_id,
            utr=utr,
            reference_code=reference_code,
        )
        if not order or not should_fulfill:
            return False

        product = get_product(order.product_slug)
        delivery_block = ""
        if product:
            delivery_block = f"\n\n🎁 <b>Delivery:</b>\n{html.escape(product.delivery_note)}"
            if product.delivery_type == "vip_invite" and self.settings.vip_channel_id:
                invite = self.telegram.create_single_use_invite_link(
                    self.settings.vip_channel_id,
                    name=f"Order {order.order_id}",
                )
                if invite:
                    delivery_block += f"\n\n🔗 <b>Your Single-Use VIP Invite Link:</b>\n{html.escape(invite)}"

        receipt = (
            f"🎉 <b>Payment Confirmed!</b>\n\n"
            f"Order ID: <code>{html.escape(order.order_id)}</code>\n"
            f"Product: <b>{html.escape(order.product_name)}</b>\n"
            f"Amount Paid: <b>{format_inr(order.amount_paise)}</b>\n"
            f"UTR: <code>{html.escape(order.utr or 'Verified')}</code>"
            f"{delivery_block}"
        )
        try:
            self.telegram.send_message(order.chat_id, receipt, reply_markup=self._main_menu_keyboard())
        except Exception as exc:
            logger.warning("Failed to send receipt to chat %s: %s", order.chat_id, exc)

        if self.settings.admin_chat_id:
            buyer_label = f"@{order.username}" if order.username else order.customer_name
            admin_msg = (
                f"💰 <b>New Telegram Sale Confirmed!</b>\n"
                f"Order: <code>{html.escape(order.order_id)}</code>\n"
                f"Buyer: {html.escape(buyer_label)} (<code>{order.chat_id}</code>)\n"
                f"Item: {html.escape(order.product_name)}\n"
                f"Amount: <b>{format_inr(order.amount_paise)}</b>\n"
                f"UTR: <code>{html.escape(order.utr or 'Verified')}</code>"
            )
            try:
                self.telegram.send_message(self.settings.admin_chat_id, admin_msg)
            except Exception as exc:
                logger.warning("Failed to send admin sale alert: %s", exc)

        return True
