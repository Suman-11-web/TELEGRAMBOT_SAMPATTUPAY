"""Telegram Bot connection, reconnection, disconnect, health check, and multi-merchant webhook router."""

from __future__ import annotations

import hmac
import logging

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.auth import IsMerchantMember, require_roles
from accounts.models import MerchantUser, record_audit_log
from telegram_bots.client import TelegramAPIClient, TelegramAPIError
from telegram_bots.models import TelegramBot, generate_webhook_secret_token

logger = logging.getLogger(__name__)

BOTFATHER_INSTRUCTIONS = [
    "Open Telegram and search for @BotFather.",
    "Send /newbot and follow the prompts to set your store bot name and username (ending in 'bot').",
    "Copy the HTTP API token provided by @BotFather and paste it securely below.",
    "PayLoom-Store encrypts your token at rest and automatically registers a secret-verified webhook.",
]


def _build_webhook_url(request, bot: TelegramBot) -> str:
    base = (settings.PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")).rstrip("/")
    return f"{base}/api/telegram/webhook/{bot.public_uid}"


class TelegramBotDetailView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        bot = TelegramBot.objects.filter(merchant=request.user.merchant).first()
        return Response(
            {
                "bot": bot.to_safe_dict() if bot else None,
                "botfather_instructions": BOTFATHER_INSTRUCTIONS,
            }
        )


class TelegramBotConnectView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)]

    def post(self, request):
        raw_token = str(request.data.get("bot_token") or "").strip()
        if not raw_token or ":" not in raw_token or len(raw_token) < 20:
            return Response(
                {"error": "Invalid Telegram bot token format. Copy the full token from @BotFather."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        client = TelegramAPIClient(raw_token)
        try:
            me = client.get_me()
        except TelegramAPIError as exc:
            return Response(
                {"error": f"Telegram rejected the bot token: {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        bot_id = me.get("id")
        bot_username = str(me.get("username") or "")
        bot_first_name = str(me.get("first_name") or "")

        # Prevent another merchant from hijacking an already-connected bot
        if bot_id and TelegramBot.objects.filter(bot_id=bot_id).exclude(merchant=request.user.merchant).exists():
            return Response(
                {"error": "This Telegram bot is already connected to another merchant store."},
                status=status.HTTP_409_CONFLICT,
            )

        bot, _ = TelegramBot.objects.get_or_create(merchant=request.user.merchant)
        bot.set_token(raw_token)
        bot.webhook_secret_token = generate_webhook_secret_token()
        bot.bot_id = bot_id
        bot.bot_username = bot_username
        bot.bot_first_name = bot_first_name
        bot.is_active = True

        webhook_url = _build_webhook_url(request, bot)
        webhook_warning = ""
        if webhook_url.startswith("https://"):
            try:
                client.set_webhook(webhook_url, bot.webhook_secret_token)
                bot.webhook_url = webhook_url
                bot.status = TelegramBot.STATUS_CONNECTED
                bot.last_error = ""
            except TelegramAPIError as exc:
                bot.webhook_url = webhook_url
                bot.status = TelegramBot.STATUS_ERROR
                bot.last_error = str(exc)
                webhook_warning = f"Bot verified, but webhook registration failed: {exc}"
        else:
            # Local HTTP dev environment: token verified; webhook registers once HTTPS PUBLIC_BASE_URL is configured
            bot.webhook_url = webhook_url
            bot.status = TelegramBot.STATUS_CONNECTED
            bot.last_error = ""
            webhook_warning = "Token verified. Set an HTTPS PUBLIC_BASE_URL and click Reconnect to register the live Telegram webhook."

        bot.last_health_check_at = timezone.now()
        bot.save()

        record_audit_log(
            request.user.merchant,
            "telegram_bot.connected",
            actor_email=request.user.email,
            resource_type="telegram_bot",
            resource_id=str(bot.id),
            request=request,
            metadata={"bot_username": bot_username, "status": bot.status},
        )
        return Response(
            {
                "ok": True,
                "bot": bot.to_safe_dict(),
                "warning": webhook_warning,
            },
            status=status.HTTP_200_OK,
        )


class TelegramBotReconnectView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)]

    def post(self, request):
        bot = TelegramBot.objects.filter(merchant=request.user.merchant).first()
        if not bot or not bot.token_encrypted:
            return Response({"error": "No Telegram bot connected yet."}, status=status.HTTP_404_NOT_FOUND)

        raw_token = bot.get_token()
        client = TelegramAPIClient(raw_token)
        bot.webhook_secret_token = generate_webhook_secret_token()
        webhook_url = _build_webhook_url(request, bot)
        try:
            me = client.get_me()
            bot.bot_username = str(me.get("username") or bot.bot_username)
            bot.bot_first_name = str(me.get("first_name") or bot.bot_first_name)
            if webhook_url.startswith("https://"):
                client.set_webhook(webhook_url, bot.webhook_secret_token)
            bot.webhook_url = webhook_url
            bot.status = TelegramBot.STATUS_CONNECTED
            bot.is_active = True
            bot.last_error = ""
            bot.last_health_check_at = timezone.now()
            bot.save()
        except TelegramAPIError as exc:
            bot.status = TelegramBot.STATUS_ERROR
            bot.last_error = str(exc)
            bot.last_health_check_at = timezone.now()
            bot.save(update_fields=["status", "last_error", "last_health_check_at", "updated_at"])
            return Response({"error": str(exc), "bot": bot.to_safe_dict()}, status=status.HTTP_502_BAD_GATEWAY)

        record_audit_log(
            request.user.merchant,
            "telegram_bot.reconnected",
            actor_email=request.user.email,
            resource_type="telegram_bot",
            resource_id=str(bot.id),
            request=request,
        )
        return Response({"ok": True, "bot": bot.to_safe_dict()})


class TelegramBotDisconnectView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)]

    def post(self, request):
        bot = TelegramBot.objects.filter(merchant=request.user.merchant).first()
        if not bot:
            return Response({"error": "No Telegram bot connected."}, status=status.HTTP_404_NOT_FOUND)

        raw_token = bot.get_token()
        if raw_token:
            try:
                TelegramAPIClient(raw_token).delete_webhook(drop_pending_updates=False)
            except TelegramAPIError:
                pass

        bot.token_encrypted = ""
        bot.status = TelegramBot.STATUS_DISCONNECTED
        bot.is_active = False
        bot.webhook_url = ""
        bot.last_error = ""
        bot.save()

        record_audit_log(
            request.user.merchant,
            "telegram_bot.disconnected",
            actor_email=request.user.email,
            resource_type="telegram_bot",
            resource_id=str(bot.id),
            request=request,
        )
        return Response({"ok": True, "bot": bot.to_safe_dict()})


