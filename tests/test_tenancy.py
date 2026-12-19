"""Two companies on one Relay: neither sees, changes or exports the other's
data, whichever page or action it tries."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select

from relay.application.auth import create_admin
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import (
    DEFAULT_TENANT_ID,
    BranchRow,
    MembershipRow,
    TenantMissing,
    TenantRow,
    all_tenants,
)
from tests.test_evidence_backend import run_receipt


async def _other_company(app) -> tuple[UUID, dict[str, str]]:
    other = uuid4()
    async with app.state.database.session() as session:
        session.add(
            TenantRow(
                id=other,
                name="Other Co",
                slug="other-co",
                status="ACTIVE",
                created_at=datetime.now(UTC),
            )
        )
        await session.flush()
        session.add(
            BranchRow(
                id=uuid4(),
                tenant_id=other,
                name="Head office",
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()
    async with app.state.database.session(other) as session:
        user = await create_admin(
            SqlUnitOfWork(session),
            app.state.passwords,
            "owner@other.example",
            "other-company-password",
        )
    token = app.state.tokens.issue(user.id).access_token
    return other, {"Authorization": f"Bearer {token}"}


async def test_the_first_administrator_belongs_to_abuafsa(app, admin):
    async with app.state.database.session() as session:
        member = await session.get(MembershipRow, (admin.id, DEFAULT_TENANT_ID))
        company = await session.get(TenantRow, DEFAULT_TENANT_ID)
        assert member is not None and member.role == "ADMIN"
        assert company is not None and company.name == "AbuAfsa"
        assert company.name_ar == "أبو عفصه"


async def test_two_companies_see_only_their_own_data(client, auth_headers, app):
    mine, _ = await run_receipt(client, auth_headers, app, "ours-1")
    other, other_headers = await _other_company(app)
    theirs, _ = await run_receipt(client, other_headers, app, "theirs-1")
    assert mine["id"] != theirs["id"]

    async def ids(path: str, headers: dict[str, str], key: str = "items") -> set[str]:
        response = await client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()[key]}

    for headers, own, foreign in (
        (auth_headers, mine["id"], theirs["id"]),
        (other_headers, theirs["id"], mine["id"]),
    ):
        # Lists: receipts, transactions, review, devices, people.
        assert await ids("/api/v1/receipts", headers) == {own}
        transactions = await client.get("/api/v1/transactions", headers=headers)
        listed = {item["id"] for item in transactions.json()["items"]}
        assert own in listed and foreign not in listed
        # One receipt by id, its bank SMS check, its unused SMS: not found.
        for path in (
            f"/api/v1/receipts/{foreign}",
            f"/api/v1/transactions/{foreign}",
            f"/api/v1/receipts/{foreign}/sms-verification",
        ):
            assert (await client.get(path, headers=headers)).status_code == 404, path
        # Changing it: not found either.
        reopen = await client.post(
            f"/api/v1/receipts/{foreign}/reopen", headers=headers
        )
        assert reopen.status_code == 404
    devices_mine = await ids("/api/v1/devices", auth_headers)
    devices_theirs = await ids("/api/v1/devices", other_headers)
    assert devices_mine and devices_theirs and not devices_mine & devices_theirs
    people = await client.get("/api/v1/users", headers=other_headers)
    assert [item["email"] for item in people.json()["items"]] == ["owner@other.example"]
    # The dashboard counts each company's own receipts.
    for headers in (auth_headers, other_headers):
        board = (await client.get("/api/v1/dashboard", headers=headers)).json()
        assert board["receipt_image_activity"] == 1, board

    # Rows written for the other company carry its id, not ours.
    async with app.state.database.session() as session:
        row = await session.get(ReceiptCandidateRow, UUID(theirs["id"]))
        assert row is not None and row.tenant_id == other


async def test_a_person_cannot_pick_a_company_they_are_not_in(
    client, auth_headers, app
):
    other, _ = await _other_company(app)
    asked = await client.get(
        "/api/v1/receipts",
        headers=auth_headers | {"X-Relay-Tenant": str(other)},
    )
    assert asked.status_code == 403
    own = await client.get(
        "/api/v1/receipts",
        headers=auth_headers | {"X-Relay-Tenant": str(DEFAULT_TENANT_ID)},
    )
    assert own.status_code == 200


async def test_a_session_for_one_company_reads_and_writes_only_it(
    client, auth_headers, app
):
    mine, _ = await run_receipt(client, auth_headers, app, "ours-2")
    other, other_headers = await _other_company(app)
    await run_receipt(client, other_headers, app, "theirs-2")
    async with app.state.database.session(other) as session:
        rows = list(await session.scalars(select(ReceiptCandidateRow)))
        assert {row.tenant_id for row in rows} == {other}
        # Not even by id.
        assert await session.get(ReceiptCandidateRow, UUID(mine["id"])) is None
    async with app.state.database.session() as session:
        everyone = await session.scalars(
            select(ReceiptCandidateRow.tenant_id).execution_options(**all_tenants())
        )
        assert set(everyone) == {DEFAULT_TENANT_ID, other}


async def test_a_row_with_no_company_is_never_written(app):
    from relay.infrastructure.operation_models import ShiftRow

    async with app.state.database.session() as session:
        session.add(
            ShiftRow(
                id=uuid4(),
                day=datetime.now(UTC).date(),
                number=1,
                opened_at=datetime.now(UTC),
            )
        )
        try:
            await session.flush()
        except TenantMissing:
            pass
        else:  # pragma: no cover - the point of the test
            raise AssertionError("a shift was written without a company")


def test_row_security_covers_every_company_table():
    """Every table with a tenant_id has PostgreSQL's wall (row_security); a
    new one needs a migration adding the policy and a place in the list."""
    import importlib.util
    from pathlib import Path

    from relay.infrastructure.database import Base
    from relay.infrastructure.row_security import TENANT_TABLES
    from relay.infrastructure.tenancy import TenantScoped

    scoped = {
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, TenantScoped)
    }
    assert set(TENANT_TABLES) == scoped
    covered: set[str] = set()
    for name in (
        "0026_row_security",
        "0027_settings_per_company",
        "0039_device_contacts",
    ):
        path = Path(__file__).parents[1] / f"migrations/versions/{name}.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        covered |= set(module.TABLES)
    assert covered == scoped


async def test_background_work_runs_company_by_company(app):
    """for_each_company: each run sees only its company's rows; a suspended
    company is skipped; one company failing does not stop the next."""
    import pytest
    from sqlalchemy import func, select

    from relay.infrastructure.tenancy import (
        DEFAULT_TENANT_ID,
        TenantRow,
        current_tenant,
        ensure_default_tenant,
        for_each_company,
    )

    database = app.state.database
    other, paused = uuid4(), uuid4()
    async with database.session() as session:
        await ensure_default_tenant(session)
        session.add(TenantRow(id=other, name="Other", slug="other-co"))
        session.add(
            TenantRow(id=paused, name="Paused", slug="paused", status="SUSPENDED")
        )
        await session.commit()
    for company in (DEFAULT_TENANT_ID, other):
        async with database.session(company) as session:
            session.add(BranchRow(id=uuid4(), name=f"Extra {company.hex[:4]}"))
            await session.commit()

    async def look() -> tuple[object, int]:
        async with database.session() as session:
            count = await session.scalar(select(func.count()).select_from(BranchRow))
            return current_tenant(session), count

    seen = await for_each_company(database, look)
    assert {company for company, _ in seen} == {DEFAULT_TENANT_ID, other}
    assert dict(seen)[other] == 1  # its own branch only
    assert current_tenant() is None  # back to every company afterwards

    ran = []

    async def flaky() -> None:
        company = current_tenant()
        ran.append(company)
        if company == DEFAULT_TENANT_ID:
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await for_each_company(database, flaky)
    assert set(ran) == {DEFAULT_TENANT_ID, other}
