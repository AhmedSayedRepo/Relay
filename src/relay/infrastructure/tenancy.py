"""Companies (tenants), their branches, and who belongs to which.

One Relay server serves many companies; each company's data is walled off
from the others. Every business table carries ``tenant_id`` (``TenantScoped``)
and two rules keep the wall:

- Reads: while a session has a current company, every ORM query (and ORM
  UPDATE/DELETE) on a tenant table gets ``tenant_id = <current>`` added
  automatically, joins and relationship loads included. A query on a table
  without a tenant filter of its own is filtered all the same.
- Writes: a new row takes the session's company. A row written by a
  background job (no current company) takes its parent's company through its
  foreign keys (an OCR result its job's, a job its photo's, ...). A row that
  has neither is refused, so no row is ever written without a company.

The current company comes from the login (``current_user``) or the phone's
credential (``current_device``) for a request, and from
``Database.session(tenant_id)`` for a background job working for one company.
Background jobs that work across all companies open their sessions without
one, which reads all companies (as before companies existed).

Branches: a company has one or more branches. Devices, shifts and receipts
belong to one (``BranchScoped``); a receipt takes its phone's branch. While a
session has a current branch (the portal's chosen branch, ``X-Relay-Branch``),
receipts and shifts of other branches are left out the same way
(``BranchFiltered``). Devices are listed by branch on purpose, not by this
filter, so a bank-SMS phone still serves every branch.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Connection,
    Date,
    DateTime,
    ForeignKey,
    String,
    Uuid,
    event,
    false,
    func,
    inspect,
    literal,
    select,
    text,
    true,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    Mapped,
    ORMExecuteState,
    Session,
    declared_attr,
    mapped_column,
    with_loader_criteria,
)

from relay.infrastructure.database import Base

# Today's data (before companies) belongs to this company: AbuAfsa.
DEFAULT_TENANT_ID = UUID("a0b0a75a-0000-4000-8000-000000000001")
DEFAULT_TENANT_NAME = "AbuAfsa"
DEFAULT_TENANT_NAME_AR = "أبو عفصه"
DEFAULT_TENANT_SLUG = "abuafsa"
DEFAULT_BRANCH_ID = UUID("a0b0a75a-0000-4000-8000-000000000002")
DEFAULT_BRANCH_NAME = "Main branch"
DEFAULT_BRANCH_NAME_AR = "الفرع الرئيسي"

SESSION_KEY = "relay.tenant_id"
BRANCH_KEY = "relay.branch_id"
ALL_TENANTS = "relay_all_tenants"  # execution option: read across companies
ALL_BRANCHES = "relay_all_branches"  # execution option: this company, every branch

# The company of the request being handled (set at authentication).
_request_tenant: ContextVar[UUID | None] = ContextVar("relay_tenant", default=None)
# The branch the portal shows (none: all branches).
_request_branch: ContextVar[UUID | None] = ContextVar("relay_branch", default=None)


class TenantMissing(RuntimeError):
    """A tenant row was about to be written with no company to give it."""


class CrossTenantWrite(RuntimeError):
    """A row of another company was about to be written in this session."""


class TenantRow(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    name_ar: Mapped[str | None] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Billing (infrastructure.billing): no plan means no limits and no end.
    plan_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("plans.id", ondelete="SET NULL")
    )
    paid_until: Mapped[date | None] = mapped_column(Date)
    # Why it is suspended: "subscription" (not renewed) or "manual".
    suspended_reason: Mapped[str | None] = mapped_column(String(32))
    # How it works, set by the platform owner: "shift" (closed by the cashier
    # or at each branch's time) or "day" (one day per branch, closed by
    # itself at ``day_ends_at``, local "HH:MM"; none: midnight).
    period_mode: Mapped[str] = mapped_column(
        String(8), nullable=False, default="shift", server_default="shift"
    )
    day_ends_at: Mapped[str | None] = mapped_column(String(5))
    # Off: the subscription runs with no end date and no payments (the
    # platform owner's choice, e.g. a trial or a partner).
    billing_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # The language the portal opens in for its staff ("ar" or "en").
    default_language: Mapped[str] = mapped_column(
        String(2), nullable=False, default="ar", server_default="ar"
    )


class MembershipRow(Base):
    """A person in a company. One login can belong to several companies."""

    __tablename__ = "memberships"

    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TenantScoped:
    """A business table: each row belongs to one company."""

    # Columns (not foreign keys) that name a parent row in a tenant table,
    # for rows written without a current company: {"candidate_id": "..."}.
    __tenant_parents__: dict[str, str] = {}

    @declared_attr
    def tenant_id(cls) -> Mapped[UUID]:  # noqa: N805 - declared_attr
        return mapped_column(
            Uuid,
            ForeignKey("tenants.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )


class BranchRow(TenantScoped, Base):
    """A place where a company works. Shifts, their automatic close and
    their reports are per branch."""

    __tablename__ = "branches"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    name_ar: Mapped[str | None] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Africa/Cairo"
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # The automatic shift close: "HH:MM" local time (kept when switched off).
    close_at: Mapped[str | None] = mapped_column(String(5))
    close_on: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BranchScoped:
    """A row that belongs to one branch: devices, shifts, receipts."""

    @declared_attr
    def branch_id(cls) -> Mapped[UUID]:  # noqa: N805 - declared_attr
        return mapped_column(
            Uuid,
            ForeignKey("branches.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )


class BranchFiltered(BranchScoped):
    """A branch row left out while a session works for another branch."""


def current_tenant(session: Session | AsyncSession | None = None) -> UUID | None:
    """The company a session works for: its own, else the request's."""
    if session is not None:
        info = (
            session.info if isinstance(session, Session) else session.sync_session.info
        )
        if SESSION_KEY in info:
            return info[SESSION_KEY]  # type: ignore[no-any-return]
    return _request_tenant.get()


