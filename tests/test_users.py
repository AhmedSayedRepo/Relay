"""User management and role-based access."""

from uuid import UUID, uuid4

PASSWORD = "a-long-test-password"


async def _add(client, auth_headers, email, role):
    response = await client.post(
        "/api/v1/users",
        headers=auth_headers,
        json={"email": email, "role": role, "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _headers(app, user_id):
    token = app.state.tokens.issue(UUID(user_id)).access_token
    return {"Authorization": f"Bearer {token}"}


async def test_admin_manages_users(client, auth_headers, admin):
    reviewer = await _add(client, auth_headers, "Reviewer@Example.com", "REVIEWER")
    assert reviewer["email"] == "reviewer@example.com"
    assert reviewer["role"] == "REVIEWER"
    listed = (await client.get("/api/v1/users", headers=auth_headers)).json()["items"]
    assert {item["role"] for item in listed} == {"ADMIN", "REVIEWER"}

    changed = await client.patch(
        f"/api/v1/users/{reviewer['id']}",
        headers=auth_headers,
        json={"role": "VIEWER", "is_active": False},
    )
    assert changed.json()["role"] == "VIEWER" and changed.json()["is_active"] is False

    removed = await client.delete(
        f"/api/v1/users/{reviewer['id']}", headers=auth_headers
    )
    assert removed.json() == {"removed": True}
    listed = (await client.get("/api/v1/users", headers=auth_headers)).json()["items"]
    assert [item["email"] for item in listed] == [admin.email]
    # The email can be used again.
    await _add(client, auth_headers, "reviewer@example.com", "REVIEWER")


async def test_last_admin_and_self_are_protected(client, auth_headers, admin):
    me = f"/api/v1/users/{admin.id}"
    demote = await client.patch(me, headers=auth_headers, json={"role": "VIEWER"})
    assert demote.status_code == 409
    delete = await client.delete(me, headers=auth_headers)
    assert delete.status_code == 409
    missing = await client.delete(f"/api/v1/users/{uuid4()}", headers=auth_headers)
    assert missing.status_code == 404


async def test_roles_limit_actions(client, auth_headers, app):
    viewer = await _add(client, auth_headers, "viewer@example.com", "VIEWER")
    reviewer = await _add(client, auth_headers, "reviewer@example.com", "REVIEWER")
    as_viewer, as_reviewer = _headers(app, viewer["id"]), _headers(app, reviewer["id"])

    for headers in (as_viewer, as_reviewer):
        assert (
            await client.get("/api/v1/dashboard", headers=headers)
        ).status_code == 200
        me = await client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        assert (await client.get("/api/v1/users", headers=headers)).status_code == 403
        created = await client.post(
            "/api/v1/devices",
            headers=headers,
            json={
                "external_device_id": "x-1",
                "name": "Phone",
                "platform": "android",
                "app_version": "0.1.0",
            },
        )
        assert created.status_code == 403

    review = f"/api/v1/receipts/{uuid4()}/exceptions"
    body = {
        "command_id": str(uuid4()),
        "expected_updated_at": "2026-01-01T00:00:00+00:00",
        "field": "amount",
        "action": "CONFIRM",
        "value": "1.00",
    }
    viewer_review = await client.post(review, headers=as_viewer, json=body)
    assert viewer_review.status_code == 403
    # A reviewer passes the role check (the receipt itself does not exist).
    reviewer_review = await client.post(review, headers=as_reviewer, json=body)
    assert reviewer_review.status_code == 404


async def _second_company_for(app, user_id: str) -> UUID:
    """Another company the same login also works for."""
    from datetime import UTC, datetime

    from relay.infrastructure.tenancy import MembershipRow, TenantRow

    other = uuid4()
    async with app.state.database.session() as session:
        session.add(
            TenantRow(
                id=other,
                name="Other Co",
                slug=f"other-{other.hex[:8]}",
                status="ACTIVE",
                created_at=datetime.now(UTC),
            )
        )
        await session.flush()
        session.add(
            MembershipRow(
                user_id=UUID(user_id),
                tenant_id=other,
                role="ADMIN",
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()
    return other


async def test_a_login_shared_with_another_company_is_not_changed_by_one(
    client, auth_headers, app
):
    from relay.infrastructure.models import UserRow
    from relay.infrastructure.tenancy import MembershipRow

    shared = await _add(client, auth_headers, "shared@example.com", "ADMIN")
    other = await _second_company_for(app, shared["id"])
    path = f"/api/v1/users/{shared['id']}"
    for change in (
        {"password": "taken-over-password"},
        {"role": "VIEWER"},
        {"is_active": False},
        {"permissions": {"page.audit": False}},
    ):
        response = await client.patch(path, headers=auth_headers, json=change)
        assert response.status_code == 409, change
    # Removing them takes them out of this company only.
    removed = await client.delete(path, headers=auth_headers)
    assert removed.json() == {"removed": True}
    listed = (await client.get("/api/v1/users", headers=auth_headers)).json()["items"]
    assert shared["email"] not in [item["email"] for item in listed]
    async with app.state.database.session() as session:
        row = await session.get(UserRow, UUID(shared["id"]))
        assert row is not None and row.is_active and row.role == "ADMIN"
        assert await session.get(MembershipRow, (UUID(shared["id"]), other))


async def test_the_platform_owner_is_not_changed_by_a_company_admin(
    client, auth_headers, app
):
    from relay.infrastructure.models import UserRow

    owner = await _add(client, auth_headers, "owner@example.com", "ADMIN")
    async with app.state.database.session() as session:
        row = await session.get(UserRow, UUID(owner["id"]))
        row.platform_admin = True
        await session.commit()
    path = f"/api/v1/users/{owner['id']}"
    changed = await client.patch(
        path, headers=auth_headers, json={"password": "taken-over-password"}
    )
    assert changed.status_code == 409
    assert (await client.delete(path, headers=auth_headers)).status_code == 409


async def test_user_management_permission_does_not_make_admins(
    client, auth_headers, app, admin
):
    helper = await _add(client, auth_headers, "helper@example.com", "REVIEWER")
    other = await _add(client, auth_headers, "other@example.com", "VIEWER")
    granted = await client.patch(
        f"/api/v1/users/{helper['id']}",
        headers=auth_headers,
        json={"permissions": {"page.users": True, "action.manage_users": True}},
    )
    assert granted.status_code == 200, granted.text
    as_helper = _headers(app, helper["id"])

    new_admin = await client.post(
        "/api/v1/users",
        headers=as_helper,
        json={"email": "boss@example.com", "role": "ADMIN", "password": PASSWORD},
    )
    assert new_admin.status_code == 409
    own = f"/api/v1/users/{helper['id']}"
    for change in ({"role": "ADMIN"}, {"permissions": {"page.audit": True}}):
        response = await client.patch(own, headers=as_helper, json=change)
        assert response.status_code == 409, change
    admin_path = f"/api/v1/users/{admin.id}"
    reset = await client.patch(
        admin_path, headers=as_helper, json={"password": "taken-over-password"}
    )
    assert reset.status_code == 409
    assert (await client.delete(admin_path, headers=as_helper)).status_code == 409
    other_path = f"/api/v1/users/{other['id']}"
    beyond = await client.patch(
        other_path,
        headers=as_helper,
        json={"permissions": {"action.email_settings": True}},
    )
    assert beyond.status_code == 409
    # Within their own access they still manage people.
    allowed = await client.patch(
        other_path, headers=as_helper, json={"permissions": {"action.review": True}}
    )
    assert allowed.status_code == 200, allowed.text
    created = await client.post(
        "/api/v1/users",
        headers=as_helper,
        json={"email": "new@example.com", "role": "VIEWER", "password": PASSWORD},
    )
    assert created.status_code == 201, created.text


async def test_a_user_manager_cannot_take_over_someone_with_more_access(
    client, auth_headers, app
):
    helper = await _add(client, auth_headers, "clerk2@example.com", "VIEWER")
    await client.patch(
        f"/api/v1/users/{helper['id']}",
        headers=auth_headers,
        json={"permissions": {"page.users": True, "action.manage_users": True}},
    )
    reviewer = await _add(client, auth_headers, "rev2@example.com", "REVIEWER")
    as_helper = _headers(app, helper["id"])
    path = f"/api/v1/users/{reviewer['id']}"
    for change in ({"password": "taken-over-password"}, {"is_active": False}):
        response = await client.patch(path, headers=as_helper, json=change)
        assert response.status_code == 409, change
    assert (await client.delete(path, headers=as_helper)).status_code == 409
    made = await client.post(
        "/api/v1/users",
        headers=as_helper,
        json={"email": "rev3@example.com", "role": "REVIEWER", "password": PASSWORD},
    )
    assert made.status_code == 409
