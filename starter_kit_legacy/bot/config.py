"""Environment-backed configuration loader (zero external dependencies)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(env_path: str | Path = ".env") -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    path = Path(env_path)
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    sampattupay_api_key: str
    sampattupay_webhook_secret: str
    sampattupay_base_url: str
    merchant_upi_id: str
    merchant_name: str
    vip_channel_id: str
    admin_chat_id: str
    webhook_host: str
    webhook_port: int
    db_path: str

    @property
    def is_live_gateway_configured(self) -> bool:
        return (
            bool(self.sampattupay_base_url)
            and bool(self.sampattupay_api_key)
            and "replace_with_your_gateway_key" not in self.sampattupay_api_key
        )

    @property
    def is_test_or_sandbox(self) -> bool:
        return (
            not self.is_live_gateway_configured
            or self.sampattupay_api_key.startswith("pk_test_")
            or self.sampattupay_api_key.startswith("test_")
        )

    @classmethod
    def from_env(cls, env_path: str | Path = ".env") -> "Settings":
        load_dotenv(env_path)
        return cls(
            telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            sampattupay_api_key=os.environ.get("SAMPATTUPAY_API_KEY", "").strip(),
            sampattupay_webhook_secret=os.environ.get("SAMPATTUPAY_WEBHOOK_SECRET", "").strip(),
            sampattupay_base_url=os.environ.get(
                "SAMPATTUPAY_BASE_URL", "https://payloom.pythonanywhere.com"
            )
            .strip()
            .rstrip("/"),
            merchant_upi_id=os.environ.get("MERCHANT_UPI_ID", "merchant@upi").strip(),
            merchant_name=os.environ.get("MERCHANT_NAME", "SampattuPay Telegram Store").strip(),
            vip_channel_id=os.environ.get("VIP_CHANNEL_ID", "").strip(),
            admin_chat_id=os.environ.get("ADMIN_CHAT_ID", "").strip(),
            webhook_host=os.environ.get("WEBHOOK_HOST", "0.0.0.0").strip(),
            webhook_port=int(os.environ.get("WEBHOOK_PORT", "8080").strip() or "8080"),
            db_path=os.environ.get("DB_PATH", "sampattupay_telegram.db").strip(),
        )
