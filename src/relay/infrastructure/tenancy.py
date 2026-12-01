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
"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    String,
    Uuid,
    event,
    func,
    inspect,
    select,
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
ALL_TENANTS = "relay_all_tenants"  # execution option: read across companies

# The company of the request being handled (set at authentication).
_request_tenant: ContextVar[UUID | None] = ContextVar("relay_tenant", default=None)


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


class BranchRow(Base):
    __tablename__ = "branches"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    name_ar: Mapped[str | None] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Africa/Cairo"
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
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


def current_tenant(session: Session | AsyncSession | None = None) -> UUID | None:
    """The company a session works for: its own, else the request's."""
    if session is not None:
        info = (
            session.info if isinstance(session, Session) else session.sync_session.info
        )
        if SESSION_KEY in info:
            return info[SESSION_KEY]  # type: ignore[no-any-return]
    return _request_tenant.get()


def set_request_tenant(tenant_id: UUID | None) -> None:
    _request_tenant.set(tenant_id)


def reset_request_tenant() -> Any:
    """Clear the request's company; returns the token to restore it."""
    return _request_tenant.set(None)


def restore_request_tenant(token: Any) -> None:
    _request_tenant.reset(token)


def all_tenants() -> dict[str, bool]:
    """Execution options for a deliberate read across companies."""
    return {ALL_TENANTS: True}


@event.listens_for(Session, "do_orm_execute")
def _only_this_tenant(state: ORMExecuteState) -> None:
    if state.execution_options.get(ALL_TENANTS):
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    tenant = current_tenant(state.session)
    if tenant is None:
        return
    state.statement = state.statement.options(
        with_loader_criteria(
            TenantScoped,
            lambda cls: cls.tenant_id == tenant,
            include_aliases=True,
        )
    )


def _class_of_table() -> dict[str, type]:
    return {
        str(getattr(mapper.local_table, "name", "")): mapper.class_
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, TenantScoped)
    }


def _key(row: Any) -> list[str]:
    mapper: Any = inspect(row).mapper
    return [str(part) for part in mapper.primary_key_from_instance(row)]


def _parent_tenant(session: Session, row: Any, classes: dict[str, type]) -> UUID | None:
    """The company of a tenant row this row points to, if any yet."""
    mapper = inspect(row).mapper
    links: list[tuple[str, str]] = list(type(row).__tenant_parents__.items())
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
        if parent is not None and parent.tenant_id is not None:
            return parent.tenant_id  # type: ignore[no-any-return]
    return None


@event.listens_for(Session, "before_flush")
def _stamp_tenant(session: Session, _context: Any, _instances: Any) -> None:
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
