from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, MetaData, text
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from relay.infrastructure.config import Settings
from relay.infrastructure.row_security import use_role


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class _SqliteUtcDateTime(SQLITE_DATETIME):
    """SQLite keeps no time zone: it stores a datetime's wall-clock time. Store
    aware values in UTC, as PostgreSQL compares them, so a Cairo-time bound
    (such as Cairo midnight) is not read as UTC and shifted by two hours."""

    def bind_processor(self, dialect: Any) -> Callable[[Any], Any] | None:
        process = super().bind_processor(dialect)

        def convert(value: Any) -> Any:
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone(UTC)
            return process(value) if process else value

        return convert


class Database:
    def __init__(self, settings: Settings) -> None:
        url = settings.database_url.get_secret_value()
        if url.startswith("sqlite"):
            self.engine = create_async_engine(url, echo=False, hide_parameters=True)
            dialect = self.engine.dialect
            dialect.colspecs = {**dialect.colspecs, DateTime: _SqliteUtcDateTime}
        else:
            self.engine = create_async_engine(
                url,
                echo=False,
                hide_parameters=True,
                pool_pre_ping=True,
                pool_size=settings.db_pool_size,
                max_overflow=settings.db_max_overflow,
                pool_timeout=settings.db_pool_timeout_seconds,
                connect_args={
                    "timeout": settings.readiness_timeout_seconds,
                    "command_timeout": 30,
                },
            )
            if settings.db_role:
                use_role(self.engine, settings.db_role)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(
        self, tenant_id: Any = None, branch_id: Any = None
    ) -> AsyncIterator[AsyncSession]:
        """A session; with ``tenant_id`` it reads and writes only that company's
        rows (see tenancy), and with ``branch_id`` only that branch's receipts
        and shifts. Without, it works for the request's company and branch,
        or for all of them in a background job."""
        async with self.session_factory() as session:
            if tenant_id is not None:
                session.sync_session.info["relay.tenant_id"] = tenant_id
            if branch_id is not None:
                session.sync_session.info["relay.branch_id"] = branch_id
            try:
                yield session
            finally:
                await session.rollback()

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.engine.dispose()
