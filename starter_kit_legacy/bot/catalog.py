"""Telegram digital storefront catalog and exact integer paise pricing."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    slug: str
    name: str
    price_paise: int
    badge: str
    description: str
    delivery_type: str  # "vip_invite" | "digital_note"
    delivery_note: str


@dataclass(frozen=True)
class PromoRule:
    code: str
    kind: str  # "percent" | "flat"
    value: int  # percent (e.g. 10) or flat paise (e.g. 10000 = ₹100)
    min_order_paise: int
    label: str


@dataclass(frozen=True)
class PriceBreakdown:
    subtotal_paise: int
    discount_paise: int
    total_paise: int
    applied_promo: str


CATALOG: list[Product] = [
    Product(
        slug="live-upi-test-pass",
        name="₹1 Live UPI Test Pass",
        price_paise=100,
        badge="LIVE TEST",
        description="Verify real ₹1 UPI QR, AutoSync reconciliation, and instant Telegram fulfillment.",
        delivery_type="digital_note",
        delivery_note="Test pass unlocked! Your SampattuPay Telegram integration is working end-to-end.",
    ),
    Product(
        slug="vip-community-30d",
        name="VIP Builders Channel (30 Days)",
        price_paise=29900,
        badge="POPULAR",
        description="Private Telegram channel access with single-use auto-generated invite link.",
        delivery_type="vip_invite",
        delivery_note="Welcome to the VIP Builders Channel! Use your single-use invite link below.",
    ),
    Product(
        slug="upi-playbook-pdf",
        name="Zero-MDR UPI Growth Playbook",
        price_paise=49900,
        badge="DIGITAL",
        description="Complete PDF handbook + webhook checklists for Indian SaaS & indie makers.",
        delivery_type="digital_note",
        delivery_note="License Key: SP-PLAYBOOK-2026 — Download link unlocked in your member portal.",
    ),
    Product(
        slug="pro-all-access-pass",
        name="All-Access Annual Membership",
        price_paise=149900,
        badge="BEST VALUE",
        description="12 months of VIP channel access, templates, and priority community support.",
        delivery_type="vip_invite",
        delivery_note="Annual VIP pass activated! Your private invite link and perks are ready.",
    ),
]

PROMO_RULES: dict[str, PromoRule] = {
    "TELE10": PromoRule(
        code="TELE10",
        kind="percent",
        value=10,
        min_order_paise=10000,
        label="10% off orders ₹100+",
    ),
    "WELCOME100": PromoRule(
        code="WELCOME100",
        kind="flat",
        value=10000,
        min_order_paise=49900,
        label="₹100 off orders ₹499+",
    ),
}


def get_product(slug: str) -> Product | None:
    for item in CATALOG:
        if item.slug == slug:
            return item
    return None


def format_inr(paise: int) -> str:
    rupees = paise / 100.0
    if paise % 100 == 0:
        return f"₹{int(rupees):,}"
    return f"₹{rupees:,.2f}"


def calculate_price(product: Product, promo_code: str = "") -> PriceBreakdown:
    subtotal = product.price_paise
    clean_code = (promo_code or "").strip().upper()
    rule = PROMO_RULES.get(clean_code)
    discount = 0
    applied = ""

    if rule and subtotal >= rule.min_order_paise:
        if rule.kind == "percent":
            discount = (subtotal * rule.value) // 100
        else:
            discount = min(rule.value, max(0, subtotal - 100))
        applied = rule.code

    total = max(100, subtotal - discount)
    return PriceBreakdown(
        subtotal_paise=subtotal,
        discount_paise=discount,
        total_paise=total,
        applied_promo=applied,
    )
