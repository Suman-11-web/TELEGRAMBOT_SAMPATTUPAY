"""Built-in threaded HTTP server for SampattuPay HMAC-SHA256 webhooks and health checks."""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from bot.config import Settings
from bot.handlers import TelegramBotController
from bot.sampattupay_client import verify_webhook_signature
from bot.storage import OrderStore

logger = logging.getLogger(__name__)


def process_webhook_request(
    *,
    raw_body: bytes,
    signature_header: str,
    settings: Settings,
    store: OrderStore,
    controller: TelegramBotController,
) -> tuple[int, dict[str, Any]]:
    """Verify HMAC-SHA256 signature, deduplicate event, and trigger idempotent fulfillment."""
    if not verify_webhook_signature(raw_body, signature_header, settings.sampattupay_webhook_secret):
        return 401, {"error": "Invalid HMAC-SHA256 webhook signature"}

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return 400, {"error": "Invalid JSON body"}

    event_name = str(payload.get("event") or "").strip().lower()
    order_id = str(payload.get("order_id") or "").strip()
    ref_code = str(payload.get("reference_code") or payload.get("transaction_ref") or "").strip()
    utr = str(payload.get("utr") or "").strip()

    event_key = f"{event_name}:{order_id}:{ref_code}:{utr}"
    is_new = store.record_webhook_event_once(event_key, event_name, order_id)
    if not is_new:
        return 200, {"ok": True, "duplicate": True}

    if event_name == "webhook.test_ping":
        return 200, {"ok": True, "message": "Telegram starter webhook reachable!"}

    order = store.get_order_by_ref_or_id(order_id=order_id, transaction_ref=ref_code)
    if not order:
        return 200, {"ok": True, "ignored": "order_not_found"}

    if event_name in ("payment.approved", "payment.test_approved", "payment.cod_confirmed"):
        fulfilled_now = controller.fulfill_paid_order(
            order_id=order.order_id,
            utr=utr,
            reference_code=ref_code,
        )
        return 200, {"ok": True, "status": "PAID", "fulfilled_now": fulfilled_now}

    if event_name == "checkout.expired":
        store.mark_order_status(order.order_id, "EXPIRED")
        return 200, {"ok": True, "status": "EXPIRED"}

    if event_name == "payment.utr_submitted":
        store.mark_order_status(order.order_id, "UNDER_REVIEW", utr=utr)
        return 200, {"ok": True, "status": "UNDER_REVIEW"}

    return 200, {"ok": True, "event": event_name}


def make_webhook_handler(
    settings: Settings,
    store: OrderStore,
    controller: TelegramBotController,
) -> type[BaseHTTPRequestHandler]:
    class SampattuPayWebhookHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.info("HTTP %s - " + format, self.address_string(), *args)

        def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "sampattupay-telegram-bot-starter",
                        "gateway_configured": settings.is_live_gateway_configured,
                    },
                )
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if self.path.split("?", 1)[0].rstrip("/") != "/api/webhooks/payloom":
                self._send_json(404, {"error": "Not found"})
                return

            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 262_144:
                self._send_json(400, {"error": "Invalid payload size"})
                return
            raw_body = self.rfile.read(length)

            sig = (
                self.headers.get("X-PayLoom-Signature")
                or self.headers.get("X-SampattuPay-Signature")
                or ""
            )
            status_code, response_payload = process_webhook_request(
                raw_body=raw_body,
                signature_header=sig,
                settings=settings,
                store=store,
                controller=controller,
            )
            self._send_json(status_code, response_payload)

    return SampattuPayWebhookHandler


def start_webhook_server(
    settings: Settings,
    store: OrderStore,
    controller: TelegramBotController,
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    handler_cls = make_webhook_handler(settings, store, controller)
    server = ThreadingHTTPServer((settings.webhook_host, settings.webhook_port), handler_cls)
    thread = threading.Thread(target=server.serve_forever, name="webhook-http", daemon=True)
    thread.start()
    return server, thread