def current_branch(session: Session | AsyncSession | None = None) -> UUID | None:
    """The branch a session works for (none: all branches)."""
    if session is not None:
        info = (
            session.info if isinstance(session, Session) else session.sync_session.info
        )
        if BRANCH_KEY in info:
            return info[BRANCH_KEY]  # type: ignore[no-any-return]
    return _request_branch.get()


def set_request_tenant(tenant_id: UUID | None) -> None:
    _request_tenant.set(tenant_id)


def set_request_branch(branch_id: UUID | None) -> None:
    _request_branch.set(branch_id)


def reset_request_branch() -> Any:
    return _request_branch.set(None)


def restore_request_branch(token: Any) -> None:
    _request_branch.reset(token)


def reset_request_tenant() -> Any:
    """Clear the request's company; returns the token to restore it."""
    return _request_tenant.set(None)


def restore_request_tenant(token: Any) -> None:
    _request_tenant.reset(token)


def all_tenants() -> dict[str, bool]:
    """Execution options for a deliberate read across companies."""
    return {ALL_TENANTS: True}


def all_branches() -> dict[str, bool]:
    """Execution options for a deliberate read across this company's
    branches (bank SMS belong to the company, not one branch)."""
    return {ALL_BRANCHES: True}


# Row Level Security (row_security): PostgreSQL is told each transaction's
# company too, so it hides other companies' rows even from a raw query.
_TOLD = "relay.told_tenant"  # connection.info: the company told in this transaction


def _tell(connection: Connection, tenant: str) -> None:
    if connection.info.get(_TOLD) == tenant:
        return
    # Local to the transaction: it ends with it, the pooled connection forgets.
    connection.execute(
        text("SELECT set_config('relay.tenant_id', :tenant, true)"), {"tenant": tenant}
    )
    connection.info[_TOLD] = tenant


@event.listens_for(Session, "after_begin")
def _tell_on_begin(session: Session, _transaction: Any, connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.info[_TOLD] = ""  # a new transaction starts without a company
    tenant = current_tenant(session)
    if tenant is not None:
        _tell(connection, str(tenant))


def _tell_for(state: ORMExecuteState) -> None:
    session = state.session
    if session.get_bind().dialect.name != "postgresql":
        return
    tenant = (
        None if state.execution_options.get(ALL_TENANTS) else current_tenant(session)
    )
    _tell(session.connection(), "" if tenant is None else str(tenant))


@event.listens_for(Session, "do_orm_execute")
def _only_this_tenant(state: ORMExecuteState) -> None:
    # The company may be set after the transaction began (sign-in), or a read
    # may be across companies on purpose: tell PostgreSQL before each query.
    _tell_for(state)
    if state.execution_options.get(ALL_TENANTS):
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    tenant = current_tenant(state.session)
    if tenant is not None:
        state.statement = state.statement.options(
            with_loader_criteria(
                TenantScoped,
                lambda cls: cls.tenant_id == tenant,
                include_aliases=True,
            )
        )
    branch = current_branch(state.session)
    if branch is not None and not state.execution_options.get(ALL_BRANCHES):
        state.statement = state.statement.options(
            with_loader_criteria(
                BranchFiltered,
                lambda cls: cls.branch_id == branch,
                include_aliases=True,
            )
        )


def _class_of_table(kind: type = TenantScoped) -> dict[str, type]:
    return {
        str(getattr(mapper.local_table, "name", "")): mapper.class_
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, kind)
    }


