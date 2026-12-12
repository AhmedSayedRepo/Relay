"""Fixes from the phase 2/3 security review: password-reset mail never goes
through a company's own Gmail; your own password changes only where the
current one is asked for; signing out ends the bearer tokens of that sign-in."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from httpx import AsyncClient

from relay.domain.users import User
from relay.infrastructure.email_settings import encrypt, save
from relay.infrastructure.platform import PLATFORM_EMAIL_ID, PlatformEmailRow
from relay.infrastructure.tenancy import DEFAULT_TENANT_ID, ensure_default_tenant
from relay.presentation.routes.auth import outgoing_mailer

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD


async def _mailer(app: FastAPI, settings: Any) -> Any:
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(mailer=None, settings=settings))
    )
    async with app.state.database.session() as session:
        return await outgoing_mailer(request, SimpleNamespace(session=session))


async def test_reset_mail_never_uses_a_companys_own_sender(app: FastAPI) -> None:
    settings = app.state.settings
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        await ensure_default_tenant(session)
        await save(
            session,
            settings,
            sender_name="Main company",
            sender_email="company-admin@gmail.com",
            password="company-app-password",
            report_email=None,
            actor_id=uuid4(),
        )
        await session.commit()
    # Only the company's Gmail is set: no reset mail rather than through it.
    assert await _mailer(app, settings) is None
    # The server's own SMTP (.env) is used next...
    server = settings.model_copy(
        update={"smtp_host": "smtp.example.com", "smtp_from": "relay@example.com"}
    )
    mailer = await _mailer(app, server)
    assert mailer.config.sender_email == "relay@example.com"
    # ...and the platform's sender first.
    async with app.state.database.session() as session:
        session.add(
            PlatformEmailRow(
                id=PLATFORM_EMAIL_ID,
                sender_name="Relay",
                sender_email="platform@gmail.com",
                password_encrypted=encrypt(settings, "platform-app-password"),
                updated_at=datetime.now(UTC),
            )
        )
        await session.commit()
    mailer = await _mailer(app, server)
    assert mailer.config.sender_email == "platform@gmail.com"


async def test_own_password_is_not_set_through_the_users_page(
    client: AsyncClient, admin: User, auth_headers: dict[str, str]
) -> None:
    refused = await client.patch(
        f"/api/v1/users/{admin.id}",
        headers=auth_headers,
        json={"password": "a-password-the-thief-knows"},
    )
    assert refused.status_code == 409, refused.text
    assert "account page" in refused.text
    signed_in = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert signed_in.status_code == 200


async def test_signing_out_ends_the_bearer_tokens_of_that_sign_in(
    client: AsyncClient, admin: User
) -> None:
    signed_in = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert signed_in.status_code == 200
    copied = {"Authorization": "Bearer " + signed_in.json()["access_token"]}
    renewed = await client.post("/api/v1/auth/refresh", headers=copied)
    assert renewed.status_code == 200, renewed.text
    renewed_copy = {"Authorization": "Bearer " + renewed.json()["access_token"]}
    assert (
        await client.get("/api/v1/auth/me", headers=renewed_copy)
    ).status_code == 200

    out = await client.post("/api/v1/auth/logout")  # with the sign-in's cookie
    assert out.status_code == 204
    for headers in (copied, renewed_copy):
        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401
        assert (
            await client.post("/api/v1/auth/refresh", headers=headers)
        ).status_code == 401


async def test_a_token_renews_itself_only_within_the_longest_session(
    app: FastAPI, client: AsyncClient, admin: User
) -> None:
    tokens = app.state.tokens
    old_start = datetime.now(UTC) - tokens.longest_session - timedelta(minutes=1)
    stale = tokens.issue(admin.id, admin.password_hash, uuid4(), old_start)
    headers = {"Authorization": f"Bearer {stale.access_token}"}
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 200
    assert (
        await client.post("/api/v1/auth/refresh", headers=headers)
    ).status_code == 401
    # A token without a sign-in (from before this change) is not renewed.
    bare = tokens.issue(admin.id, admin.password_hash)
    plain = {"Authorization": f"Bearer {bare.access_token}"}
    assert (await client.post("/api/v1/auth/refresh", headers=plain)).status_code == 401
