"""Billing: plans with limits, recorded payments, and companies that stop
when not renewed."""

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import UUID

from relay.infrastructure.billing import add_months, state, stop_unpaid
from relay.infrastructure.tenancy import TenantRow
from tests.test_platform import PASSWORD, _login, _owner


def test_months_and_states():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)
    company = SimpleNamespace(
        status="ACTIVE",
        suspended_reason=None,
        plan_id="p",
        paid_until=date(2026, 12, 20),
    )
    assert state(company, date(2026, 12, 1)) == "active"
    assert state(company, date(2026, 12, 14)) == "due"
    assert state(company, date(2026, 12, 21)) == "grace"
    company.status, company.suspended_reason = "SUSPENDED", "subscription"
    assert state(company, date(2026, 12, 28)) == "stopped"
    assert (
        state(
            SimpleNamespace(
                **{
                    **vars(company),
                    "plan_id": None,
                    "status": "ACTIVE",
                    "suspended_reason": None,
                }
            ),
            date(2027, 1, 1),
        )
        == "none"
    )


async def _company_with_owner(client, auth_headers, outbox, name, email):
    added = await client.post(
        "/api/v1/platform/companies",
        headers=auth_headers,
        json={"name": name, "owner_email": email},
    )
    await client.post(
        f"/api/v1/invites/{outbox.token(email)}/accept", json={"password": PASSWORD}
    )
    return added.json()["id"], await _login(client, email, PASSWORD)


async def test_plan_limits_payments_and_stopping(app, client, auth_headers):
    outbox = await _owner(app)
    company, owner = await _company_with_owner(
        client, auth_headers, outbox, "Small Shop", "boss@small.eg"
    )
    # Without a plan: no limits, nothing to renew.
    mine = (await client.get("/api/v1/subscription", headers=owner)).json()
    assert mine["plan"] is None and mine["state"] == "none"
    assert mine["usage"]["branches"] == {"used": 1, "max": None}

    plan = await client.post(
        "/api/v1/platform/plans",
        headers=auth_headers,
        json={
            "name": "Basic",
            "price": 750,
            "max_devices": 1,
            "max_branches": 1,
            "max_users": 1,
        },
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    no_plan = await client.post(
        f"/api/v1/platform/companies/{company}/payments",
        headers=auth_headers,
        json={"amount": 750, "months": 1, "paid_on": date.today().isoformat()},
    )
    assert no_plan.status_code == 409
    chosen = await client.put(
        f"/api/v1/platform/companies/{company}/plan",
        headers=auth_headers,
        json={"plan_id": plan_id},
    )
    assert chosen.status_code == 200
    plans = (await client.get("/api/v1/platform/plans", headers=auth_headers)).json()
    assert plans["items"][0]["companies"] == 1

    # Limits: one branch (the Main one), one user (the owner), one phone.
    branch = await client.post(
        "/api/v1/branches", headers=owner, json={"name": "Second"}
    )
    assert branch.status_code == 402 and "allows 1 branches" in branch.text
    person = await client.post(
        "/api/v1/users",
        headers=owner,
        json={"email": "clerk@small.eg", "role": "REVIEWER", "password": PASSWORD},
    )
    assert person.status_code == 402 and "allows 1 users" in person.text
    first = await client.post(
        "/api/v1/devices",
        headers=owner,
        json={
            "name": "Till",
            "external_device_id": "small-till-1",
            "platform": "android",
        },
    )
    assert first.status_code == 201, first.text
    second = await client.post(
        "/api/v1/devices",
        headers=owner,
        json={
            "name": "Till 2",
            "external_device_id": "small-till-2",
            "platform": "android",
        },
    )
    assert second.status_code == 402 and "allows 1 phones" in second.text
    # AbuAfsa has no plan: no limits there.
    assert (
        await client.post(
            "/api/v1/branches", headers=auth_headers, json={"name": "Extra"}
        )
    ).status_code == 201

    # A payment renews from today for a month.
    today = date.today()
    paid = await client.post(
        f"/api/v1/platform/companies/{company}/payments",
        headers=auth_headers,
        json={"amount": 750, "months": 1, "paid_on": today.isoformat(), "note": "cash"},
    )
    assert paid.status_code == 201, paid.text
    until = date.fromisoformat(paid.json()["paid_until"])
    assert until == add_months(today - timedelta(days=1), 1)
    history = (
        await client.get(
            f"/api/v1/platform/companies/{company}/subscription", headers=auth_headers
        )
    ).json()
    assert history["payments"][0]["note"] == "cash"
    mine = (await client.get("/api/v1/subscription", headers=owner)).json()
    assert mine["plan"] == {"name": "Basic"} and mine["usage"]["devices"] == {
        "used": 1,
        "max": 1,
    }

    # Not renewed: after the grace the company stops; a payment resumes it.
    async with app.state.database.session() as session:
        assert await stop_unpaid(session, until + timedelta(days=3)) == []
        stopped = await stop_unpaid(session, until + timedelta(days=7))
    assert [str(item) for item in stopped] == [company]
    blocked = await client.get("/api/v1/auth/me", headers=owner)
    assert blocked.status_code == 403
    listed = (
        await client.get("/api/v1/platform/companies", headers=auth_headers)
    ).json()
    assert (
        next(i for i in listed["items"] if i["id"] == company)["billing"] == "stopped"
    )
    await client.post(
        f"/api/v1/platform/companies/{company}/payments",
        headers=auth_headers,
        json={"amount": 750, "months": 1, "paid_on": today.isoformat()},
    )
    async with app.state.database.session() as session:
        row = await session.get(TenantRow, UUID(company))
        assert row.status == "ACTIVE" and row.suspended_reason is None
    assert (await client.get("/api/v1/auth/me", headers=owner)).status_code == 200
