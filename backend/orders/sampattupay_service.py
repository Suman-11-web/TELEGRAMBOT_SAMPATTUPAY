"""SampattuPay v6.0 / Engine v5.0 / Universal UPI AutoSync v1.5 integration client & verifier."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

from accounts.models import Merchant


class SampattuPayError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class SampattuPayClient:
    """Thin HTTP client for SampattuPay's existing public APIs (never duplicates payment engine)."""

    def __init__(self, merchant: Merchant, timeout: int = 15):
        self.merchant = merchant
        self.base_url = (merchant.sampattupay_base_url or settings.SAMPATTUPAY_DEFAULT_BASE_URL).rstrip("/")
        self.api_key = merchant.get_sampattupay_api_key()
        self.secret = merchant.get_sampattupay_webhook_secret()
        self.timeout = timeout

    def _require_credentials(self) -> None:
        if not self.api_key or not self.secret:
            raise SampattuPayError(
                "SampattuPay API key and webhook secret must be configured in Settings.",
                status_code=400,
            )

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        extra_headers: dict | None = None,
    ) -> dict:
        self._require_credentials()
        url = f"{self.base_url}{path}"
        headers = {
            "X-SampattuPay-Api-Key": self.api_key,
            "X-SampattuPay-Secret": self.secret,
            "Accept": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)

        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8")
                parsed = json.loads(err_body)
                msg = parsed.get("error") or parsed.get("detail") or err_body[:200]
            except Exception:
                msg = err_body[:200] or f"HTTP {exc.code}"
            raise SampattuPayError(f"SampattuPay API error ({exc.code}): {msg}", status_code=exc.code) from exc
        except urllib.error.URLError as exc:
            raise SampattuPayError(f"Could not reach SampattuPay server: {exc.reason}", status_code=503) from exc

    def create_checkout_session(self, order) -> dict:
        """Calls SampattuPay POST /api/checkout/sessions (server-locked amount & currency)."""
        addr = order.shipping_address_snapshot or {}
        payload = {
            "merchant_order_id": order.order_number,
            "amount_paise": order.total_paise,
            "currency": order.currency or "INR",
            "idempotency_key": f"pls-{order.merchant_id}-{order.order_number}",
            "title": f"{self.merchant.store_name} — Order {order.order_number}",
            "description": f"Telegram Store order {order.order_number}",
            "customer_name": addr.get("full_name") or order.customer.full_name or "Telegram Customer",
            "customer_email": order.customer.email or "",
            "customer_phone": addr.get("phone") or order.customer.phone or "",
            "expires_in_minutes": 30,
            "metadata": {
                "source": "payloom_store_telegram",
                "payloom_store_merchant_id": str(self.merchant.id),
                "payloom_store_order_id": str(order.id),
                "order_number": order.order_number,
            },
        }
        res = self._request_json(
            "POST",
            "/api/checkout/sessions",
            payload=payload,
            extra_headers={"Idempotency-Key": payload["idempotency_key"]},
        )
        session = res.get("session") or {}
        checkout_url = res.get("checkout_url") or ""
        status_url = res.get("status_url") or ""
        if checkout_url and checkout_url.startswith("/"):
            checkout_url = f"{self.base_url}{checkout_url}"
        if status_url and status_url.startswith("/"):
            status_url = f"{self.base_url}{status_url}"

        return {
            "session_token": session.get("session_token", ""),
            "status_token": session.get("status_token", ""),
            "transaction_ref": session.get("transaction_ref", ""),
            "checkout_url": checkout_url,
            "status_url": status_url,
            "expires_at": session.get("expires_at"),
            "status": session.get("status", "pending"),
            "raw": res,
        }

    def create_embed_session(self, order) -> dict:
        """Calls SampattuPay GET /api/embed/<api_key> with HMAC signature."""
        self._require_credentials()
        amount_inr = f"{order.total_paise / 100.0:.2f}"
        exp = str(int(time.time()) + 1800)
        sig_payload = f"{order.order_number}|{amount_inr}|{order.currency or 'INR'}|{exp}"
        sig = hmac.new(self.secret.encode("utf-8"), sig_payload.encode("utf-8"), hashlib.sha256).hexdigest()

        params = urllib.parse.urlencode(
            {
                "amount": amount_inr,
                "order_id": order.order_number,
                "title": f"{self.merchant.store_name} — {order.order_number}",
                "customer_name": (order.shipping_address_snapshot or {}).get("full_name", ""),
                "signature": sig,
                "sig_expires": exp,
            }
        )
        res = self._request_json("GET", f"/api/embed/{urllib.parse.quote(self.api_key)}?{params}")
        payment_meta = res.get("payment") or {}
        try:
            payable_amount_paise = int(payment_meta.get("amount_paise") or order.total_paise)
        except (TypeError, ValueError):
            payable_amount_paise = order.total_paise
        unique_paise_applied = bool(payment_meta.get("unique_paise_applied"))
        hosted_checkout_url = (
            f"{self.base_url}/pay/{urllib.parse.quote(self.api_key)}"
            f"?amount={urllib.parse.quote(amount_inr)}&order_id={urllib.parse.quote(order.order_number)}"
        )
        return {
            "session_token": res.get("live_intent_token", ""),
            "status_token": "",
            "transaction_ref": res.get("transaction_ref", ""),
            "checkout_url": hosted_checkout_url,
            "upi_deep_link": res.get("upi_deep_link", ""),
            "upi_qr_data_url": res.get("upi_qr_data_url", ""),
            "payable_amount_paise": payable_amount_paise,
            "unique_paise_applied": unique_paise_applied,
            "status_url": "",
            "expires_at": res.get("expires_at"),
            "status": "pending",
            "raw": res,
        }

    def get_checkout_session(self, session_token: str) -> dict:
        return self._request_json("GET", f"/api/checkout/sessions/{urllib.parse.quote(session_token)}")

    def recheck_checkout_session(self, session_token: str) -> dict:
        return self._request_json("POST", f"/api/checkout/sessions/{urllib.parse.quote(session_token)}/recheck", payload={})

    def check_embed_live_status(self, live_intent_token: str) -> dict:
        self._require_credentials()
        qs = urllib.parse.urlencode({"intent": live_intent_token})
        return self._request_json("GET", f"/api/embed/{urllib.parse.quote(self.api_key)}/live-status?{qs}")

    def verify_embed_utr_tail(self, live_intent_token: str, proof: str) -> dict:
        """Calls SampattuPay POST /api/embed/<api_key>/verify-utr-tail to unlock a pending UPI credit."""
        self._require_credentials()
        return self._request_json(
            "POST",
            f"/api/embed/{urllib.parse.quote(self.api_key)}/verify-utr-tail",
            payload={
                "intent_token": live_intent_token,
                "proof": proof.strip(),
            },
        )


