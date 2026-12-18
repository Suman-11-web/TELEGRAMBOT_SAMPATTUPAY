# Database Backup & Recovery — PayLoom-Store

PayLoom-Store maintains its own independent relational database. Never point PayLoom-Store backups or migrations at SampattuPay's database.

## 1. Encryption Key Escrow (Critical)

All Telegram bot tokens and SampattuPay credentials stored in the database are encrypted with `PAYLOOM_STORE_ENCRYPTION_KEY`.
- Store a copy of `PAYLOOM_STORE_ENCRYPTION_KEY` in a secure secret manager (AWS Secrets Manager, 1Password, or Vault) **separate from database backups**.
- Without this key, restored encrypted credentials cannot be decrypted and merchants would need to re-enter their tokens.

## 2. Automated PostgreSQL Backups (Production)

Run daily compressed backups via cron or managed DB snapshots:

```bash
pg_dump "$DATABASE_URL" --format=custom --no-owner --no-acl \
  --file="payloom_store_$(date +%Y%m%d_%H%M%S).dump"
```

Retain at least 14 daily backups and 4 weekly backups in encrypted object storage (S3/R2/GCS).

## 3. SQLite Backup (Local / Staging)

Use SQLite's online backup API (never copy a live `.sqlite3` file with `cp` while writes are active):

```bash
sqlite3 backend/payloom_store.sqlite3 ".backup 'backups/payloom_store_$(date +%Y%m%d).sqlite3'"
```

## 4. Recovery Procedure

1. Provision a clean PostgreSQL database and restore:
   ```bash
   pg_restore --clean --if-exists --no-owner --no-acl -d "$DATABASE_URL" payloom_store_YYYYMMDD_HHMMSS.dump
   ```
2. Verify `PAYLOOM_STORE_ENCRYPTION_KEY` matches the key active when the backup was created.
3. Run `python manage.py check` and `python manage.py migrate --check`.
4. Verify merchant Telegram bot webhook health via `GET /api/telegram/bot/health` and click **Reconnect** if the domain changed.
