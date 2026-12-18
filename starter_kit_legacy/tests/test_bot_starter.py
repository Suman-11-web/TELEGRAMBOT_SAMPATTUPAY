"""Automated unit & integration tests for the SampattuPay Telegram Bot Starter Kit."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from bot.catalog import calculate_price, format_inr, get_product
from bot.config import Settings
from bot.handlers import TelegramBotController
from bot.sampattupay_client import (
    SampattuPayClient,
    build_fallback_upi_link,
    decode_data_url_png,
    verify_webhook_signature,
)
from bot.storage import OrderStore
from bot.webhook_server import process_webhook_request


class FakeTelegramAPI:
    def __init__(self) -> None:
        self.messages: list[tuple[int | str, str]] = []
        self.invites_created: list[str] = []

    def send_message(self, chat_id: int | str, text: str, reply_markup: Any = None, parse_mode: str = "HTML") -> dict[str, Any]:
        self.messages.append((chat_id, text))
        return {"ok": True}

    def send_photo_bytes(self, chat_id: int | str, png_bytes: bytes, caption: str, reply_markup: Any = None, parse_mode: str = "HTML") -> dict[str, Any]:
        self.messages.append((chat_id, caption))
        return {"ok": True}

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> dict[str, Any]:
        return {"ok": True}

    def create_single_use_invite_link(self, channel_id: str, name: str = "SampattuPay VIP") -> str:
        self.invites_created.append(channel_id)
        return "single-use-vip-invite-token"


class TestSampattuPayTelegramStarter(unittest.TestCase):
    def test_catalog_paise_math_and_promos(self) -> None:
        pass_item = get_product("live-upi-test-pass")
        self.assertIsNotNone(pass_item)
        assert pass_item is not None
        self.assertEqual(pass_item.price_paise, 100)
        self.assertEqual(format_inr(100), "₹1")
        self.assertEqual(format_inr(137), "₹1.37")

        vip = get_product("vip-community-30d")
        assert vip is not None
        p_10 = calculate_price(vip, "tele10")
        self.assertEqual(p_10.discount_paise, 2990)
        self.assertEqual(p_10.total_paise, 26910)
        self.assertEqual(p_10.applied_promo, "TELE10")

        playbook = get_product("upi-playbook-pdf")
        assert playbook is not None
        p_flat = calculate_price(playbook, "WELCOME100")
        self.assertEqual(p_flat.discount_paise, 10000)
        self.assertEqual(p_flat.total_paise, 39900)

    def test_hmac_sha256_webhook_signature_verification(self) -> None:
        secret = "whsec_unit_test_secret_123"
        body = b'{"event":"payment.approved","order_id":"TG-20261218-ABC123","utr":"435211223344"}'
        digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

        self.assertTrue(verify_webhook_signature(body, digest, secret))
        self.assertTrue(verify_webhook_signature(body, f"sha256={digest}", secret))
        self.assertFalse(verify_webhook_signature(body + b" ", digest, secret))
        self.assertFalse(verify_webhook_signature(body, digest, "wrong_secret"))
        self.assertFalse(verify_webhook_signature(body, "", secret))

    def test_qr_decoder_and_fallback_upi_link(self) -> None:
        raw_png = b"\x89PNG\r\n\x1a\nfake-png-bytes"
        data_url = "data:image/png;base64," + base64.b64encode(raw_png).decode("ascii")
        self.assertEqual(decode_data_url_png(data_url), raw_png)
        self.assertIsNone(decode_data_url_png("not-a-data-url"))

        upi = build_fallback_upi_link("merchant@upi", "Demo Store", 100, "TG-TEST-01", "Test Pass")
        self.assertTrue(upi.startswith("upi://pay?"))
        self.assertIn("pa=merchant%40upi", upi)
        self.assertIn("am=1.00", upi)
        self.assertIn("cu=INR", upi)

    def test_webhook_processing_and_idempotent_fulfillment(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = str(Path(tmpdir) / "test_tg.db")
            settings = Settings(
                telegram_bot_token="000:test",
                sampattupay_api_key="pk_test_replace_with_your_gateway_key",
                sampattupay_webhook_secret="whsec_integration_test_999",
                sampattupay_base_url="https://payloom.pythonanywhere.com",
                merchant_upi_id="merchant@upi",
                merchant_name="Test Store",
                vip_channel_id="-100999888777",
                admin_chat_id="99999",
                webhook_host="127.0.0.1",
                webhook_port=8080,
                db_path=db_file,
            )
            store = OrderStore(db_file)
            fake_tg = FakeTelegramAPI()
            controller = TelegramBotController(
                settings=settings,
                store=store,
                gateway=SampattuPayClient(settings),
                telegram=fake_tg,  # type: ignore[arg-type]
            )
            store.create_order(
                order_id="TG-20261218-VIP001",
                chat_id=12345,
                username="demo_buyer",
                customer_name="Demo Buyer",
                product_slug="vip-community-30d",
                product_name="VIP Builders Channel (30 Days)",
                amount_paise=29900,
            )

            try:
                payload = json.dumps(
                    {
                        "event": "payment.approved",
                        "order_id": "TG-20261218-VIP001",
                        "reference_code": "PLM-TG-001",
                        "utr": "435288991122",
                    }
                ).encode("utf-8")

                # 1. Invalid signature must return HTTP 401
                code, _ = process_webhook_request(
                    raw_body=payload,
                    signature_header="deadbeef",
                    settings=settings,
                    store=store,
                    controller=controller,
                )
                self.assertEqual(code, 401)

                # 2. Valid HMAC-SHA256 signature must mark PAID and deliver VIP invite + admin alert
                good_sig = hmac.new(
                    settings.sampattupay_webhook_secret.encode("utf-8"),
                    payload,
                    hashlib.sha256,
                ).hexdigest()
                code, res_data = process_webhook_request(
                    raw_body=payload,
                    signature_header=good_sig,
                    settings=settings,
                    store=store,
                    controller=controller,
                )
                self.assertEqual(code, 200)
                self.assertTrue(res_data["ok"])
                self.assertTrue(res_data["fulfilled_now"])

                updated = store.get_order("TG-20261218-VIP001")
                assert updated is not None
                self.assertEqual(updated.status, "PAID")
                self.assertEqual(updated.utr, "435288991122")
                self.assertTrue(updated.fulfilled)
                self.assertEqual(len(fake_tg.invites_created), 1)
                self.assertEqual(len(fake_tg.messages), 2)

                # 3. Replay of identical signed webhook must be deduplicated
                code2, res2 = process_webhook_request(
                    raw_body=payload,
                    signature_header=good_sig,
                    settings=settings,
                    store=store,
                    controller=controller,
                )
                self.assertEqual(code2, 200)
                self.assertTrue(res2.get("duplicate"))
                self.assertEqual(len(fake_tg.messages), 2)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