def _key(row: Any) -> list[str]:
    mapper: Any = inspect(row).mapper
    return [str(part) for part in mapper.primary_key_from_instance(row)]


def _parent_tenant(
    session: Session, row: Any, classes: dict[str, type], field: str = "tenant_id"
) -> UUID | None:
    """The company (or ``field``) of a row this row points to, if any yet."""
    mapper = inspect(row).mapper
    links: list[tuple[str, str]] = list(
        getattr(type(row), "__tenant_parents__", {}).items()
    )
    for prop in mapper.column_attrs:
        for column in prop.columns:
            for key in column.foreign_keys:
                links.append((prop.key, key.column.table.name))
    for attribute, table in links:
        parent_class = classes.get(table)
        value = getattr(row, attribute, None)
        if parent_class is None or value is None:
            continue
        # A parent written in this same flush is not in the database yet.
        parent: Any = next(
            (
                new
                for new in session.new
                if isinstance(new, parent_class) and _key(new) == [str(value)]
            ),
            None,
        )
        if parent is None:
            options: dict[str, Any] = {ALL_TENANTS: True}
            parent = session.get(parent_class, value, execution_options=options)
        found = getattr(parent, field, None) if parent is not None else None
        if found is not None:
            return found  # type: ignore[no-any-return]
    return None


@event.listens_for(Session, "before_flush")
def _stamp(session: Session, _context: Any, _instances: Any) -> None:
    _stamp_tenant(session)
    _stamp_branch(session)


def _stamp_tenant(session: Session) -> None:
    tenant = current_tenant(session)
    new = [row for row in session.new if isinstance(row, TenantScoped)]
    if tenant is not None:
        for row in new:
            if row.tenant_id is None:
                row.tenant_id = tenant
            elif row.tenant_id != tenant:
                raise CrossTenantWrite(type(row).__name__)
        return
    pending = [row for row in new if row.tenant_id is None]
    if not pending:
        return
    classes = _class_of_table()
    with session.no_autoflush:
        progress = True
        while pending and progress:
            progress = False
            for row in list(pending):
                found = _parent_tenant(session, row, classes)
                if found is not None:
                    row.tenant_id = found
                    pending.remove(row)
                    progress = True
    if pending:
        raise TenantMissing(", ".join(sorted({type(row).__name__ for row in pending})))


def _stamp_branch(session: Session) -> None:
    """A new branch row takes its parent's branch (a receipt its phone's),
    else the session's branch, else its company's first branch."""
    pending = [
        row
        for row in session.new
        if isinstance(row, BranchScoped) and row.branch_id is None
    ]
    if not pending:
        return
    classes = _class_of_table(BranchScoped)
    branch = current_branch(session)
    with session.no_autoflush:
        for row in pending:
            found = _parent_tenant(session, row, classes, "branch_id")
            if found is None:
                found = branch
            if found is None:
                found = session.scalar(
                    select(BranchRow.id)
                    .where(BranchRow.tenant_id == getattr(row, "tenant_id", None))
                    .order_by(
                        BranchRow.active.desc(), BranchRow.created_at, BranchRow.id
                    )
                    .limit(1),
                    execution_options=all_tenants(),
                )
            if found is None:
                raise TenantMissing(f"{type(row).__name__} (no branch)")
            row.branch_id = found


