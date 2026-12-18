"""Entrypoint: runs the SampattuPay Telegram Bot + HMAC-SHA256 Webhook Server concurrently."""

from __future__ import annotations

import logging
import signal
import sys
import time

from bot.config import Settings
from bot.handlers import TelegramBotController
from bot.sampattupay_client import SampattuPayClient
from bot.storage import OrderStore
from bot.telegram_api import TelegramBotAPI
from bot.webhook_server import start_webhook_server

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("sampattupay.telegram")


def main() -> int:
    settings = Settings.from_env()
    if (
        not settings.telegram_bot_token
        or "replace_with_your_telegram_bot_token" in settings.telegram_bot_token
    ):
        logger.error(
            "Missing TELEGRAM_BOT_TOKEN. Copy .env.example to .env and add your @BotFather token."
        )
        return 1

    store = OrderStore(settings.db_path)
    gateway = SampattuPayClient(settings)
    telegram = TelegramBotAPI(settings.telegram_bot_token)
    controller = TelegramBotController(settings, store, gateway, telegram)

    webhook_server, _ = start_webhook_server(settings, store, controller)
    logger.info(
        "Webhook server listening on http://%s:%d/api/webhooks/payloom (health: /health)",
        settings.webhook_host,
        settings.webhook_port,
    )

    running = True

    def _shutdown(signum: int, _frame: object) -> None:
        nonlocal running
        logger.info("Received signal %s — shutting down cleanly...", signum)
        running = False
        controller.stop()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        me = telegram.get_me().get("result") or {}
        logger.info("Telegram bot connected as @%s (id=%s)", me.get("username"), me.get("id"))
    except Exception as exc:
        logger.error("Failed to connect to Telegram Bot API (check TELEGRAM_BOT_TOKEN): %s", exc)
        webhook_server.shutdown()
        store.close()
        return 1

    offset: int | None = None
    try:
        while running:
            try:
                updates = telegram.get_updates(offset=offset, poll_timeout=25)
                for upd in updates:
                    update_id = upd.get("update_id")
                    if isinstance(update_id, int):
                        offset = update_id + 1
                    try:
                        controller.handle_update(upd)
                    except Exception as exc:
                        logger.exception("Error handling Telegram update %s: %s", update_id, exc)
            except Exception as exc:
                if running:
                    logger.warning("Polling error (retrying in 3s): %s", exc)
                    time.sleep(3.0)
    finally:
        controller.stop()
        webhook_server.shutdown()
        webhook_server.server_close()
        store.close()
        logger.info("Stopped cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
