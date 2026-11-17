from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import HTTPException, status

DISPOSABLE_EMAIL_DOMAINS = frozenset({
    "mailinator.com",
    "guerrillamail.com",
    "guerrillamail.org",
    "10minutemail.com",
    "temp-mail.org",
    "tempmail.com",
    "throwawaymail.com",
    "yopmail.com",
    "trashmail.com",
    "sharklasers.com",
    "getnada.com",
    "dispostable.com",
    "maildrop.cc",
    "fakeinbox.com",
    "burnermail.io",
})

_EMAIL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


def hmac_sha256_hex(value: str, pepper: str) -> str:
    return hmac.new(
        pepper.encode("utf-8"),
        value.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def canonicalize_email(raw_email: str) -> tuple[str, str]:
    """Return (canonical_email, domain) or raise HTTP 422 on invalid/disposable email."""
    cleaned = raw_email.strip().lower()
    if not cleaned or "@" not in cleaned or not _EMAIL_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_EMAIL", "message": "Enter a valid work or personal email address."},
        )
    local, domain = cleaned.split("@", 1)
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "DISPOSABLE_EMAIL_BLOCKED",
                "message": "Disposable email domains are not eligible. Please use a permanent email address.",
            },
        )
    if "+" in local:
        local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        domain = "gmail.com"
        local = local.replace(".", "")
    canonical = f"{local}@{domain}"
    return canonical, domain


def normalize_e164_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D+", "", raw_phone or "")
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    if 10 <= len(digits) <= 15 and (raw_phone or "").strip().startswith("+"):
        return f"+{digits}"
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"code": "INVALID_PHONE", "message": "Enter a valid 10-digit US or E.164 mobile phone number."},
    )


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "WEAK_PASSWORD", "message": "Password must be at least 8 characters."},
        )
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_b64, dk_b64 = stored_hash.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_referral_code(seed_text: str = "") -> str:
    entropy = secrets.token_hex(3).upper()
    prefix = re.sub(r"[^A-Z0-9]", "", seed_text.upper())[:2] or "VK"
    return f"VK-{prefix}{entropy}"


def create_access_token(user_id: str, trust_level: str, jwt_secret: str, ttl_seconds: int) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user_id,
        "trust_level": trust_level,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    return jwt.encode(payload, jwt_secret, algorithm="HS256")


def decode_access_token(token: str, jwt_secret: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Session expired or invalid. Sign in again."},
        ) from exc


def compute_risk_score(
    *,
    is_gmail_plus_or_dot_alias: bool,
    device_conflict: bool,
    phone_risk_flag: bool,
) -> int:
    score = 0
    if is_gmail_plus_or_dot_alias:
        score += 15
    if device_conflict:
        score += 35
    if phone_risk_flag:
        score += 25
    return score