class TelegramBotHealthView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        bot = TelegramBot.objects.filter(merchant=request.user.merchant).first()
        if not bot or not bot.token_encrypted:
            return Response({"healthy": False, "status": "disconnected", "bot": None})

        client = TelegramAPIClient(bot.get_token())
        try:
            me = client.get_me()
            wh_info = client.get_webhook_info()
            bot.last_health_check_at = timezone.now()
            bot.last_error = str(wh_info.get("last_error_message") or "")
            bot.status = TelegramBot.STATUS_ERROR if bot.last_error else TelegramBot.STATUS_CONNECTED
            bot.save(update_fields=["last_health_check_at", "last_error", "status", "updated_at"])
            return Response(
                {
                    "healthy": not bool(bot.last_error),
                    "bot": bot.to_safe_dict(),
                    "telegram_profile": {
                        "id": me.get("id"),
                        "username": me.get("username"),
                        "first_name": me.get("first_name"),
                    },
                    "webhook_info": {
                        "url": wh_info.get("url", ""),
                        "pending_update_count": wh_info.get("pending_update_count", 0),
                        "last_error_message": wh_info.get("last_error_message", ""),
                    },
                }
            )
        except TelegramAPIError as exc:
            bot.status = TelegramBot.STATUS_ERROR
            bot.last_error = str(exc)
            bot.last_health_check_at = timezone.now()
            bot.save(update_fields=["status", "last_error", "last_health_check_at", "updated_at"])
            return Response({"healthy": False, "error": str(exc), "bot": bot.to_safe_dict()}, status=status.HTTP_502_BAD_GATEWAY)


class TelegramWebhookReceiverView(APIView):
    """Multi-merchant Telegram webhook router authenticated via X-Telegram-Bot-Api-Secret-Token."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, bot_uid):
        bot = (
            TelegramBot.objects.select_related("merchant")
            .filter(public_uid=bot_uid, is_active=True)
            .first()
        )
        if not bot or not bot.token_encrypted:
            return Response({"error": "Bot endpoint not active."}, status=status.HTTP_404_NOT_FOUND)

        provided_secret = str(request.META.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN") or "").strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, bot.webhook_secret_token):
            return Response({"error": "Unauthorized webhook request."}, status=status.HTTP_403_FORBIDDEN)

        update = request.data if isinstance(request.data, dict) else {}
        bot.last_webhook_at = timezone.now()
        bot.save(update_fields=["last_webhook_at"])

        from commerce.bot_engine import handle_telegram_update

        try:
            handle_telegram_update(bot, update)
        except Exception as exc:
            logger.exception("Telegram update handling error for merchant %s: %s", bot.merchant_id, exc)
            return Response({"ok": True, "handled": False})

        return Response({"ok": True, "handled": True})
