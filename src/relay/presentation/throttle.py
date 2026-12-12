"""Slows password guessing on sign-in. Kept in memory: Relay runs one backend
process, and a restart only resets the counters.

A browser trusted for the account (``trusted_device``) is counted on its own
key: behind a proxy everyone shares an address, and strangers' failures must
not lock the team out. Failures from all trusted browsers of one account also
share one backstop, so many old cookies (kept after a password change, say)
do not add up to more guesses than the per-email limit."""

import time
from collections import deque

WINDOW_SECONDS = 15 * 60
# Failed sign-ins allowed per window before further tries are refused.
PER_EMAIL_AND_CLIENT = 5
PER_CLIENT = 30
PER_EMAIL = 50  # backstop against guessing one account from many addresses
PER_TRUSTED_DEVICE = 5
PER_EMAIL_TRUSTED = 50  # all trusted browsers of one account together
# Signed-in people re-typing their password to change it.
PER_ACCOUNT_PASSWORD_CHECK = 5
LIMITS = {
    "pair": PER_EMAIL_AND_CLIENT,
    "client": PER_CLIENT,
    "email": PER_EMAIL,
    "device": PER_TRUSTED_DEVICE,
    "trusted": PER_EMAIL_TRUSTED,
    "account": PER_ACCOUNT_PASSWORD_CHECK,
}
MAX_KEYS = 10_000


class LoginThrottle:
    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = {}

    def _keys(
        self, email: str, client: str, device: str | None = None
    ) -> list[tuple[str, int]]:
        email = email.strip().lower()[:254]
        if device is not None:
            return [
                (f"device:{device[:64]}:{email}", PER_TRUSTED_DEVICE),
                (f"trusted:{email}", PER_EMAIL_TRUSTED),
            ]
        return [
            (f"pair:{client}:{email}", PER_EMAIL_AND_CLIENT),
            (f"client:{client}", PER_CLIENT),
            (f"email:{email}", PER_EMAIL),
        ]

    def _recent(self, key: str, now: float) -> int:
        times = self._failures.get(key)
        if times is None:
            return 0
        while times and now - times[0] > WINDOW_SECONDS:
            times.popleft()
        if not times:
            del self._failures[key]
            return 0
        return len(times)

    def retry_after(self, email: str, client: str, device: str | None = None) -> int:
        """Seconds to wait before another try, or 0 when one is allowed."""
        return self._wait(self._keys(email, client, device))

    def _wait(self, keys: list[tuple[str, int]]) -> int:
        now = time.monotonic()
        wait = 0.0
        for key, limit in keys:
            if self._recent(key, now) >= limit:
                oldest = self._failures[key][0]
                wait = max(wait, WINDOW_SECONDS - (now - oldest))
        return int(wait) + 1 if wait > 0 else 0

    def failed(self, email: str, client: str, device: str | None = None) -> None:
        now = time.monotonic()
        keys = self._keys(email, client, device)
        if len(self._failures) + len(keys) > MAX_KEYS:
            self._make_room(len(keys), now)
        for key, _ in keys:
            self._failures.setdefault(key, deque()).append(now)

    def _make_room(self, needed: int, now: float) -> None:
        """Under a flood the table never grows past MAX_KEYS, and a flood of
        new keys never wipes a blocked one: the oldest keys still under their
        limit go first (the table keeps insertion order)."""
        for key in list(self._failures):
            self._recent(key, now)
        excess = len(self._failures) + needed - MAX_KEYS
        for key in list(self._failures):
            if excess <= 0:
                return
            if len(self._failures[key]) < LIMITS[key.split(":", 1)[0]]:
                del self._failures[key]
                excess -= 1
        for key in list(self._failures)[: max(excess, 0)]:
            del self._failures[key]  # all blocked: the oldest go

    def succeeded(self, email: str, client: str, device: str | None = None) -> None:
        self._failures.pop(self._keys(email, client, device)[0][0], None)

    def password_check_wait(self, account: str) -> int:
        """Seconds before a signed-in person may try their current password
        again (changing it), or 0."""
        return self._wait([(f"account:{account}", PER_ACCOUNT_PASSWORD_CHECK)])

    def password_check_failed(self, account: str) -> None:
        now = time.monotonic()
        if len(self._failures) + 1 > MAX_KEYS:
            self._make_room(1, now)
        self._failures.setdefault(f"account:{account}", deque()).append(now)
