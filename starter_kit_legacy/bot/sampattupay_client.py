"""Direct SampattuPay Gateway client (Embed API + Live Status + HMAC-SHA256 Webhook Verifier)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from bot.config import Settings


@dataclass(frozen=True)
class LiveCheckoutSession:
    order_id: str
    live_intent_token: str
    transaction_ref: str
    upi_deep_link: str
    upi_qr_png_bytes: bytes | None
    effective_amount_paise: int
    synced_with_gateway: bool
    message: str


@dataclass(frozen=True)
class LiveStatusResult:
    status: str  # PENDING | UNDER_REVIEW | PAID | EXPIRED | FAILED
    utr: str
    reference_code: str
    matched_source: str


def decode_data_url_png(data_url: str | None) -> bytes | None:
    """Decode a data:image/png;base64,... URI returned by SampattuPay into raw PNG bytes."""
    if not data_url or not isinstance(data_url, str):
        return None
    prefix = "base64,"
    idx = data_url.find(prefix)
    if idx < 0:
        return None
    try:
        return base64.b64decode(data_url[idx + len(prefix) :])
    except Exception:
        return None


def build_fallback_upi_link(
    merchant_upi_id: str,
    merchant_name: str,
    amount_paise: int,
    order_id: str,
    note: str,
) -> str:
    """Build a standard NPCI upi://pay URI for offline/sandbox fallback."""
    params = urllib.parse.urlencode(
        {
            "pa": merchant_upi_id,
            "pn": merchant_name,
            "tr": order_id,
            "tn": note[:80],
            "am": f"{amount_paise / 100.0:.2f}",
            "cu": "INR",
        }
    )
    return f"upi://pay?{params}"


def verify_webhook_signature(
    raw_body: bytes, signature_header: str, webhook_secret: str
) -> bool:
    """Constant-time HMAC-SHA256 verification for X-PayLoom-Signature / X-SampattuPay-Signature."""
    if not webhook_secret or not signature_header:
        return False
    provided = signature_header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided[7:].strip()
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected.lower(), provided.lower())


class SampattuPayClient:
    def __init__(self, settings: Settings, timeout_seconds: float = 12.0) -> None:
        self._settings = settings
        self._timeout = timeout_seconds

    def create_live_checkout(
        self,
        *,
        order_id: str,
        amount_paise: int,
        title: str,
        customer_name: str,
    ) -> LiveCheckoutSession:
        fallback_link = build_fallback_upi_link(
            merchant_upi_id=self._settings.merchant_upi_id,
            merchant_name=self._settings.merchant_name,
            amount_paise=amount_paise,
            order_id=order_id,
            note=f"{title} {order_id}",
        )

        if not self._settings.is_live_gateway_configured:
            return LiveCheckoutSession(
                order_id=order_id,
                live_intent_token="",
                transaction_ref=order_id,
                upi_deep_link=fallback_link,
                upi_qr_png_bytes=None,
                effective_amount_paise=amount_paise,
                synced_with_gateway=False,
                message="Sandbox mode active (set SAMPATTUPAY_API_KEY in .env for live QR + AutoSync).",
            )

        query = urllib.parse.urlencode(
            {
                "amount": f"{amount_paise / 100.0:.2f}",
                "order_id": order_id,
                "title": title,
                "customer_name": customer_name,
            }
        )
        api_key_enc = urllib.parse.quote(self._settings.sampattupay_api_key, safe="")
        url = f"{self._settings.sampattupay_base_url}/api/embed/{api_key_enc}?{query}"

        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Cache-Control": "no-cache",
                "User-Agent": "SampattuPay-Telegram-Starter/1.0",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            try:
                err_msg = json.loads(err_body).get("error") or f"HTTP {exc.code}"
            except Exception:
                err_msg = f"HTTP {exc.code}"
            return LiveCheckoutSession(
                order_id=order_id,
                live_intent_token="",
                transaction_ref=order_id,
                upi_deep_link=fallback_link,
                upi_qr_png_bytes=None,
                effective_amount_paise=amount_paise,
                synced_with_gateway=False,
                message=f"Gateway returned {err_msg}; using local fallback UPI link.",
            )
        except Exception as exc:
            return LiveCheckoutSession(
                order_id=order_id,
                live_intent_token="",
                transaction_ref=order_id,
                upi_deep_link=fallback_link,
                upi_qr_png_bytes=None,
                effective_amount_paise=amount_paise,
                synced_with_gateway=False,
                message=f"Gateway unreachable ({type(exc).__name__}); using local fallback UPI link.",
            )

        payment_obj = data.get("payment") or {}
        intent_token = str(data.get("live_intent_token") or "").strip()
        tx_ref = str(data.get("transaction_ref") or order_id).strip()
        deep_link = str(data.get("upi_deep_link") or "").strip() or fallback_link
        qr_bytes = decode_data_url_png(data.get("upi_qr_data_url"))
        gw_paise = int(payment_obj.get("amount_paise") or 0)
        final_paise = gw_paise if gw_paise > 0 else amount_paise

        return LiveCheckoutSession(
            order_id=order_id,
            live_intent_token=intent_token,
            transaction_ref=tx_ref,
            upi_deep_link=deep_link,
            upi_qr_png_bytes=qr_bytes,
            effective_amount_paise=final_paise,
            synced_with_gateway=bool(intent_token),
            message="Live SampattuPay checkout created. Scan the QR or pay via UPI app.",
        )

    def poll_live_status(self, live_intent_token: str) -> LiveStatusResult | None:
        if not self._settings.is_live_gateway_configured or not live_intent_token:
            return None

        api_key_enc = urllib.parse.quote(self._settings.sampattupay_api_key, safe="")
        intent_enc = urllib.parse.quote(live_intent_token, safe="")
        url = f"{self._settings.sampattupay_base_url}/api/embed/{api_key_enc}/live-status?intent={intent_enc}"

        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Cache-Control": "no-cache",
                "User-Agent": "SampattuPay-Telegram-Starter/1.0",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

        matched = bool(data.get("matched"))
        recon = str(data.get("reconciliation_status") or "PENDING").upper()
        expired = bool(data.get("expired"))

        if matched or recon == "SUCCESS":
            status = "PAID"
        elif expired or recon == "EXPIRED":
            status = "EXPIRED"
        elif recon == "CANCELLED":
            status = "FAILED"
        elif recon == "UNDER_REVIEW":
            status = "UNDER_REVIEW"
        else:
            status = "PENDING"

        return LiveStatusResult(
            status=status,
            utr=str(data.get("utr") or ""),
            reference_code=str(data.get("reference_code") or data.get("transaction_ref") or ""),
            matched_source=str(data.get("matched_source") or ""),
        )
