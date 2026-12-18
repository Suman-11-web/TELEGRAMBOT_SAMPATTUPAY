"""URL routes for Telegram bot management and multi-merchant webhook ingestion."""

from django.urls import path

from telegram_bots import views

urlpatterns = [
    path("telegram/bot", views.TelegramBotDetailView.as_view()),
    path("telegram/bot/connect", views.TelegramBotConnectView.as_view()),
    path("telegram/bot/reconnect", views.TelegramBotReconnectView.as_view()),
    path("telegram/bot/disconnect", views.TelegramBotDisconnectView.as_view()),
    path("telegram/bot/health", views.TelegramBotHealthView.as_view()),
    path("telegram/webhook/<uuid:bot_uid>", views.TelegramWebhookReceiverView.as_view()),
]
