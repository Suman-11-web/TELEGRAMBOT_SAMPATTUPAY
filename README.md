# PayLoom-Store — Multi-Merchant Telegram Commerce Platform

**PayLoom-Store** is an independent, multi-merchant Telegram Commerce platform powered by **SampattuPay v6.0 / Engine v5.0 / Universal UPI AutoSync v1.5**.

Multiple merchants can register their own store, connect their own Telegram bot via `@BotFather`, manage catalogues (4–8 images per product, categories, variants, stock, coupons, pincode shipping rules), accept verified UPI payments through SampattuPay's existing payment infrastructure, and track fulfilment from a 15-section Merchant Dashboard.

## Architecture & Project Isolation

- **Independent Backend**: Django 5.2 + Django REST Framework in `backend/` with its own database (`payloom_store.sqlite3` locally, PostgreSQL via `DATABASE_URL` in production).
- **Independent Frontend**: React 18 + Vite 6 Merchant Dashboard in `frontend/` (15 sections).
- **Strict Tenant Isolation**: Every domain model (`Category`, `Product`, `TelegramBot`, `TelegramCustomer`, `Cart`, `Coupon`, `ShippingRule`, `Order`, `NotificationLog`, `SupportEnquiry`, `AuditLog`) is scoped by `merchant_id`, enforced in every query and API view.
- **Zero Duplication of SampattuPay**: PayLoom-Store integrates strictly over HTTPS via SampattuPay's existing server-locked `POST /api/checkout/sessions` (or `GET /api/embed/<api_key>`) and verifies outbound signed webhooks (`X-PayLoom-Signature-V2` + replay timestamp window).

## Directory Structure

```text
/Users/suman/PayLoom-Store/
├── .env.example
├── .gitignore
├── README.md
├── docs/
│   ├── DEPLOYMENT.md
│   └── DATABASE_BACKUP_RECOVERY.md
├── backend/
│   ├── manage.py
│   ├── requirements.txt
│   ├── payloom_store/       # Settings, URLs, WSGI/ASGI
│   ├── core/                # Fernet encryption, validators, secret-redacting log filter
│   ├── accounts/            # Merchant, MerchantUser (RBAC), JWT auth, AuditLog
│   ├── telegram_bots/       # Multi-merchant TelegramBot, Bot API client, webhook receiver
│   ├── catalog/             # Category, Product, ProductImage (4-8), ProductVariant
│   ├── commerce/            # TelegramCustomer, Address, Cart, Coupon, ShippingRule, Bot Engine
│   ├── orders/              # Order, SampattuPay client & webhook verifier, Notifications, Analytics
│   └── tests/               # Automated E2E test suite (mocked Telegram & SampattuPay HTTP)
├── frontend/
│   ├── package.json
│   ├── vite.config.js
│   └── src/                 # 15-section responsive React Merchant Dashboard
└── starter_kit_legacy/      # Archived single-merchant starter kit
```

## Quick Local Startup

### 1. Backend
```bash
cd /Users/suman/PayLoom-Store/backend
cp ../.env.example ../.env
# Generate a Fernet key and set PAYLOOM_STORE_ENCRYPTION_KEY & DJANGO_SECRET_KEY in ../.env
./.venv/bin/python3.12 manage.py migrate
./.venv/bin/python3.12 manage.py runserver 127.0.0.1:8000
```

### 2. Frontend
```bash
cd /Users/suman/PayLoom-Store/frontend
npm install
npm run dev
```

### 3. Run Automated Tests
```bash
cd /Users/suman/PayLoom-Store/backend
./.venv/bin/python3.12 manage.py test tests -v 2
```

## Key API Endpoints

| Domain | Endpoints |
| :--- | :--- |
| **Auth & Profile** | `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/auth/verify-email`, `GET/PATCH /api/merchant/profile`, `POST /api/merchant/logo`, `GET/PATCH /api/merchant/sampattupay-config`, `GET/PATCH /api/merchant/notifications`, `GET/PATCH /api/merchant/bot-config`, `GET /api/merchant/audit-logs`, `GET/POST /api/merchant/team` |
| **Telegram Bots** | `GET /api/telegram/bot`, `POST /api/telegram/bot/connect`, `POST /api/telegram/bot/reconnect`, `POST /api/telegram/bot/disconnect`, `GET /api/telegram/bot/health`, `POST /api/telegram/webhook/<bot_uid>` |
| **Catalogue** | `GET/POST /api/categories`, `GET/PATCH/DELETE /api/categories/<id>`, `GET/POST /api/products`, `GET/PATCH/DELETE /api/products/<id>`, `POST /api/products/<id>/images`, `DELETE /api/products/<id>/images/<img_id>`, `GET/POST /api/products/<id>/variants`, `PATCH/DELETE /api/products/<id>/variants/<var_id>` |
| **Commerce** | `GET/POST /api/coupons`, `GET/PATCH/DELETE /api/coupons/<id>`, `GET/POST /api/shipping-rules`, `GET/PATCH/DELETE /api/shipping-rules/<id>`, `GET /api/customers` |
| **Orders & Payments** | `GET /api/orders`, `GET /api/orders/<id>`, `PATCH /api/orders/<id>/fulfilment`, `POST /api/orders/<id>/sync-payment`, `POST /api/payments/sampattupay/webhook/<webhook_uid>`, `GET /api/notifications`, `GET /api/support/enquiries`, `POST /api/support/enquiries/<id>/reply`, `GET /api/analytics/overview` |

## Security Highlights
- **Encryption at Rest**: Telegram bot tokens, SampattuPay API keys, and SampattuPay webhook secrets are encrypted using Fernet (`enc:v1:...`) via `PAYLOOM_STORE_ENCRYPTION_KEY` and never returned in API responses or bundled into frontend JS.
- **Webhook Authenticity**: Telegram webhooks enforce `X-Telegram-Bot-Api-Secret-Token` via `hmac.compare_digest`. SampattuPay webhooks enforce `X-PayLoom-Signature-V2` + timestamp replay window, verify merchant ownership, exact `amount_paise`, and `currency`, and deduplicate on `(merchant, event_id)`.
- **Log Redaction**: `core.logging_filters.SecretRedactionFilter` automatically strips Telegram tokens, SampattuPay keys/secrets, and Bearer JWTs from application logs.
