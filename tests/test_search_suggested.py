"""Search finds a receipt by its suggested amount or reference too: what the
lists show as "suggested" (read, not yet the receipt's own)."""

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from relay.infrastructure.processing_models import ReceiptCandidateRow
from tests.test_operations import WINDOW, create_duplicate_group


async def _suggest(app: Any, candidate_id: str, status: str) -> None:
    async with app.state.database.session() as session:
        row = await session.scalar(
            select(ReceiptCandidateRow).where(
                ReceiptCandidateRow.id == UUID(candidate_id)
            )
        )
        assert row is not None and row.amount is None
        resolution = dict(row.resolution_result or {})
        fields = dict(resolution.get("fields") or {})
        fields["amount"] = {**(fields.get("amount") or {}), "value": "1120.00"}
        fields["reference_number"] = {
            **(fields.get("reference_number") or {}),
            "value": "743887881723",
        }
        row.resolution_result = resolution | {"fields": fields}
        row.review_status = status
        await session.commit()


async def _found(client: AsyncClient, auth_headers: dict[str, str], query: str):
    response = await client.get(
        f"/api/v1/transactions?{WINDOW}&{query}", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


@pytest.mark.asyncio
async def test_search_finds_suggested_amount_and_reference(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    _, items = await create_duplicate_group(client, auth_headers, app)
    waiting, rejected = items[0]["id"], items[1]["id"]
    await _suggest(app, waiting, "NEEDS_REVIEW")
    await _suggest(app, rejected, "REJECTED")
    both = sorted([waiting, rejected])
    # In the transactions list, which shows rejected receipts too.
    assert sorted(await _found(client, auth_headers, "search=1120")) == both
    found = await _found(client, auth_headers, "search=1,120&search_field=amount")
    assert sorted(found) == both
    found = await _found(
        client, auth_headers, "search=743887881723&search_field=reference"
    )
    assert sorted(found) == both
    # In the rejected list.
    assert await _found(
        client, auth_headers, "search=1120&review_status=SET_ASIDE"
    ) == [rejected]
    # Another amount finds nothing.
    assert await _found(client, auth_headers, "search=1121&search_field=amount") == []
