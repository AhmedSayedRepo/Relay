"""A browser that signed in before is trusted for its own sign-ins.

Behind a proxy (the Vercel portal) every person reaches Relay from the same
few addresses, so counting failed sign-ins per address would let anyone lock
the whole team out. After a successful sign-in the browser keeps a signed,
httpOnly cookie naming the accounts it signed into. A sign-in that carries it
for its account is counted on that browser alone: other people's failures do
not block it, and someone without the cookie is still throttled as before.
"""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import jwt
from fastapi import Request, Response

from relay.infrastructure.config import Settings

COOKIE = "relay_device"
LIFETIME = timedelta(days=180)
MAX_ACCOUNTS = 8  # a shared shop computer: several people sign in on it
TOKEN_TYPE = "device_trust"


def _key(settings: Settings) -> bytes:
    master = settings.jwt_secret.get_secret_value().encode()
    return hmac.digest(master, b"relay/portal/trusted-device/v1", "sha256")


def _account(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:16]


def _read(request: Request) -> tuple[str, list[str]] | None:
    value = request.cookies.get(COOKIE, "")
    if not value or len(value) > 4096:
        return None
    settings = cast(Settings, request.app.state.settings)
    try:
        claims = jwt.decode(
            value,
            _key(settings),
            algorithms=["HS256"],
            audience=TOKEN_TYPE,
            options={"require": ["exp", "jti", "aud", "acc"]},
        )
        accounts = claims["acc"]
        if not isinstance(accounts, list):
            return None
        return str(claims["jti"]), [str(item) for item in accounts][:MAX_ACCOUNTS]
    except (jwt.InvalidTokenError, TypeError, ValueError):
        return None


def trusted_device(request: Request, email: str) -> str | None:
    """The browser's id when it signed into this account before, else None."""
    found = _read(request)
    if found is None:
        return None
    device, accounts = found
    return device if _account(email) in accounts else None


def remember_device(request: Request, response: Response, email: str) -> None:
    """After a successful sign-in: trust this browser for this account too."""
    found = _read(request)
    device, accounts = found if found else (str(uuid4()), [])
    account = _account(email)
    accounts = [account] + [item for item in accounts if item != account]
    settings = cast(Settings, request.app.state.settings)
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "jti": device,
            "aud": TOKEN_TYPE,
            "iat": now,
            "exp": now + LIFETIME,
            "acc": accounts[:MAX_ACCOUNTS],
        },
        _key(settings),
        algorithm="HS256",
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(LIFETIME.total_seconds()),
        httponly=True,
        secure=settings.app_env == "production",
        samesite="strict",
        path="/api/v1/auth",
    )
