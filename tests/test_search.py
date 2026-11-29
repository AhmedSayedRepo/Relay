"""Search on the list pages: "search in" a field, Arabic or English digits."""

from uuid import UUID

from relay.domain.search import amount_needle, has_amount, has_text, plain
from relay.infrastructure.processing_models import ReceiptCandidateRow
from tests.test_evidence_backend import run_receipt


def test_arabic_and_english_digits_are_the_same():
    assert plain("٥٠٠") == "500"
    assert amount_needle("١٬٥٠٠٫٠٠ ج.م") == "1500.00"
    assert amount_needle("1,500") == "1500"
    assert has_amount("1500.00", "٥٠٠")
    assert has_amount("500.00", "500")
    assert not has_amount("820.00", "500")
    assert not has_amount("500.00", "abc")  # letters are not an amount
    assert has_text("Ahmed Sayed", "sayed")
    assert has_text("رقم ٧٤١", "741")


async def _receipt_with(client, auth_headers, app, key, **values):
    candidate, _ = await run_receipt(client, auth_headers, app, key)
    async with app.state.database.session() as session:
        row = await session.get(ReceiptCandidateRow, UUID(candidate["id"]))
        for name, value in values.items():
            setattr(row, name, value)
        await session.commit()
    return candidate


async def _found(client, auth_headers, **params):
    response = await client.get(
        "/api/v1/transactions", headers=auth_headers, params=params
    )
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


async def test_amount_typed_in_arabic_digits_finds_the_receipt(
    client, auth_headers, app
):
    from decimal import Decimal

    receipt = await _receipt_with(
        client, auth_headers, app, "search-amount", amount=Decimal("1500.00")
    )
    found = await _found(client, auth_headers, search="١٥٠٠", search_field="amount")
    assert found == [receipt["id"]]
    # "500" is part of 1500.00, as on the page's highlighted match.
    assert await _found(client, auth_headers, search="500", search_field="amount")
    assert not await _found(client, auth_headers, search="999", search_field="amount")
    # Looking only in the reference does not look at the amount.
    assert not await _found(
        client, auth_headers, search="1500", search_field="reference"
    )
    # Everywhere ("all") includes the amount.
    assert await _found(client, auth_headers, search="1500")


async def test_search_in_the_phone_name(client, auth_headers, app):
    receipt = await _receipt_with(client, auth_headers, app, "search-device")
    listed = await client.get("/api/v1/transactions", headers=auth_headers)
    name = next(
        item["device_name"]
        for item in listed.json()["items"]
        if item["id"] == receipt["id"]
    )
    assert name
    found = await _found(client, auth_headers, search=name[:6], search_field="device")
    assert receipt["id"] in found
    assert not await _found(
        client, auth_headers, search="no-such-phone", search_field="device"
    )
