# Independent Deployment Guide — PayLoom-Store

PayLoom-Store is architected to deploy completely independently of SampattuPay (separate server, separate database, separate environment variables, and separate domain).

## 1. Required Production Environment Variables

Set these on your hosting platform (never commit `.env` to Git):

- `DJANGO_DEBUG=false`
- `DJANGO_SECRET_KEY=<64-char random secret>`
- `PAYLOOM_STORE_ENCRYPTION_KEY=<Fernet key from cryptography.fernet.Fernet.generate_key()>`
- `DJANGO_ALLOWED_HOSTS=<your-payloom-store-domain>`
- `PUBLIC_BASE_URL=https://<your-payloom-store-domain>` (required for Telegram webhooks & product photo URLs)
- `DATABASE_URL=postgres://<user>:<password>@<host>:5432/<db_name>`
- `CORS_ALLOWED_ORIGINS=https://<your-dashboard-domain>`
- `SAMPATTUPAY_DEFAULT_BASE_URL=https://payloom.pythonanywhere.com`

## 2. Backend Deployment (Gunicorn + WhiteNoise)

```bash
cd backend
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
gunicorn payloom_store.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 60
```

## 3. Frontend Deployment

```bash
cd frontend
npm ci
npm run build
```

Serve `frontend/dist/` via Vercel, Netlify, Cloudflare Pages, or Nginx with SPA fallback (`try_files $uri /index.html;`) and proxy `/api/*` and `/media/*` to the Django backend.

## 4. Connecting SampattuPay & Telegram Webhooks

1. In the PayLoom-Store Merchant Dashboard → **Settings**, enter your SampattuPay API Key and Webhook Secret and copy your unique **PayLoom-Store Webhook URL** (`/api/payments/sampattupay/webhook/<webhook_uid>`).
2. Paste that URL into your merchant webhook settings inside SampattuPay.
3. In **Telegram Bot**, paste your `@BotFather` token and click **Validate & Connect Bot**. PayLoom-Store automatically calls Telegram's `setWebhook` with a per-bot `secret_token`.