async def ensure_default_tenant(session: AsyncSession) -> None:
    """The company today's data belongs to (made by migration 0023; here for a
    database made from the models, as tests do)."""
    if await session.get(TenantRow, DEFAULT_TENANT_ID) is not None:
        return
    session.add(
        TenantRow(
            id=DEFAULT_TENANT_ID,
            name=DEFAULT_TENANT_NAME,
            name_ar=DEFAULT_TENANT_NAME_AR,
            slug=DEFAULT_TENANT_SLUG,
            status="ACTIVE",
            created_at=datetime.now(UTC),
        )
    )
    # Flush the company first: with no relationship between the two rows,
    # the order of one flush is not promised, and PostgreSQL checks the key.
    await session.flush()
    session.add(
        BranchRow(
            id=DEFAULT_BRANCH_ID,
            tenant_id=DEFAULT_TENANT_ID,
            name=DEFAULT_BRANCH_NAME,
            name_ar=DEFAULT_BRANCH_NAME_AR,
            timezone="Africa/Cairo",
            active=True,
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()


async def branches_of(session: AsyncSession) -> list[BranchRow]:
    """The session's company's branches, oldest first."""
    rows = await session.scalars(
        select(BranchRow).order_by(BranchRow.created_at, BranchRow.id)
    )
    return list(rows)


async def shift_branch(session: AsyncSession) -> UUID | None:
    """The branch shift actions work on: the chosen one, else the company's
    only active branch. None: several branches and none chosen."""
    chosen = current_branch(session)
    if chosen is not None:
        return chosen
    active = [row.id for row in await branches_of(session) if row.active]
    return active[0] if len(active) == 1 else None


async def bind_branch(session: AsyncSession, branch_id: UUID) -> BranchRow | None:
    """Make a session work for one branch (and its company), as a
    background job reporting on that branch does."""
    row = await session.get(BranchRow, branch_id, execution_options=all_tenants())
    if row is not None:
        session.sync_session.info[SESSION_KEY] = row.tenant_id
        session.sync_session.info[BRANCH_KEY] = row.id
    return row


async def bind_company(session: AsyncSession, tenant_id: UUID) -> None:
    """Make a session work for one company from here on (a new company being
    set up, an invite being accepted), PostgreSQL told at once so the next
    write is checked against it."""
    session.sync_session.info[SESSION_KEY] = tenant_id
    session.sync_session.info.pop(BRANCH_KEY, None)
    await session.execute(select(literal(1)))


async def across_companies(session: AsyncSession) -> None:
    """The platform owner's requests manage every company: no company filter,
    and PostgreSQL told none, so its row security lets them through."""
    session.sync_session.info[SESSION_KEY] = None
    session.sync_session.info.pop(BRANCH_KEY, None)
    await session.execute(select(literal(1)))


def unbind(session: AsyncSession) -> None:
    """Undo ``bind_branch``: back to all companies and branches."""
    session.sync_session.info.pop(SESSION_KEY, None)
    session.sync_session.info.pop(BRANCH_KEY, None)


async def tenants_of(session: AsyncSession, user_id: UUID) -> list[UUID]:
    """The companies a person belongs to, oldest membership first."""
    rows = await session.scalars(
        select(MembershipRow.tenant_id)
        .join(TenantRow, TenantRow.id == MembershipRow.tenant_id)
        .where(MembershipRow.user_id == user_id, TenantRow.status == "ACTIVE")
        .order_by(MembershipRow.created_at, MembershipRow.tenant_id)
    )
    return list(rows)


async def active_tenants(session: AsyncSession) -> list[UUID]:
    rows = await session.scalars(
        select(TenantRow.id)
        .where(TenantRow.status == "ACTIVE")
        .order_by(TenantRow.created_at)
    )
    return list(rows)


async def for_each_company[T](
    database: Any, action: Callable[[], Awaitable[T]]
) -> list[T]:
    """Run a background job's ``action`` once for each active company, its
    sessions working for that company only (the ORM filter and PostgreSQL's
    wall both apply), as a request does. A company that fails does not stop
    the others; the first failure is raised once all have run."""
    async with database.session() as session:
        companies = await active_tenants(session)
    results: list[T] = []
    failure: Exception | None = None
    for company in companies:
        token = _request_tenant.set(company)
        try:
            results.append(await action())
        except Exception as error:  # noqa: BLE001 - raised after the others
            failure = failure or error
        finally:
            _request_tenant.reset(token)
    if failure is not None:
        raise failure
    return results
