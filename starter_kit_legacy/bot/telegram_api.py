"""Zero-dependency Telegram Bot API client (long polling, HTML messages, PNG QR uploads, VIP invite links)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from typing import Any


class TelegramBotAPI:
    def __init__(self, bot_token: str, timeout_seconds: float = 35.0) -> None:
        self._bot_token = bot_token.strip()
        self._base_url = f"https://api.telegram.org/bot{self._bot_token}"
        self._timeout = timeout_seconds

    def _post_json(self, method: str, payload: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/{method}",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout or self._timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_me(self) -> dict[str, Any]:
        return self._post_json("getMe", {}, timeout=12.0)

    def get_updates(self, offset: int | None = None, poll_timeout: int = 25) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": poll_timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        data = self._post_json("getUpdates", payload, timeout=poll_timeout + 10.0)
        return list(data.get("result") or [])

    def send_message(
        self,
        chat_id: int | str,
        text: str,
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
        return self._post_json("sendMessage", payload, timeout=15.0)

    def send_photo_bytes(
        self,
        chat_id: int | str,
        png_bytes: bytes,
        caption: str,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        """Upload raw PNG QR bytes directly via multipart/form-data to Telegram sendPhoto."""
        boundary = f"----SampattuPayBoundary{uuid.uuid4().hex}"
        fields: list[tuple[str, str]] = [
            ("chat_id", str(chat_id)),
            ("caption", caption),
            ("parse_mode", parse_mode),
        ]
        if reply_markup:
            fields.append(("reply_markup", json.dumps(reply_markup)))

        parts: list[bytes] = []
        for name, value in fields:
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n"
                ).encode("utf-8")
            )
        parts.append(
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="photo"; filename="sampattupay-upi-qr.png"\r\n'
                "Content-Type: image/png\r\n\r\n"
            ).encode("utf-8")
            + png_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        req = urllib.request.Request(
            f"{self._base_url}/sendPhoto",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:180]
        return self._post_json("answerCallbackQuery", payload, timeout=10.0)

    def create_single_use_invite_link(self, channel_id: str, name: str = "SampattuPay VIP") -> str | None:
        """Generate a 1-member invite link for a private Telegram channel/group."""
        if not channel_id:
            return None
        try:
            resp = self._post_json(
                "createChatInviteLink",
                {
                    "chat_id": channel_id,
                    "name": name[:32],
                    "member_limit": 1,
                },
                timeout=12.0,
            )
            return (resp.get("result") or {}).get("invite_link")
        except Exception:
            return None
