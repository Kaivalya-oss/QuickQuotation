"""Rules for a new password: length, not trivially guessable, and not in a known breach (docs/SECURITY.md).

The breach check uses the Pwned Passwords range API: only the first 5 characters of the password's SHA-1 hash are
sent, and the matching happens here, so neither the password nor its hash leaves the server. If the service can't
be reached the password is accepted and a warning is logged: an outage there mustn't stop people joining.
"""
import hashlib
import logging

import httpx

from qq.errors import AppError
from qq.settings import get_settings

log = logging.getLogger("qq.passwords")

MIN_PASSWORD_LENGTH = 12
RANGE_URL = "https://api.pwnedpasswords.com/range/"
_COMMON = {"password1234", "123456789012", "qwertyuiop12", "passwordpassword", "quickquotation", "welcome12345"}


async def _range(prefix: str) -> str:
    async with httpx.AsyncClient(timeout=3.0) as client:
        r = await client.get(RANGE_URL + prefix, headers={"Add-Padding": "true"})
        r.raise_for_status()
        return r.text


async def times_breached(password: str) -> int:
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    for line in (await _range(digest[:5])).splitlines():
        suffix, _, count = line.partition(":")
        if suffix.strip() == digest[5:]:
            return int(count)  # padding entries have a count of 0
    return 0


async def check_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AppError("WEAK_PASSWORD", f"Use at least {MIN_PASSWORD_LENGTH} characters.", 422)
    if password.lower() in _COMMON or len(set(password)) < 4:
        raise AppError("WEAK_PASSWORD", "That password is too easy to guess. Choose another.", 422)
    if get_settings().breached_password_check == "off":
        return
    try:
        found = await times_breached(password)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Breached-password check unavailable (%s); accepted without it", type(exc).__name__)
        return
    if found:
        raise AppError("WEAK_PASSWORD", "That password has appeared in a data breach, so it isn't safe to use. "
                                        "Choose another.", 422)
