"""Branches inside a company: each phone, receipt and shift belongs to one;
the portal shows one branch or all of them; shifts close per branch."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from relay.infrastructure.operation_models import ShiftRow
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.tenancy import DEFAULT_BRANCH_ID, DEFAULT_TENANT_ID
from tests.test_evidence_backend import run_receipt

MAIN = str(DEFAULT_BRANCH_ID)


async def _add_branch(client, headers, name="Maadi") -> str:
    added = await client.post("/api/v1/branches", json={"name": name}, headers=headers)
    assert added.status_code == 201, added.text
    return str(added.json()["id"])


def _in(headers, branch: str) -> dict[str, str]:
    return headers | {"X-Relay-Branch": branch}


async def test_the_company_starts_with_its_main_branch(client, auth_headers):
    listed = await client.get("/api/v1/branches", headers=auth_headers)
    assert listed.status_code == 200
    [main] = listed.json()["items"]
    assert main["id"] == MAIN and main["name_ar"] == "الفرع الرئيسي"
    assert main["active"] is True and main["close_on"] is False


async def test_receipts_belong_to_their_phones_branch(client, auth_headers, app):
    ours, _ = await run_receipt(client, auth_headers, app, "main-phone")
    maadi = await _add_branch(client, auth_headers)
    theirs, _ = await run_receipt(client, _in(auth_headers, maadi), app, "maadi-phone")
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        branches = dict(
            (
                await session.execute(
                    select(ReceiptCandidateRow.id, ReceiptCandidateRow.branch_id)
                )
            ).all()
        )
    assert {str(k): str(v) for k, v in branches.items()} == {
        ours["id"]: MAIN,
        theirs["id"]: maadi,
    }

    async def ids(headers) -> set[str]:
        response = await client.get("/api/v1/transactions", headers=headers)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    assert await ids(auth_headers) == {ours["id"], theirs["id"]}  # all branches
    assert await ids(_in(auth_headers, MAIN)) == {ours["id"]}
    assert await ids(_in(auth_headers, maadi)) == {theirs["id"]}
    hidden = await client.get(
        f"/api/v1/transactions/{theirs['id']}", headers=_in(auth_headers, MAIN)
    )
    assert hidden.status_code == 404
    # Devices are listed for every branch, each with its own.
    devices = await client.get("/api/v1/operations/devices", headers=auth_headers)
    assert sorted(item["branch_id"] for item in devices.json()["items"]) == sorted(
        [MAIN, maadi]
    )


async def test_a_phone_moves_branch_and_keeps_its_past_receipts(
    client, auth_headers, app
):
    receipt, _ = await run_receipt(client, auth_headers, app, "moving-phone")
    maadi = await _add_branch(client, auth_headers)
    moved = await client.patch(
        f"/api/v1/devices/{receipt['device_id']}",
        json={"branch_id": maadi},
        headers=auth_headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["branch_id"] == maadi
    kept = await client.get(
        f"/api/v1/transactions/{receipt['id']}", headers=_in(auth_headers, MAIN)
    )
    assert kept.status_code == 200
    unknown = await client.patch(
        f"/api/v1/devices/{receipt['device_id']}",
        json={"branch_id": str(uuid4())},
        headers=auth_headers,
    )
    assert unknown.status_code == 404


async def test_shifts_open_and_close_per_branch(client, auth_headers, app):
    maadi = await _add_branch(client, auth_headers)
    # Several branches and none chosen: only each branch's open shift.
    both = await client.get("/api/v1/shifts", headers=auth_headers)
    assert both.status_code == 200, both.text
    assert both.json()["items"] == [] and both.json()["open"] is None
    opens = both.json()["open_by_branch"]
    assert sorted(item["branch_id"] for item in opens) == sorted([MAIN, maadi])
    assert all(item["number"] == 1 for item in opens)
    refused = await client.post("/api/v1/shifts/close", json={}, headers=auth_headers)
    assert refused.status_code == 422
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        for row in await session.scalars(select(ShiftRow)):
            row.opened_at = row.opened_at - timedelta(minutes=5)
        await session.commit()
    closed = await client.post(
        "/api/v1/shifts/close", json={}, headers=_in(auth_headers, maadi)
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed"]["branch_id"] == maadi
    assert closed.json()["opened"]["number"] == 2
    main = await client.get("/api/v1/shifts", headers=_in(auth_headers, MAIN))
    assert [(i["number"], i["open"]) for i in main.json()["items"]] == [(1, True)]
    there = await client.get("/api/v1/shifts", headers=_in(auth_headers, maadi))
    assert [i["number"] for i in there.json()["items"]] == [1, 2]


async def test_the_automatic_close_is_set_per_branch(client, auth_headers, app):
    from relay.infrastructure.cli import auto_close_shift

    maadi = await _add_branch(client, auth_headers)
    saved = await client.put(
        "/api/v1/settings/shift-close",
        json={"time": "00:01", "language": "ar"},
        headers=_in(auth_headers, maadi),
    )
    assert saved.status_code == 200, saved.text
    main = await client.get(
        "/api/v1/settings/shift-close", headers=_in(auth_headers, MAIN)
    )
    assert main.json() == {"time": None, "enabled": False, "language": "ar"}
    none = await client.put(
        "/api/v1/settings/shift-close", json={"time": "02:00"}, headers=auth_headers
    )
    assert none.status_code == 422  # several branches: say which
    listed = await client.get("/api/v1/branches", headers=auth_headers)
    close = {i["id"]: (i["close_at"], i["close_on"]) for i in listed.json()["items"]}
    assert close == {MAIN: (None, False), maadi: ("00:01", True)}
    # Only Maadi's open shift closes by itself (opened before 00:01 today).
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        from zoneinfo import ZoneInfo

        from relay.infrastructure.shifts import current

        zone = ZoneInfo(app.state.settings.receipt_timezone)
        for branch in (DEFAULT_BRANCH_ID, maadi):
            from uuid import UUID

            await current(session, zone, UUID(str(branch)))
        for row in await session.scalars(select(ShiftRow)):
            row.opened_at = row.opened_at - timedelta(days=1)
        await session.commit()
    assert await auto_close_shift(app.state.database, app.state.settings) is True
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        closed = {
            str(row.branch_id)
            for row in await session.scalars(
                select(ShiftRow).where(ShiftRow.closed_at.is_not(None))
            )
        }
    assert closed == {maadi}


async def test_a_branch_of_another_company_is_refused(client, auth_headers):
    refused = await client.get(
        "/api/v1/transactions", headers=_in(auth_headers, str(uuid4()))
    )
    assert refused.status_code == 403
    garbage = await client.get("/api/v1/transactions", headers=_in(auth_headers, "x"))
    assert garbage.status_code == 403


async def test_a_branch_with_phones_or_the_last_one_stays_active(
    client, auth_headers, app
):
    await run_receipt(client, auth_headers, app, "main-busy")
    last = await client.patch(
        f"/api/v1/branches/{MAIN}", json={"active": False}, headers=auth_headers
    )
    assert last.status_code == 409
    maadi = await _add_branch(client, auth_headers)
    busy = await client.patch(
        f"/api/v1/branches/{MAIN}", json={"active": False}, headers=auth_headers
    )
    assert busy.status_code == 409  # its phones must move first
    renamed = await client.patch(
        f"/api/v1/branches/{maadi}",
        json={"name": "Maadi branch", "name_ar": "فرع المعادي", "active": False},
        headers=auth_headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name_ar"] == "فرع المعادي"
    assert renamed.json()["active"] is False
    stamp = datetime.now(UTC)
    assert stamp  # (kept for readability of the timeline above)
