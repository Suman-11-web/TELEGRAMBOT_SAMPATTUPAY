"""Logging filter that redacts Telegram bot tokens, SampattuPay secrets, and bearer JWTs."""

from __future__ import annotations

import logging
import re

SECRET_PATTERNS = [
    (re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{25,}\b"), "[REDACTED_TELEGRAM_TOKEN]"),
    (re.compile(r"\b(sp_live|sp_test|pk_live|sk_live|pk_test|sk_test|whsec)_[A-Za-z0-9_-]{6,}\b"), "[REDACTED_SAMPATTUPAY_SECRET]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}", re.IGNORECASE), "Bearer [REDACTED_JWT]"),
]


class SecretRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            msg = record.msg
            for pattern, replacement in SECRET_PATTERNS:
                msg = pattern.sub(replacement, msg)
            record.msg = msg
        if record.args:
            redacted_args = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                if isinstance(arg, str):
                    val = arg
                    for pattern, replacement in SECRET_PATTERNS:
                        val = pattern.sub(replacement, val)
                    redacted_args.append(val)
                else:
                    redacted_args.append(arg)
            record.args = tuple(redacted_args)
        return True
