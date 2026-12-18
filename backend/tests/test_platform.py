"""Comprehensive end-to-end test suite for PayLoom-Store Multi-Merchant Telegram Commerce Platform."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import time
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from accounts.models import Merchant
from catalog.models import Category, Product, ProductImage
from commerce.models import Cart, CartItem, Coupon, CustomerAddress, ShippingRule, TelegramCustomer
from core.crypto import decrypt_secret, encrypt_secret
from core.logging_filters import SecretRedactionFilter
from orders.models import NotificationLog, Order, PaymentWebhookEvent, SupportEnquiry
from orders.services import create_order_from_cart
from telegram_bots.client import TelegramAPIError
from telegram_bots.models import TelegramBot


def make_test_png(color=(30, 120, 210), size=(240, 240)) -> SimpleUploadedFile:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="PNG")
    return SimpleUploadedFile("product.png", buf.getvalue(), content_type="image/png")


def sign_sampattupay_v2(secret: str, raw_body: bytes, ts: int | None = None) -> tuple[str, str]:
    ts_str = str(ts if ts is not None else int(time.time()))
    payload = f"{ts_str}.{raw_body.decode('utf-8')}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return ts_str, sig


class PayLoomStorePlatformTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def _register_merchant(self, email: str, store_name: str, password: str = "StrongPass123!") -> dict:
        resp = self.client.post(
            "/api/auth/register",
            {
                "email": email,
                "password": password,
                "store_name": store_name,
                "full_name": f"{store_name} Owner",
                "contact_phone": "9876543210",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        return resp.data

    def _auth_headers(self, token: str) -> dict:
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    # ------------------------------------------------------------------
    # 1. Auth, Password Security, Logout, Email Verification & Crypto
    # ------------------------------------------------------------------
    @override_settings(DEBUG=True)
    def test_01_merchant_auth_register_login_logout_and_verification(self):
        weak = self.client.post(
            "/api/auth/register",
            {"email": "weak@store.com", "password": "short", "store_name": "Weak Store"},
            format="json",
        )
        self.assertEqual(weak.status_code, 400)

        reg = self._register_merchant("owner1@trendygifts.in", "Trendy Gifts")
        token = reg["token"]
        verify_token = reg["dev_email_verification_token"]
        self.assertIn("merchant", reg)
        self.assertEqual(reg["user"]["role"], "owner")

        me = self.client.get("/api/merchant/profile", **self._auth_headers(token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data["merchant"]["store_name"], "Trendy Gifts")

        ver = self.client.post("/api/auth/verify-email", {"token": verify_token}, format="json", **self._auth_headers(token))
        self.assertEqual(ver.status_code, 200)
        self.assertTrue(ver.data["user"]["email_verified"])

        out = self.client.post("/api/auth/logout", **self._auth_headers(token))
        self.assertEqual(out.status_code, 200)
        after_logout = self.client.get("/api/merchant/profile", **self._auth_headers(token))
        self.assertEqual(after_logout.status_code, 401)

        login = self.client.post(
            "/api/auth/login",
            {"email": "owner1@trendygifts.in", "password": "StrongPass123!"},
            format="json",
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("token", login.data)

    def test_02_encryption_and_log_secret_redaction(self):
        raw = "123456789:AAFakeTelegramBotTokenSecretValueXYZ"
        enc = encrypt_secret(raw)
        self.assertTrue(enc.startswith("enc:v1:"))
        self.assertNotIn(raw, enc)
        self.assertEqual(decrypt_secret(enc), raw)

        flt = SecretRedactionFilter()
        rec = logging.LogRecord("test", logging.INFO, "", 0, f"token={raw} sp_live_abc1234567890", (), None)
        flt.filter(rec)
        self.assertNotIn("AAFakeTelegramBotToken", rec.msg)
        self.assertNotIn("sp_live_abc1234567890", rec.msg)

    # ------------------------------------------------------------------
    # 2. Multi-Merchant Tenant Isolation & RBAC
    # ------------------------------------------------------------------
    def test_03_multi_merchant_strict_isolation_and_rbac(self):
        m1 = self._register_merchant("m1@trendy.in", "Trendy Gifts")
        m2 = self._register_merchant("m2@mrida.in", "Mrida Living")
        h1 = self._auth_headers(m1["token"])
        h2 = self._auth_headers(m2["token"])

        cat = self.client.post("/api/categories", {"name": "Gift Boxes"}, format="json", **h1)
        self.assertEqual(cat.status_code, 201)
        cat_id = cat.data["category"]["id"]

        prod = self.client.post(
            "/api/products",
            {"name": "Luxury Hamper", "price_paise": 99900, "stock_quantity": 10, "category_id": cat_id},
            format="json",
            **h1,
        )
        self.assertEqual(prod.status_code, 201)
        prod_id = prod.data["product"]["id"]

        self.assertEqual(self.client.get(f"/api/products/{prod_id}", **h2).status_code, 404)
        self.assertEqual(
            self.client.patch(f"/api/products/{prod_id}", {"name": "Hacked"}, format="json", **h2).status_code, 404
        )
        self.assertEqual(self.client.delete(f"/api/products/{prod_id}", **h2).status_code, 404)
        self.assertEqual(self.client.get("/api/products", **h2).data["products"], [])
        self.assertEqual(self.client.get(f"/api/categories/{cat_id}", **h2).status_code, 404)

        staff_add = self.client.post(
            "/api/merchant/team",
            {"email": "staff1@trendy.in", "password": "StaffPass123!", "role": "staff", "full_name": "Staff One"},
            format="json",
            **h1,
        )
        self.assertEqual(staff_add.status_code, 201)
        staff_login = self.client.post(
            "/api/auth/login",
            {"email": "staff1@trendy.in", "password": "StaffPass123!"},
            format="json",
        )
        h_staff = self._auth_headers(staff_login.data["token"])
        self.assertEqual(
            self.client.post("/api/products", {"name": "Forbidden", "price_paise": 1000}, format="json", **h_staff).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/api/merchant/sampattupay-config", {"api_key": "sp_live_x"}, format="json", **h_staff).status_code,
            403,
        )

    # ------------------------------------------------------------------
    # 3. Telegram Bot Connection, Validation, Webhook Auth & Multi-Bot Routing
    # ------------------------------------------------------------------
    @patch("telegram_bots.views.TelegramAPIClient")
    def test_04_telegram_bot_connect_invalid_token_hijack_and_webhook_auth(self, mock_tg_cls):
        m1 = self._register_merchant("bot1@trendy.in", "Trendy Gifts")
        m2 = self._register_merchant("bot2@mrida.in", "Mrida Living")
        h1 = self._auth_headers(m1["token"])
        h2 = self._auth_headers(m2["token"])

        mock_instance = mock_tg_cls.return_value
        mock_instance.get_me.side_effect = TelegramAPIError("Unauthorized", status_code=401)
        bad = self.client.post("/api/telegram/bot/connect", {"bot_token": "111:BADTOKEN"}, format="json", **h1)
        self.assertEqual(bad.status_code, 400)

        mock_instance.get_me.side_effect = None
        mock_instance.get_me.return_value = {"id": 9001001, "username": "TrendyGiftsBot", "first_name": "Trendy Gifts"}
        mock_instance.set_webhook.return_value = True
        ok = self.client.post(
            "/api/telegram/bot/connect",
            {"bot_token": "9001001:AAValidTokenTrendyGiftsSecret123456"},
            format="json",
            **h1,
        )
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["bot"]["bot_username"], "TrendyGiftsBot")
        self.assertNotIn("AAValidTokenTrendyGiftsSecret123456", json.dumps(ok.data))

        hijack = self.client.post(
            "/api/telegram/bot/connect",
            {"bot_token": "9001001:AAValidTokenTrendyGiftsSecret123456"},
            format="json",
            **h2,
        )
        self.assertEqual(hijack.status_code, 409)

        bot = TelegramBot.objects.get(bot_id=9001001)
        self.assertTrue(bot.token_encrypted.startswith("enc:v1:"))

        bad_wh = self.client.post(
            f"/api/telegram/webhook/{bot.public_uid}",
            {"update_id": 1, "message": {"chat": {"id": 555}, "from": {"id": 555}, "text": "/start"}},
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="wrong-secret",
        )
        self.assertEqual(bad_wh.status_code, 403)

        with patch("commerce.bot_engine.TelegramAPIClient") as mock_engine_tg:
            good_wh = self.client.post(
                f"/api/telegram/webhook/{bot.public_uid}",
                {"update_id": 2, "message": {"chat": {"id": 555}, "from": {"id": 555, "first_name": "Riya"}, "text": "/start"}},
                format="json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=bot.webhook_secret_token,
            )
            self.assertEqual(good_wh.status_code, 200)
            self.assertTrue(mock_engine_tg.return_value.send_message.called)
            sent_text = mock_engine_tg.return_value.send_message.call_args[0][1]
            self.assertIn("Trendy Gifts", sent_text)

        mock_instance.get_webhook_info.return_value = {"url": bot.webhook_url, "pending_update_count": 0}
        health = self.client.get("/api/telegram/bot/health", **h1)
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.data["webhook_info"]["pending_update_count"], 0)

        disc = self.client.post("/api/telegram/bot/disconnect", **h1)
        self.assertEqual(disc.status_code, 200)
        self.assertEqual(disc.data["bot"]["status"], TelegramBot.STATUS_DISCONNECTED)

    # ------------------------------------------------------------------
    # 4. Product Multi-Image Upload (4+ Images), Validation & Variants
    # ------------------------------------------------------------------
    def test_05_product_gallery_four_images_validation_and_variants(self):
        m1 = self._register_merchant("cat@trendy.in", "Trendy Gifts")
        h1 = self._auth_headers(m1["token"])

        prod_resp = self.client.post(
            "/api/products",
            {"name": "Ceramic Mug", "price_paise": 49900, "stock_quantity": 20, "sku": "MUG-01"},
            format="json",
            **h1,
        )
        prod_id = prod_resp.data["product"]["id"]

        for i in range(4):
            up = self.client.post(
                f"/api/products/{prod_id}/images",
                {"image": make_test_png(color=(i * 40, 100, 200)), "alt_text": f"View {i + 1}"},
                format="multipart",
                **h1,
            )
            self.assertEqual(up.status_code, 201, up.data)

        self.assertEqual(ProductImage.objects.filter(product_id=prod_id).count(), 4)

        bad_file = SimpleUploadedFile("evil.txt", b"not an image", content_type="text/plain")
        bad_up = self.client.post(
            f"/api/products/{prod_id}/images",
            {"image": bad_file},
            format="multipart",
            **h1,
        )
        self.assertEqual(bad_up.status_code, 400)

        v1 = self.client.post(
            f"/api/products/{prod_id}/variants",
            {"name": "Large / Cobalt", "size": "Large", "color": "Cobalt", "price_paise": 59900, "stock_quantity": 5},
            format="json",
            **h1,
        )
        self.assertEqual(v1.status_code, 201)
        self.assertEqual(v1.data["variant"]["effective_price_paise"], 59900)

        del_resp = self.client.delete(f"/api/products/{prod_id}", **h1)
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(Product.objects.get(id=prod_id).status, Product.STATUS_ARCHIVED)

    # ------------------------------------------------------------------
    # 5. Full E2E Shopping Bot, Cart, Coupons, Shipping, SampattuPay Session & Webhooks
    # ------------------------------------------------------------------
    @patch("orders.services.SampattuPayClient.create_checkout_session")
    @patch("orders.services.TelegramAPIClient")
    @patch("commerce.bot_engine.TelegramAPIClient")
    def test_06_end_to_end_shopping_checkout_sampattupay_webhooks_and_fulfilment(
        self, mock_bot_tg, mock_notif_tg, mock_sp_create
    ):
        m1 = self._register_merchant("shop@mrida.in", "Mrida Living")
        h1 = self._auth_headers(m1["token"])
        merchant = Merchant.objects.get(id=m1["merchant"]["id"])
        merchant.notification_prefs = {
            **merchant.notification_prefs,
            "merchant_telegram_chat_id": "999000111",
        }
        merchant.save(update_fields=["notification_prefs"])

        sp_base = settings.SAMPATTUPAY_DEFAULT_BASE_URL
        sp_cfg = self.client.patch(
            "/api/merchant/sampattupay-config",
            {
                "sampattupay_base_url": sp_base,
                "api_key": "sp_live_mrida_test_key_12345",
                "webhook_secret": "whsec_mrida_secret_987654321",
                "checkout_mode": "checkout_session",
            },
            format="json",
            **h1,
        )
        self.assertEqual(sp_cfg.status_code, 200)
        self.assertNotIn("whsec_mrida_secret_987654321", json.dumps(sp_cfg.data))

        bot = TelegramBot.objects.create(
            merchant=merchant,
            bot_id=880011,
            bot_username="MridaLivingBot",
            bot_first_name="Mrida Living",
            status=TelegramBot.STATUS_CONNECTED,
        )
        bot.set_token("880011:AAFakeMridaBotTokenForUnitTests")
        bot.save()

        cat = Category.objects.create(merchant=merchant, name="Home Decor")
        product = Product.objects.create(
            merchant=merchant,
            category=cat,
            name="Brass Diya Set",
            price_paise=100000,
            stock_quantity=3,
            low_stock_threshold=2,
        )
        Coupon.objects.create(
            merchant=merchant,
            code="SAVE10",
            discount_type=Coupon.TYPE_PERCENT,
            discount_value=10,
            min_order_paise=50000,
            max_uses=1,
        )
        Coupon.objects.create(
            merchant=merchant,
            code="EXPIRED50",
            discount_type=Coupon.TYPE_PERCENT,
            discount_value=50,
            valid_until=timezone.now() - timedelta(days=1),
        )
        ShippingRule.objects.create(
            merchant=merchant,
            name="Bengaluru Local",
            rule_type=ShippingRule.RULE_PREFIX,
            pincode_pattern="560",
            is_serviceable=True,
            shipping_charge_paise=5000,
            free_above_paise=200000,
            priority=1,
        )
        ShippingRule.objects.create(
            merchant=merchant,
            name="Blocked Remote",
            rule_type=ShippingRule.RULE_EXACT,
            pincode_pattern="999999",
            is_serviceable=False,
            priority=0,
        )

        def send_tg(update_dict):
            return self.client.post(
                f"/api/telegram/webhook/{bot.public_uid}",
                update_dict,
                format="json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=bot.webhook_secret_token,
            )

        send_tg({"update_id": 10, "message": {"chat": {"id": 1001}, "from": {"id": 1001, "first_name": "Aarav"}, "text": "/start"}})
        send_tg({"update_id": 11, "callback_query": {"id": "cb1", "from": {"id": 1001}, "message": {"chat": {"id": 1001}}, "data": f"add:{product.id}:none"}})
        cart_item = CartItem.objects.get(cart__merchant=merchant, cart__customer__telegram_user_id=1001)
        send_tg({"update_id": 12, "callback_query": {"id": "cb2", "from": {"id": 1001}, "message": {"chat": {"id": 1001}}, "data": f"cinc:{cart_item.id}"}})
        cart_item.refresh_from_db()
        self.assertEqual(cart_item.quantity, 2)

        send_tg({"update_id": 13, "callback_query": {"id": "cb3", "from": {"id": 1001}, "message": {"chat": {"id": 1001}}, "data": "cart:coupon"}})
        send_tg({"update_id": 14, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "EXPIRED50"}})
        cart = Cart.objects.get(merchant=merchant, customer__telegram_user_id=1001)
        self.assertIsNone(cart.coupon)

        send_tg({"update_id": 15, "callback_query": {"id": "cb4", "from": {"id": 1001}, "message": {"chat": {"id": 1001}}, "data": "cart:coupon"}})
        send_tg({"update_id": 16, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "SAVE10"}})
        cart.refresh_from_db()
        self.assertEqual(cart.coupon.code, "SAVE10")

        mock_sp_create.return_value = {
            "session_token": "sess_tok_mrida_001",
            "status_token": "stat_tok_mrida_001",
            "transaction_ref": "TXN_MRIDA_001",
            "checkout_url": f"{sp_base}/pay/sp_live_mrida_test_key_12345?session=sess_tok_mrida_001",
            "status_url": f"{sp_base}/order-status/stat_tok_mrida_001",
            "expires_at": None,
            "status": "pending",
        }

        send_tg({"update_id": 17, "callback_query": {"id": "cb5", "from": {"id": 1001}, "message": {"chat": {"id": 1001}}, "data": "checkout:start"}})
        send_tg({"update_id": 18, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "Aarav Sharma"}})
        send_tg({"update_id": 19, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "9876543210"}})
        send_tg({"update_id": 20, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "12 MG Road"}})
        send_tg({"update_id": 21, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "Bengaluru, Karnataka"}})
        send_tg({"update_id": 22, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "999999"}})
        self.assertEqual(Order.objects.filter(merchant=merchant).count(), 0)
        send_tg({"update_id": 23, "message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "560001"}})

        order = Order.objects.get(merchant=merchant)
        self.assertEqual(order.subtotal_paise, 200000)
        self.assertEqual(order.discount_paise, 20000)
        self.assertEqual(order.shipping_paise, 5000)
        self.assertEqual(order.total_paise, 185000)
        self.assertEqual(order.payment_status, Order.PAY_PENDING)
        self.assertEqual(order.sampattupay_session_token, "sess_tok_mrida_001")

        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 1)
        self.assertTrue(
            NotificationLog.objects.filter(merchant=merchant, event_key="merchant_low_stock").exists()
        )

        customer = TelegramCustomer.objects.get(merchant=merchant, telegram_user_id=1001)
        addr = CustomerAddress.objects.get(merchant=merchant, customer=customer)
        dup_order, dup_err = create_order_from_cart(merchant, customer, addr, idempotency_key=order.idempotency_key)
        self.assertEqual(dup_order.id, order.id)
        self.assertEqual(dup_err, "")

        wh_url = f"/api/payments/sampattupay/webhook/{merchant.webhook_uid}"
        secret = "whsec_mrida_secret_987654321"

        bad_payload = json.dumps({"event": "payment.approved", "order_id": order.order_number, "amount_paise": 185000}).encode()
        r_bad = self.client.post(
            wh_url,
            data=bad_payload,
            content_type="application/json",
            HTTP_X_PAYLOOM_EVENT="payment.approved",
            HTTP_X_PAYLOOM_EVENT_ID="evt_bad_sig",
            HTTP_X_PAYLOOM_TIMESTAMP=str(int(time.time())),
            HTTP_X_PAYLOOM_SIGNATURE_V2="deadbeef",
        )
        self.assertEqual(r_bad.status_code, 401)

        tamper_payload = json.dumps(
            {"event": "payment.approved", "order_id": order.order_number, "amount_paise": 100, "currency": "INR"}
        ).encode()
        ts_t, sig_t = sign_sampattupay_v2(secret, tamper_payload)
        r_tamper = self.client.post(
            wh_url,
            data=tamper_payload,
            content_type="application/json",
            HTTP_X_PAYLOOM_EVENT="payment.approved",
            HTTP_X_PAYLOOM_EVENT_ID="evt_tamper_001",
            HTTP_X_PAYLOOM_TIMESTAMP=ts_t,
            HTTP_X_PAYLOOM_SIGNATURE_V2=sig_t,
        )
        self.assertEqual(r_tamper.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAY_PENDING)

        ok_payload = json.dumps(
            {
                "event": "payment.approved",
                "order_id": order.order_number,
                "transaction_ref": "TXN_MRIDA_001",
                "amount_paise": 185000,
                "currency": "INR",
                "utr": "435123456789",
                "verification_source": "android_autosync_v1.5",
            }
        ).encode()
        ts_ok, sig_ok = sign_sampattupay_v2(secret, ok_payload)
        r_ok = self.client.post(
            wh_url,
            data=ok_payload,
            content_type="application/json",
            HTTP_X_PAYLOOM_EVENT="payment.approved",
            HTTP_X_PAYLOOM_EVENT_ID="evt_paid_001",
            HTTP_X_PAYLOOM_TIMESTAMP=ts_ok,
            HTTP_X_PAYLOOM_SIGNATURE_V2=sig_ok,
        )
        self.assertEqual(r_ok.status_code, 200, r_ok.data)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAY_PAID)
        self.assertEqual(order.fulfilment_status, Order.FULFIL_CONFIRMED)
        self.assertEqual(order.sampattupay_utr, "435123456789")

        notif_count_before = NotificationLog.objects.filter(merchant=merchant).count()
        r_dup = self.client.post(
            wh_url,
            data=ok_payload,
            content_type="application/json",
            HTTP_X_PAYLOOM_EVENT="payment.approved",
            HTTP_X_PAYLOOM_EVENT_ID="evt_paid_001",
            HTTP_X_PAYLOOM_TIMESTAMP=ts_ok,
            HTTP_X_PAYLOOM_SIGNATURE_V2=sig_ok,
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertTrue(r_dup.data.get("duplicate"))
        self.assertEqual(NotificationLog.objects.filter(merchant=merchant).count(), notif_count_before)
        self.assertEqual(PaymentWebhookEvent.objects.filter(merchant=merchant, event_id="evt_paid_001").count(), 1)

        ship = self.client.patch(
            f"/api/orders/{order.id}/fulfilment",
            {"fulfilment_status": "shipped", "tracking_number": "BLUEDART9911", "tracking_carrier": "BlueDart"},
            format="json",
            **h1,
        )
        self.assertEqual(ship.status_code, 200)
        self.assertEqual(ship.data["order"]["fulfilment_status"], "shipped")
        self.assertEqual(ship.data["order"]["tracking_number"], "BLUEDART9911")

        mock_bot_tg.return_value.send_message.reset_mock()
        send_tg({"update_id": 30, "message": {"chat": {"id": 2002}, "from": {"id": 2002, "first_name": "Other"}, "text": "/orders"}})
        c2_text = mock_bot_tg.return_value.send_message.call_args[0][1]
        self.assertNotIn(order.order_number, c2_text)
        self.assertIn("haven't placed any orders", c2_text)

        analytics = self.client.get("/api/analytics/overview", **h1)
        self.assertEqual(analytics.status_code, 200)
        self.assertEqual(analytics.data["analytics"]["paid_orders"], 1)
        self.assertEqual(analytics.data["analytics"]["revenue_paise"], 185000)

    # ------------------------------------------------------------------
    # 6. Expired / Failed Payment Restores Stock & Support Enquiry Reply
    # ------------------------------------------------------------------
    @patch("orders.services.SampattuPayClient.create_checkout_session")
    @patch("orders.services.TelegramAPIClient")
    def test_07_expired_payment_restores_stock_and_support_enquiry(self, mock_tg, mock_sp):
        m1 = self._register_merchant("exp@store.in", "Test Store")
        h1 = self._auth_headers(m1["token"])
        merchant = Merchant.objects.get(id=m1["merchant"]["id"])
        merchant.set_sampattupay_api_key("sp_live_exp")
        merchant.set_sampattupay_webhook_secret("whsec_exp_secret_123")
        merchant.save()

        product = Product.objects.create(merchant=merchant, name="Artisan Candle", price_paise=50000, stock_quantity=4)
        customer = TelegramCustomer.objects.create(
            merchant=merchant, telegram_user_id=7777, telegram_chat_id=7777, full_name="Meera"
        )
        addr = CustomerAddress.objects.create(
            merchant=merchant,
            customer=customer,
            full_name="Meera",
            phone="9876500000",
            address_line1="44 Indiranagar",
            city="Bengaluru",
            state="Karnataka",
            pincode="560038",
        )
        cart = Cart.objects.create(merchant=merchant, customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=2)

        sp_base = settings.SAMPATTUPAY_DEFAULT_BASE_URL
        mock_sp.return_value = {
            "session_token": "sess_exp_1",
            "status_token": "stat_exp_1",
            "transaction_ref": "TXN_EXP_1",
            "checkout_url": f"{sp_base}/pay/sp_live_exp?session=sess_exp_1",
            "status_url": "",
            "expires_at": None,
            "status": "pending",
        }
        order, err = create_order_from_cart(merchant, customer, addr, idempotency_key="exp-order-1")
        self.assertEqual(err, "")
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 2)

        payload = json.dumps(
            {"event": "checkout.expired", "order_id": order.order_number, "amount_paise": 100000, "currency": "INR"}
        ).encode()
        ts, sig = sign_sampattupay_v2("whsec_exp_secret_123", payload)
        resp = self.client.post(
            f"/api/payments/sampattupay/webhook/{merchant.webhook_uid}",
            data=payload,
            content_type="application/json",
            HTTP_X_PAYLOOM_EVENT="checkout.expired",
            HTTP_X_PAYLOOM_EVENT_ID="evt_exp_1",
            HTTP_X_PAYLOOM_TIMESTAMP=ts,
            HTTP_X_PAYLOOM_SIGNATURE_V2=sig,
        )
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAY_EXPIRED)
        self.assertEqual(product.stock_quantity, 4)

        enq = SupportEnquiry.objects.create(merchant=merchant, customer=customer, message="When will restock happen?")
        reply = self.client.post(
            f"/api/support/enquiries/{enq.id}/reply",
            {"reply": "Restocking tomorrow at 10 AM!"},
            format="json",
            **h1,
        )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.data["enquiry"]["status"], SupportEnquiry.STATUS_REPLIED)

    # ------------------------------------------------------------------
    # 7. Embed UPI Live-Status SUCCESS & UTR Challenge Ownership Unlock
    # ------------------------------------------------------------------
    @patch("orders.services.SampattuPayClient.verify_embed_utr_tail")
    @patch("orders.services.SampattuPayClient.check_embed_live_status")
    @patch("orders.services.TelegramAPIClient")
    @patch("commerce.bot_engine.TelegramAPIClient")
    def test_08_embed_live_status_success_and_utr_challenge_unlock(
        self, mock_bot_tg, mock_notif_tg, mock_live_status, mock_verify_utr
    ):
        reg = self._register_merchant("embed@store.in", "Embed Store")
        merchant = Merchant.objects.get(id=reg["merchant"]["id"])
        merchant.sampattupay_checkout_mode = Merchant.CHECKOUT_MODE_EMBED
        merchant.set_sampattupay_api_key("pk_live_embed_001")
        merchant.set_sampattupay_webhook_secret("whsec_embed_001")
        merchant.save()

        bot = TelegramBot.objects.create(
            merchant=merchant,
            bot_id=770022,
            bot_username="EmbedTestBot",
            bot_first_name="Embed Store",
            status=TelegramBot.STATUS_CONNECTED,
        )
        bot.set_token("770022:AAFakeEmbedBotTokenForUnitTests")
        bot.save()

        customer = TelegramCustomer.objects.create(
            merchant=merchant, telegram_user_id=5050, telegram_chat_id=5050, full_name="Suman"
        )
        order = Order.objects.create(
            merchant=merchant,
            customer=customer,
            idempotency_key="embed-utr-1",
            subtotal_paise=100,
            total_paise=100,
            payment_status=Order.PAY_PENDING,
            fulfilment_status=Order.FULFIL_PENDING,
            sampattupay_session_token="li_test_utr_challenge_001",
            sampattupay_transaction_ref="PL20261218TEST001",
        )

        def send_tg(update_dict):
            return self.client.post(
                f"/api/telegram/webhook/{bot.public_uid}",
                update_dict,
                format="json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=bot.webhook_secret_token,
            )

        # 1) SampattuPay signals needs_utr_challenge -> bot asks for UTR last-4 / sender name
        mock_live_status.return_value = {
            "matched": False,
            "status": "listening",
            "reconciliation_status": "PENDING",
            "needs_utr_challenge": True,
            "utr_challenge_source": "FamApp",
            "challenge_mode": "both",
            "remaining_seconds": 210,
            "expired": False,
        }
        r1 = send_tg(
            {
                "update_id": 101,
                "callback_query": {
                    "id": "cb_pay_1",
                    "from": {"id": 5050},
                    "message": {"chat": {"id": 5050}},
                    "data": f"paycheck:{order.id}",
                },
            }
        )
        self.assertEqual(r1.status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.conversation_state, TelegramCustomer.STATE_AWAITING_UTR_PROOF)
        prompt_text = mock_bot_tg.return_value.send_message.call_args[0][1]
        self.assertIn("Payment Detected via FamApp", prompt_text)

        # 2) Customer replies with last 4 digits of UTR -> verify-utr-tail unlocks & confirms order
        mock_verify_utr.return_value = {
            "success": True,
            "matched": True,
            "reconciliation_status": "SUCCESS",
            "verification_source": "utr_tail_verified",
            "utr": "435199887766",
            "reference_code": "PLM-AABB1122",
        }
        r2 = send_tg(
            {
                "update_id": 102,
                "message": {"chat": {"id": 5050}, "from": {"id": 5050}, "text": "7766"},
            }
        )
        self.assertEqual(r2.status_code, 200)
        order.refresh_from_db()
        customer.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAY_PAID)
        self.assertEqual(order.fulfilment_status, Order.FULFIL_CONFIRMED)
        self.assertEqual(order.sampattupay_utr, "435199887766")
        self.assertEqual(customer.conversation_state, TelegramCustomer.STATE_IDLE)

        # 3) Order #2 confirms cleanly when reconciliation_status == 'SUCCESS' on /orders auto-sync
        order2 = Order.objects.create(
            merchant=merchant,
            customer=customer,
            idempotency_key="embed-success-2",
            subtotal_paise=100,
            total_paise=100,
            payment_status=Order.PAY_PENDING,
            fulfilment_status=Order.FULFIL_PENDING,
            sampattupay_session_token="li_test_success_002",
            sampattupay_transaction_ref="PL20261218TEST002",
        )
        mock_live_status.return_value = {
            "matched": False,
            "status": "Auto-Approved via FamApp",
            "reconciliation_status": "SUCCESS",
            "verification_source": "plain_amount_direct_approved",
            "utr": "PLM-AUTO9988",
        }
        r3 = send_tg(
            {
                "update_id": 103,
                "message": {"chat": {"id": 5050}, "from": {"id": 5050}, "text": "/orders"},
            }
        )
        self.assertEqual(r3.status_code, 200)
        order2.refresh_from_db()
        self.assertEqual(order2.payment_status, Order.PAY_PAID)
        self.assertEqual(order2.sampattupay_utr, "PLM-AUTO9988")
