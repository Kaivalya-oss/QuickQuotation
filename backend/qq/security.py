"""Passwords, opaque tokens, JWTs and TOTP."""
import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from qq.errors import AppError, unauthorized
from qq.settings import get_settings

# Production parameters (docs/SECURITY.md). Tests set QQ_FAST_PASSWORD_HASHING=1 for speed only.
if os.environ.get("QQ_FAST_PASSWORD_HASHING") == "1" and os.environ.get("APP_ENV") == "test":
    _hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)
else:
    _hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
_DUMMY_HASH = _hasher.hash("qq-timing-equaliser")

MIN_PASSWORD_LENGTH = 12
# A small local deny-list. A breached-password lookup service can be plugged into check_password_policy.
_COMMON = {"password1234", "123456789012", "qwertyuiop12", "passwordpassword", "quickquotation", "welcome12345"}


# A page reload can cut off a refresh after the server rotated the token but before the browser stored the new one,
# so the reloaded page presents the token just replaced. Within this window that is accepted (and rotated again);
# any later or older re-presentation is treated as theft and ends the session.
REFRESH_GRACE = timedelta(seconds=30)


def now() -> datetime:
    return datetime.now(timezone.utc)


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AppError("WEAK_PASSWORD", f"Use at least {MIN_PASSWORD_LENGTH} characters.", 422)
    if password.lower() in _COMMON or len(set(password)) < 4:
        raise AppError("WEAK_PASSWORD", "That password is too easy to guess. Choose another.", 422)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant work whether or not the account exists."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token(prefix: str = "") -> str:
    """256-bit random token."""
    return prefix + secrets.token_urlsafe(32)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---------- JWTs ----------

SHOWROOM_AUDIENCE = "qq-showroom"
ADMIN_AUDIENCE = "qq-admin"
ADMIN_MFA_AUDIENCE = "qq-admin-mfa"


def _key(audience: str) -> str:
    s = get_settings()
    return (s.showroom_jwt_key if audience == SHOWROOM_AUDIENCE else s.admin_jwt_key).get_secret_value()


def issue_jwt(audience: str, claims: dict, ttl_seconds: int) -> str:
    issued = now()
    payload = {**claims, "aud": audience, "iat": issued, "exp": issued + timedelta(seconds=ttl_seconds),
               "jti": uuid.uuid4().hex}
    return jwt.encode(payload, _key(audience), algorithm="HS256")


def read_jwt(token: str, audience: str) -> dict:
    try:
        return jwt.decode(token, _key(audience), algorithms=["HS256"], audience=audience,
                          options={"require": ["exp", "iat", "aud", "sub"]})
    except jwt.ExpiredSignatureError:
        raise unauthorized("Your session has expired. Please sign in again.", "TOKEN_EXPIRED")
    except jwt.PyJWTError:
        raise unauthorized()


# ---------- TOTP (RFC 6238, 30 s steps, one step of drift either way) ----------

def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="QuickQuotation Admin")


def totp_match_step(secret: str, code: str, last_used_step: int | None) -> int | None:
    """The time step the code matches, or None. A step at or before last_used_step is refused (no replay)."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    current = int(now().timestamp()) // 30
    for step in (current - 1, current, current + 1):
        if secrets.compare_digest(totp.generate_otp(step), code):
            if last_used_step is not None and step <= last_used_step:
                return None
            return step
    return None


def new_recovery_codes(count: int = 10) -> list[str]:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(2)) for _ in range(count)]


def normalise_recovery_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())
