"""Fixes for the low findings of the phase 2/3 security review."""

import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from relay.domain.users import User
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.tenancy import DEFAULT_TENANT_ID
from relay.presentation.throttle import PER_EMAIL_TRUSTED, LoginThrottle
from tests.test_agent import challenge, create_device

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD

NEW_PASSWORD = "A-different-long-password!91"


async def _sign_in(client: AsyncClient, password: str = ADMIN_PASSWORD) -> str:
    response = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": password}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


async def test_a_new_password_ends_older_access_tokens_at_once(
    client: AsyncClient, admin: User
) -> None:
    old = {"Authorization": "Bearer " + await _sign_in(client)}
    changed = await client.post(
        "/api/v1/auth/password",
        headers=old,
        json={"current_password": ADMIN_PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 204
    # Not only refused for renewal: refused everywhere, before it expires.
    assert (await client.get("/api/v1/auth/me", headers=old)).status_code == 401
    fresh = {"Authorization": "Bearer " + await _sign_in(client, NEW_PASSWORD)}
    assert (await client.get("/api/v1/auth/me", headers=fresh)).status_code == 200


async def test_an_admin_set_password_closes_open_reset_links(
    app: FastAPI, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    from relay.application.account_recovery_ports import ResetToken
    from relay.infrastructure.repositories import SqlUnitOfWork

    made = await client.post(
        "/api/v1/users",
        headers=auth_headers,
        json={
            "email": "cashier@example.com",
            "role": "REVIEWER",
            "password": NEW_PASSWORD,
        },
    )
    assert made.status_code == 201, made.text
    user_id = UUID(made.json()["id"])
    secret = "a-reset-link-secret-that-is-long-enough"
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        uow = SqlUnitOfWork(session)
        now = datetime.now(UTC)
        await uow.recovery.add_reset_token(
            ResetToken(
                id=uuid4(),
                user_id=user_id,
                token_hash=hashlib.sha256(secret.encode()).hexdigest(),
                created_at=now,
                expires_at=now.replace(year=now.year + 1),
            )
        )
        await uow.commit()
    reset = await client.patch(
        f"/api/v1/users/{user_id}",
        headers=auth_headers,
        json={"password": "Set-by-the-admin-password!3"},
    )
    assert reset.status_code == 200, reset.text
    used = await client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": secret, "new_password": "The-thiefs-own-password!77"},
    )
    assert used.status_code == 401


async def test_a_deleted_phone_cannot_be_enrolled_with_an_earlier_code(
    app: FastAPI, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device = await create_device(client, auth_headers, external_id="deleted-phone")
    code = await challenge(client, auth_headers, device["id"])
    # Something it collected keeps it (hidden) instead of erasing it.
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        session.add(_example(UUID(device["id"]), "images/" + "c" * 64 + ".jpg"))
        await session.commit()
    removed = await client.delete(
        f"/api/v1/devices/{device['id']}", headers=auth_headers
    )
    assert removed.json() == {"removed": False}
    enroll = await client.post(
        "/api/v1/device/enroll",
        json={
            "challenge": code["challenge"],
            "installation_id": str(uuid4()),
            "name": "Phone",
            "platform": "android",
            "app_version": "0.2.0",
        },
    )
    assert enroll.status_code == 401


async def test_another_company_does_not_see_the_servers_report_address(
    app: FastAPI, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    from relay.infrastructure.platform import new_company

    settings = app.state.settings
    app.state.settings = settings.model_copy(
        update={
            "smtp_host": "smtp.example.com",
            "smtp_from": "relay@example.com",
            "daily_report_email": "owner@example.com",
        }
    )
    try:
        main = await client.get("/api/v1/settings/email", headers=auth_headers)
        assert main.json()["report_email"] == "owner@example.com"
        async with app.state.database.session() as session:
            company = await new_company(session, "Other", None)
            await session.commit()
            other = company.id
        from relay.infrastructure.platform import join

        async with app.state.database.session() as session:
            await join(session, await _admin_id(session), other)
            await session.commit()
        seen = await client.get(
            "/api/v1/settings/email",
            headers=auth_headers | {"X-Relay-Tenant": str(other)},
        )
        assert seen.status_code == 200, seen.text
        assert seen.json()["report_email"] is None
    finally:
        app.state.settings = settings


async def _admin_id(session: Any) -> UUID:
    from relay.infrastructure.models import UserRow

    found = await session.scalar(select(UserRow.id).where(UserRow.email == ADMIN_EMAIL))
    assert found is not None
    return UUID(str(found))


def test_old_trusted_browsers_share_one_backstop() -> None:
    throttle = LoginThrottle()
    for number in range(PER_EMAIL_TRUSTED):
        throttle.failed("a@example.com", "198.51.100.1", f"old-cookie-{number}")
    # A further old cookie gets no fresh budget of its own.
    assert throttle.retry_after("a@example.com", "198.51.100.1", "old-cookie-new") > 0
    # Strangers without a cookie still do not lock a trusted browser out.
    other = LoginThrottle()
    for _ in range(60):
        other.failed("a@example.com", "198.51.100.1")
    assert other.retry_after("a@example.com", "198.51.100.1", "my-browser") == 0


async def test_device_with_training_examples_is_hidden_not_erased(
    app: FastAPI, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    from relay.infrastructure.training_models import TrainingExampleRow

    device = await create_device(client, auth_headers, external_id="trained-phone")
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        session.add(_example(UUID(device["id"]), "images/" + "a" * 64 + ".jpg"))
        await session.commit()
    removed = await client.delete(
        f"/api/v1/devices/{device['id']}", headers=auth_headers
    )
    assert removed.json() == {"removed": False}
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        row = await session.get(DeviceRow, UUID(device["id"]))
        assert row is not None and row.deleted_at is not None
        assert row.status.value == "DISABLED"
        kept = await session.scalar(
            select(TrainingExampleRow.id).where(
                TrainingExampleRow.device_id == UUID(device["id"])
            )
        )
        assert kept is not None


def _example(device_id: UUID, key: str) -> Any:
    from relay.infrastructure.training_models import TrainingExampleRow

    return TrainingExampleRow(
        id=uuid4(),
        candidate_id=uuid4(),
        device_id=device_id,
        transaction_group_id=str(uuid4()),
        split="TRAIN",
        image_key=key,
        image_sha256=key[7:71],
        content_type="image/jpeg",
        labels={},
        label_version="test",
        created_at=datetime.now(UTC),
    )


async def test_an_image_another_company_still_uses_is_kept(
    app: FastAPI, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    from relay.infrastructure.platform import new_company
    from relay.infrastructure.training_repository import SqlTrainingRepository

    key = "images/" + "b" * 64 + ".jpg"
    mine = await create_device(client, auth_headers, external_id="company-a-phone")
    async with app.state.database.session() as session:
        company = await new_company(session, "Company B", None)
        await session.commit()
        other = company.id
    async with app.state.database.session(other) as session:
        theirs = DeviceRow(
            id=uuid4(),
            external_device_id="company-b-phone",
            name="B phone",
            platform="android",
        )
        session.add(theirs)
        await session.flush()
        session.add(_example(theirs.id, key))
        await session.commit()
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        session.add(_example(UUID(mine["id"]), key))
        await session.commit()
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        deleted, orphaned = await SqlTrainingRepository(session).delete_device(
            UUID(mine["id"])
        )
        await session.commit()
    assert deleted == 1
    assert orphaned == []  # company B still uses the same stored image
