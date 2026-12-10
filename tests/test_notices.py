"""Messages from the platform owner to companies, and each company's
default portal language."""

from relay.infrastructure.tenancy import DEFAULT_TENANT_ID
from tests.test_billing import _company_with_owner
from tests.test_platform import _owner

SETTINGS = f"/api/v1/platform/companies/{DEFAULT_TENANT_ID}/settings"


async def test_messages_reach_their_companies_until_switched_off(
    app, client, auth_headers
):
    refused = await client.post(
        "/api/v1/platform/notices", headers=auth_headers, json={"text": "Hi"}
    )
    assert refused.status_code == 403  # the platform owner only
    outbox = await _owner(app)
    other, boss = await _company_with_owner(
        client, auth_headers, outbox, "Sweet Corner", "boss@sweet.eg"
    )
    to_all = await client.post(
        "/api/v1/platform/notices",
        headers=auth_headers,
        json={"text": "Maintenance Thursday 2-3 AM", "level": "warning"},
    )
    assert to_all.status_code == 201, to_all.text
    to_one = await client.post(
        "/api/v1/platform/notices",
        headers=auth_headers,
        json={"company_id": other, "text": "Your plan ends soon", "level": "urgent"},
    )
    assert to_one.json()["company_name"] == "Sweet Corner"
    bad = await client.post(
        "/api/v1/platform/notices",
        headers=auth_headers,
        json={"text": "x", "level": "shout"},
    )
    assert bad.status_code == 422

    async def seen(headers):
        items = (await client.get("/api/v1/notices", headers=headers)).json()["items"]
        return sorted(item["text"] for item in items)

    assert await seen(boss) == ["Maintenance Thursday 2-3 AM", "Your plan ends soon"]
    assert await seen(auth_headers) == ["Maintenance Thursday 2-3 AM"]

    off = await client.patch(
        f"/api/v1/platform/notices/{to_all.json()['id']}",
        headers=auth_headers,
        json={"active": False},
    )
    assert off.json()["active"] is False
    assert await seen(boss) == ["Your plan ends soon"]
    listed = (await client.get("/api/v1/platform/notices", headers=auth_headers)).json()
    assert len(listed["items"]) == 2
    gone = await client.delete(
        f"/api/v1/platform/notices/{to_one.json()['id']}", headers=auth_headers
    )
    assert gone.status_code == 204
    assert await seen(boss) == []
    # A company's staff cannot write messages.
    assert (
        await client.patch(
            f"/api/v1/platform/notices/{to_all.json()['id']}",
            headers=boss,
            json={"active": True},
        )
    ).status_code == 403


async def test_each_company_has_a_default_language(app, client, auth_headers):
    mine = await client.get("/api/v1/company/settings", headers=auth_headers)
    assert mine.json()["language"] == "ar"
    await _owner(app)
    saved = await client.put(
        SETTINGS, headers=auth_headers, json={"period_mode": "shift", "language": "en"}
    )
    assert saved.json()["language"] == "en"
    # Left out: kept.
    kept = await client.put(
        SETTINGS, headers=auth_headers, json={"period_mode": "shift"}
    )
    assert kept.json()["language"] == "en"
    mine = await client.get("/api/v1/company/settings", headers=auth_headers)
    assert mine.json()["language"] == "en"
