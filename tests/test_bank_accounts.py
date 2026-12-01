"""Bank accounts: each serves all branches or the branches listed. A receipt
is checked against the bank SMS of the accounts serving its branch, and each
bank SMS shows under one branch (see relay.infrastructure.bank_accounts)."""

from datetime import timedelta
from uuid import uuid4

from relay.infrastructure.tenancy import DEFAULT_BRANCH_ID
from tests.review_helpers import review_critical_fields
from tests.test_events import provision
from tests.test_evidence_backend import run_receipt
from tests.test_sms_verification import _local_minute, _send_sms

MAIN = str(DEFAULT_BRANCH_ID)
BODY = "notice: You have received EGP 1,250.50 via InstaPay"


def _in(headers, branch: str) -> dict[str, str]:
    return headers | {"X-Relay-Branch": branch}


async def _setup(client, auth_headers, app, main_receipt=True):
    # Both receipts are the same picture: the second would be a repeat.
    ours = None
    if main_receipt:
        ours, _ = await run_receipt(client, auth_headers, app, "acc-main-phone")
    added = await client.post(
        "/api/v1/branches", json={"name": "Maadi"}, headers=auth_headers
    )
    maadi = added.json()["id"]
    theirs, _ = await run_receipt(
        client, _in(auth_headers, maadi), app, "acc-maadi-phone"
    )
    company_phone, company_bundle = await provision(client, auth_headers, "acc-cib")
    maadi_phone, maadi_bundle = await provision(client, auth_headers, "acc-qnb")
    cib = await client.post(
        "/api/v1/bank-accounts",
        json={"name": "CIB", "device_ids": [company_phone["id"]]},
        headers=auth_headers,
    )
    assert cib.status_code == 201, cib.text
    qnb = await client.post(
        "/api/v1/bank-accounts",
        json={
            "name": "QNB Maadi",
            "all_branches": False,
            "branch_ids": [maadi],
            "device_ids": [maadi_phone["id"]],
        },
        headers=auth_headers,
    )
    assert qnb.status_code == 201, qnb.text
    return {
        "maadi": maadi,
        "ours": ours,
        "theirs": theirs,
        "cib_phone": company_phone["id"],
        "qnb_phone": maadi_phone["id"],
        "cib_bundle": company_bundle,
        "qnb_bundle": maadi_bundle,
        "cib": cib.json(),
        "qnb": qnb.json(),
    }


async def test_a_receipt_is_checked_against_its_branchs_accounts(
    client, auth_headers, app
):
    s = await _setup(client, auth_headers, app)

    async def sources(receipt) -> list[str]:
        response = await client.get(
            f"/api/v1/devices/{receipt['device_id']}/sms-sources", headers=auth_headers
        )
        return response.json()["sms_device_ids"]

    assert await sources(s["ours"]) == [s["cib_phone"]]
    assert await sources(s["theirs"]) == [s["cib_phone"], s["qnb_phone"]]
    listed = (await client.get("/api/v1/bank-accounts", headers=auth_headers)).json()
    shown = {item["name"]: item for item in listed["items"]}
    assert shown["CIB"]["all_branches"] is True and shown["CIB"]["branch_ids"] == []
    assert shown["QNB Maadi"]["branch_ids"] == [s["maadi"]]
    assert [d["id"] for d in shown["QNB Maadi"]["devices"]] == [s["qnb_phone"]]

    # Switched off: its phone confirms nothing.
    off = await client.patch(
        f"/api/v1/bank-accounts/{s['qnb']['id']}",
        json={"active": False},
        headers=auth_headers,
    )
    assert off.status_code == 200
    assert await sources(s["theirs"]) == [s["cib_phone"]]
    # For all branches: the Main branch's receipts too.
    everywhere = await client.patch(
        f"/api/v1/bank-accounts/{s['qnb']['id']}",
        json={"active": True, "all_branches": True},
        headers=auth_headers,
    )
    assert everywhere.json()["branch_ids"] == []
    assert await sources(s["ours"]) == [s["cib_phone"], s["qnb_phone"]]


async def test_a_phone_belongs_to_one_account(client, auth_headers, app):
    s = await _setup(client, auth_headers, app)
    moved = await client.patch(
        f"/api/v1/bank-accounts/{s['cib']['id']}",
        json={"device_ids": [s["cib_phone"], s["qnb_phone"]]},
        headers=auth_headers,
    )
    assert len(moved.json()["devices"]) == 2
    listed = (await client.get("/api/v1/bank-accounts", headers=auth_headers)).json()
    qnb = next(item for item in listed["items"] if item["name"] == "QNB Maadi")
    assert qnb["devices"] == []


async def test_accounts_are_checked(client, auth_headers, app):
    no_branch = await client.post(
        "/api/v1/bank-accounts",
        json={"name": "Nowhere", "all_branches": False},
        headers=auth_headers,
    )
    assert no_branch.status_code == 422
    foreign = await client.post(
        "/api/v1/bank-accounts",
        json={"name": "X", "all_branches": False, "branch_ids": [str(uuid4())]},
        headers=auth_headers,
    )
    assert foreign.status_code == 404
    phone = await client.post(
        "/api/v1/bank-accounts",
        json={"name": "X", "device_ids": [str(uuid4())]},
        headers=auth_headers,
    )
    assert phone.status_code == 404
    missing = await client.patch(
        f"/api/v1/bank-accounts/{uuid4()}", json={"name": "Y"}, headers=auth_headers
    )
    assert missing.status_code == 404


async def test_each_bank_sms_shows_under_one_branch(client, auth_headers, app):
    s = await _setup(client, auth_headers, app, main_receipt=False)
    local, day, minute = _local_minute()
    # Unclaimed: a Maadi-only account's SMS is Maadi's; a company account's
    # SMS goes to the main branch.
    await _send_sms(
        client,
        s["qnb_bundle"],
        "notice: You have received EGP 77.00 via InstaPay",
        local,
    )
    await _send_sms(
        client,
        s["cib_bundle"],
        "notice: You have received EGP 88.00 via InstaPay",
        local,
    )
    # Claimed: the CIB SMS that confirms the Maadi receipt is Maadi's.
    await review_critical_fields(
        client,
        auth_headers,
        s["theirs"],
        {"amount": "1250.50", "currency": "EGP", "date": day, "time": minute},
    )
    await _send_sms(client, s["cib_bundle"], BODY, local + timedelta(minutes=1))
    run = await client.post("/api/v1/verification/sms/run", headers=auth_headers)
    assert run.json()["verified"] == 1, run.text

    async def amounts(headers) -> list[str]:
        response = await client.get(
            f"/api/v1/bank-sms?date_from={day}&date_to={day}", headers=headers
        )
        assert response.status_code == 200, response.text
        return sorted(item["amount"] for item in response.json()["items"])

    assert await amounts(auth_headers) == ["1250.50", "77.00", "88.00"]
    assert await amounts(_in(auth_headers, s["maadi"])) == ["1250.50", "77.00"]
    assert await amounts(_in(auth_headers, MAIN)) == ["88.00"]
