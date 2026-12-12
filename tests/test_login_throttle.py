"""Sign-in slows down password guessing."""

from typing import Any

from relay.presentation.throttle import PER_EMAIL_AND_CLIENT, LoginThrottle

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD


async def test_repeated_wrong_passwords_are_refused(client: Any, admin: Any) -> None:
    url = "/api/v1/auth/login"
    wrong = {"email": ADMIN_EMAIL, "password": "not-the-password-1"}
    for _ in range(PER_EMAIL_AND_CLIENT):
        assert (await client.post(url, json=wrong)).status_code == 401
    blocked = await client.post(
        url, json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0
    # Someone else, from another address, is not locked out with them.
    other = await client.post(
        url,
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert other.status_code == 200


def test_success_clears_the_count() -> None:
    throttle = LoginThrottle()
    for _ in range(PER_EMAIL_AND_CLIENT - 1):
        throttle.failed("a@example.com", "198.51.100.1")
    throttle.succeeded("a@example.com", "198.51.100.1")
    throttle.failed("a@example.com", "198.51.100.1")
    assert throttle.retry_after("a@example.com", "198.51.100.1") == 0


async def test_a_trusted_browser_is_not_locked_out_by_strangers(
    app: Any, client: Any, admin: Any
) -> None:
    """Behind the Vercel portal everyone shares one address: strangers'
    failures there must not stop a browser that signed in before."""
    from httpx import ASGITransport, AsyncClient

    from relay.presentation.throttle import PER_CLIENT, PER_TRUSTED_DEVICE

    url = "/api/v1/auth/login"
    good = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    proxy = {"X-Forwarded-For": "198.51.100.7"}
    assert (await client.post(url, json=good, headers=proxy)).status_code == 200
    assert client.cookies.get("relay_device")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as stranger:
        for number in range(PER_CLIENT):
            wrong = {"email": f"guess{number}@example.com", "password": "nope-123"}
            await stranger.post(url, json=wrong, headers=proxy)
        # Without the cookie the shared address is blocked...
        blocked = await stranger.post(url, json=good, headers=proxy)
        assert blocked.status_code == 429
        # ...and a stolen-looking cookie for another account does not help.
        stranger.cookies.set("relay_device", "not-a-real-token", path="/api/v1/auth")
        assert (await stranger.post(url, json=good, headers=proxy)).status_code == 429

    # The browser that signed in before still gets in.
    assert (await client.post(url, json=good, headers=proxy)).status_code == 200
    # Its own wrong passwords are still limited, on its own count.
    wrong = {"email": ADMIN_EMAIL, "password": "not-the-password-1"}
    for _ in range(PER_TRUSTED_DEVICE):
        assert (await client.post(url, json=wrong, headers=proxy)).status_code == 401
    assert (await client.post(url, json=good, headers=proxy)).status_code == 429


def test_a_trusted_browser_counts_on_its_own_key() -> None:
    from relay.presentation.throttle import PER_CLIENT

    throttle = LoginThrottle()
    for number in range(PER_CLIENT):
        throttle.failed(f"x{number}@example.com", "198.51.100.1")
    assert throttle.retry_after("a@example.com", "198.51.100.1") > 0
    assert throttle.retry_after("a@example.com", "198.51.100.1", "device-1") == 0


async def test_changing_the_password_limits_wrong_current_passwords(
    client: Any, auth_headers: Any
) -> None:
    from relay.presentation.throttle import PER_ACCOUNT_PASSWORD_CHECK

    url = "/api/v1/auth/password"
    wrong = {"current_password": "not-it-at-all", "new_password": "a-new-long-password"}
    for _ in range(PER_ACCOUNT_PASSWORD_CHECK):
        response = await client.post(url, headers=auth_headers, json=wrong)
        assert response.status_code == 401
    right = {"current_password": ADMIN_PASSWORD, "new_password": "a-new-long-password"}
    blocked = await client.post(url, headers=auth_headers, json=right)
    assert blocked.status_code == 429


def test_a_flood_of_new_keys_never_wipes_a_blocked_account() -> None:
    from relay.presentation import throttle as module

    throttle = LoginThrottle()
    for _ in range(module.PER_EMAIL_AND_CLIENT):
        throttle.failed("victim@example.com", "198.51.100.1")
    assert throttle.retry_after("victim@example.com", "198.51.100.1") > 0
    for number in range(module.MAX_KEYS):
        throttle.failed(f"x{number}@example.com", f"203.0.113.{number % 250}")
    assert len(throttle._failures) <= module.MAX_KEYS
    assert throttle.retry_after("victim@example.com", "198.51.100.1") > 0
