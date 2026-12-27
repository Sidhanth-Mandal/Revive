"""Secrets at rest, stable hashes, and a log filter that masks PII."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(("fernet:" + get_settings().app_secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""


def keyed_hash(value: str, purpose: str = "phone") -> str:
    secret = (purpose + ":" + get_settings().app_secret).encode()
    return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()


def tenant_id_for_key(api_key: str) -> str:
    return "t_" + hashlib.sha256(api_key.encode()).hexdigest()[:12]


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return f"{digits[:2]}XXXXXX{digits[-2:]}" if len(digits) >= 6 else "XXXX"


_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
_KEY_RE = re.compile(r"tms_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9_\-]{8,}")
_PIN_RE = re.compile(r"(?<!\d)\d{6}(?!\d)")


def scrub(text: str) -> str:
    text = _KEY_RE.sub("[SECRET]", text)
    text = _PHONE_RE.sub("[PHONE]", text)
    return _PIN_RE.sub("[PIN]", text)


class PiiLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - glue
        if isinstance(record.msg, str):
            record.msg = scrub(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(scrub(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: scrub(v) if isinstance(v, str) else v for k, v in record.args.items()}
        return True


def install_log_filter() -> None:
    f = PiiLogFilter()
    root = logging.getLogger()
    for h in root.handlers:
        h.addFilter(f)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "revive"):
        lg = logging.getLogger(name)
        lg.addFilter(f)
        for h in lg.handlers:
            h.addFilter(f)