def verify_sampattupay_webhook_signature(
    secret: str,
    raw_body_bytes: bytes,
    signature_v2: str = "",
    timestamp_str: str = "",
    signature_v1: str = "",
    tolerance_seconds: int | None = None,
) -> tuple[bool, str]:
    """
    Verifies SampattuPay outbound webhooks:
      - Primary: X-PayLoom-Signature-V2 = HMAC-SHA256(secret, f"{timestamp}.{raw_body}")
      - Fallback: X-PayLoom-Signature = HMAC-SHA256(secret, raw_body)
    """
    if not secret:
        return False, "Merchant SampattuPay webhook secret is not configured."

    raw_text = raw_body_bytes.decode("utf-8", errors="replace")
    tol = (
        tolerance_seconds
        if tolerance_seconds is not None
        else getattr(settings, "WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS", 300)
    )

    if signature_v2:
        if not timestamp_str:
            return False, "Missing X-PayLoom-Timestamp header for V2 signature."
        try:
            ts_int = int(timestamp_str)
        except ValueError:
            return False, "Invalid X-PayLoom-Timestamp header."
        if abs(int(time.time()) - ts_int) > tol:
            return False, "Webhook timestamp outside replay tolerance window."

        signed_payload = f"{timestamp_str}.{raw_text}".encode("utf-8")
        expected_v2 = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_v2, signature_v2.strip().lower()):
            return True, ""
        return False, "Invalid X-PayLoom-Signature-V2."

    if signature_v1:
        expected_v1 = hmac.new(secret.encode("utf-8"), raw_body_bytes, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_v1, signature_v1.strip().lower()):
            return True, ""
        return False, "Invalid X-PayLoom-Signature."

    return False, "Missing SampattuPay webhook signature header."
