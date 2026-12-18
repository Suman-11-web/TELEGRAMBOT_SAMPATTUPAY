"""Official Telegram Bot API HTTP client (never logs bot tokens)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class TelegramAPIError(Exception):
    def __init__(self, message: str, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class TelegramAPIClient:
    API_ORIGIN = "https://api.telegram.org"

    def __init__(self, bot_token: str, timeout: float = 12.0) -> None:
        self._token = (bot_token or "").strip()
        self._timeout = timeout

    def _request(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._token:
            raise TelegramAPIError("Telegram bot token is missing.")
        url = f"{self.API_ORIGIN}/bot{self._token}/{method}"
        body = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                desc = json.loads(raw).get("description") or f"Telegram API HTTP {exc.code}"
            except Exception:
                desc = f"Telegram API HTTP {exc.code}"
            raise TelegramAPIError(desc, status_code=exc.code) from None
        except Exception as exc:
            raise TelegramAPIError(f"Telegram API network error: {type(exc).__name__}") from None

        if not data.get("ok"):
            raise TelegramAPIError(str(data.get("description") or "Telegram API error"))
        return data

    def get_me(self) -> dict[str, Any]:
        return self._request("getMe").get("result") or {}

    def set_webhook(self, webhook_url: str, secret_token: str) -> dict[str, Any]:
        return self._request(
            "setWebhook",
            {
                "url": webhook_url,
                "secret_token": secret_token,
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": False,
            },
        )

    def delete_webhook(self, drop_pending_updates: bool = False) -> dict[str, Any]:
        return self._request("deleteWebhook", {"drop_pending_updates": drop_pending_updates})

    def get_webhook_info(self) -> dict[str, Any]:
        return self._request("getWebhookInfo").get("result") or {}

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._request("sendMessage", payload)

    def send_photo(
        self,
        chat_id: int | str,
        photo_url: str,
        caption: str = "",
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": photo_url,
            "caption": caption[:1024],
            "parse_mode": parse_mode,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._request("sendPhoto", payload)

    def send_photo_bytes(
        self,
        chat_id: int | str,
        image_bytes: bytes,
        filename: str = "upi_qr.png",
        caption: str = "",
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        """Uploads raw PNG/JPEG bytes directly to Telegram via multipart/form-data."""
        if not self._token:
            raise TelegramAPIError("Telegram bot token is missing.")
        boundary = "----PayLoomStoreTgBoundary7MA4YWxkTrZu0gW"
        parts: list[bytes] = []

        def _add_field(name: str, value: str) -> None:
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n".encode("utf-8")
            )

        _add_field("chat_id", str(chat_id))
        if caption:
            _add_field("caption", caption[:1024])
            _add_field("parse_mode", parse_mode)
        if reply_markup:
            _add_field("reply_markup", json.dumps(reply_markup))

        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="photo"; filename="{filename}"\r\n'
            f"Content-Type: image/png\r\n\r\n".encode("utf-8")
            + image_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        url = f"{self.API_ORIGIN}/bot{self._token}/sendPhoto"
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                desc = json.loads(raw).get("description") or f"Telegram API HTTP {exc.code}"
            except Exception:
                desc = f"Telegram API HTTP {exc.code}"
            raise TelegramAPIError(desc, status_code=exc.code) from None
        except Exception as exc:
            raise TelegramAPIError(f"Telegram API network error: {type(exc).__name__}") from None

        if not data.get("ok"):
            raise TelegramAPIError(str(data.get("description") or "Telegram API error"))
        return data

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:180]
        return self._request("answerCallbackQuery", payload)
