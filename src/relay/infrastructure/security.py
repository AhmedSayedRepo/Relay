import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from relay.application.errors import AuthenticationFailed
from relay.application.ports import AccessToken
from relay.infrastructure.config import Settings

# "Remember me": a sliding 30-day session (renewed on every visit).
REMEMBER_LIFETIME = timedelta(days=30)


def password_fingerprint(password_hash: str) -> str:
    """Changes with the password: a token carrying it ends with the password."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


class Argon2Passwords:
    def __init__(self) -> None:
        # Argon2id; explicit cost keeps policy stable across library upgrades.
        self.hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
        self._dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))
        self._slots = asyncio.Semaphore(4)

    async def hash(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self.hasher.hash, password)

    async def verify(self, password: str, password_hash: str | None) -> bool:
        try:
            async with self._slots:
                valid = await asyncio.to_thread(
                    self.hasher.verify, password_hash or self._dummy_hash, password
                )
            return valid and password_hash is not None
        except (VerificationError, InvalidHashError):
            return False


class JwtTokens:
    def __init__(self, settings: Settings) -> None:
        self.secret = settings.jwt_secret.get_secret_value()
        self.algorithm = settings.jwt_algorithm
        self.issuer = settings.jwt_issuer
        self.audience = settings.jwt_audience
        self.lifetime = timedelta(minutes=settings.access_token_expire_minutes)
        self.session_lifetime = timedelta(hours=settings.session_idle_hours)

    def issue(
        self,
        user_id: UUID,
        password_hash: str | None = None,
        sid: UUID | None = None,
        started: datetime | None = None,
    ) -> AccessToken:
        """``sid`` ties the token to its sign-in, so signing out ends it and
        every renewal of it; ``started`` is when that chain of renewals began
        (renewing a token by itself stops after ``longest_session``)."""
        now = datetime.now(UTC)
        claims: dict[str, object] = {
            "sub": str(user_id),
            "iat": now,
            "nbf": now,
            "exp": now + self.lifetime,
            "iss": self.issuer,
            "aud": self.audience,
            "jti": str(uuid4()),
            "token_type": "access",
        }
        if password_hash is not None:
            # Only a token issued under the current password can be renewed.
            claims["pwd"] = password_fingerprint(password_hash)
        if sid is not None:
            claims["sid"] = str(sid)
            claims["sat"] = int((started or now).timestamp())
        token = jwt.encode(claims, self.secret, algorithm=self.algorithm)
        return AccessToken(token, int(self.lifetime.total_seconds()))

    def same_password(self, token: str, password_hash: str) -> bool:
        """Whether an access token was issued under this password."""
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["sub", "exp", "token_type", "pwd"]},
            )
        except jwt.InvalidTokenError:
            return False
        return claims.get("token_type") == "access" and secrets.compare_digest(
            str(claims["pwd"]), password_fingerprint(password_hash)
        )

    def older_password(self, token: str, password_hash: str) -> bool:
        """Whether a token carries the mark of a password other than this one
        (a token without the mark, such as a test's, is not judged here)."""
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
            )
        except jwt.InvalidTokenError:
            return True
        mark = claims.get("pwd")
        if mark is None:
            return False
        return not secrets.compare_digest(
            str(mark), password_fingerprint(password_hash)
        )

    def access_session(self, token: str) -> tuple[UUID, datetime] | None:
        """(sign-in id, when its renewals began) of a valid access token;
        None for a token without a sign-in (older ones, or not valid)."""
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["sub", "exp", "token_type", "sid", "sat"]},
            )
            if claims["token_type"] != "access":
                return None
            return UUID(str(claims["sid"])), datetime.fromtimestamp(
                int(claims["sat"]), UTC
            )
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
            return None

    @property
    def longest_session(self) -> timedelta:
        """No session cookie outlives this from its last renewal."""
        return max(REMEMBER_LIFETIME, self.session_lifetime)

    def issue_session(
        self,
        user_id: UUID,
        fingerprint: str,
        remember: bool = False,
        sid: UUID | None = None,
    ) -> str:
        """Long-lived portal session for the httpOnly cookie. ``fingerprint``
        changes with the password, so a new password ends old sessions;
        ``sid`` names the sign-in every renewal carries on, so signing out
        ends all its cookies."""
        now = datetime.now(UTC)
        return jwt.encode(
            {
                "sid": str(sid or uuid4()),
                "sub": str(user_id),
                "iat": now,
                "nbf": now,
                "exp": now + (REMEMBER_LIFETIME if remember else self.session_lifetime),
                "iss": self.issuer,
                "aud": self.audience,
                "jti": str(uuid4()),
                "token_type": "session",
                "pwd": fingerprint,
                "rem": remember,
            },
            self.secret,
            algorithm=self.algorithm,
        )

    def session_subject(self, token: str) -> tuple[UUID, str, bool]:
        user_id, fingerprint, remember, _ = self.session_claims(token)
        return user_id, fingerprint, remember

    def session_claims(self, token: str) -> tuple[UUID, str, bool, UUID]:
        """(user, password fingerprint, remember me, sign-in id). A cookie
        from before sign-in ids takes its own token id as one."""
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["sub", "exp", "token_type", "pwd", "jti"]},
            )
            if claims["token_type"] != "session":
                raise ValueError("Wrong token type")
            return (
                UUID(claims["sub"]),
                str(claims["pwd"]),
                claims.get("rem") is True,
                UUID(str(claims.get("sid") or claims["jti"])),
            )
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
            raise AuthenticationFailed("Session expired.") from None

    def subject(self, token: str) -> UUID:
        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": [
                        "sub",
                        "iat",
                        "nbf",
                        "exp",
                        "iss",
                        "aud",
                        "jti",
                        "token_type",
                    ]
                },
            )
            if claims["token_type"] != "access":
                raise ValueError("Wrong token type")
            return UUID(claims["sub"])
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
            raise AuthenticationFailed("Invalid or expired access token.") from None
