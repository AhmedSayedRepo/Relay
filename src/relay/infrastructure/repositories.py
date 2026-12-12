from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from relay.application.errors import Conflict
from relay.domain.devices import Device, DeviceStatus
from relay.domain.permissions import clean
from relay.domain.users import Role, User
from relay.infrastructure.agent_models import ConfigurationRow
from relay.infrastructure.agent_repository import SqlAgentRepository
from relay.infrastructure.binary_repository import SqlBinaryRepository
from relay.infrastructure.datetime_utils import aware
from relay.infrastructure.event_models import RawEventRow
from relay.infrastructure.event_repository import SqlEventRepository
from relay.infrastructure.models import DeviceRow, UserRow
from relay.infrastructure.operations_repository import SqlOperationsRepository
from relay.infrastructure.processing_repository import SqlProcessingRepository
from relay.infrastructure.recovery_repository import SqlRecoveryRepository
from relay.infrastructure.sms_verification_models import SmsSourceLinkRow
from relay.infrastructure.sms_verification_repository import (
    SqlSmsVerificationRepository,
)
from relay.infrastructure.tenancy import (
    DEFAULT_TENANT_ID,
    MembershipRow,
    current_tenant,
    ensure_default_tenant,
)
from relay.infrastructure.training_models import TrainingExampleRow
from relay.infrastructure.training_repository import SqlTrainingRepository


def to_user(row: UserRow) -> User:
    return User(
        row.id,
        row.email,
        row.password_hash,
        row.is_active,
        aware(row.created_at),
        Role(row.role) if row.role in Role.__members__ else Role.VIEWER,
        clean(row.permissions),
    )


def to_device(row: DeviceRow) -> Device:
    return Device(
        row.id,
        row.external_device_id,
        row.name,
        row.platform,
        row.app_version,
        row.status,
        aware(row.created_at),
        aware(row.updated_at),
        aware(row.last_seen_at) if row.last_seen_at else None,
        row.branch_id,
    )


async def flush_unique(session: AsyncSession, *, constraint: str, column: str) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        # Handle only the known uniqueness constraint, not arbitrary integrity failures.
        original = exc.orig
        sqlstate = getattr(original, "sqlstate", None)
        postgres_duplicate = sqlstate == "23505" and constraint in str(original)
        sqlite_duplicate = str(original) == f"UNIQUE constraint failed: {column}"
        await session.rollback()
        if postgres_duplicate or sqlite_duplicate:
            raise Conflict("The unique identifier is already registered.") from None
        raise


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_email(self, email: str) -> User | None:
        row = await self.session.scalar(select(UserRow).where(UserRow.email == email))
        return to_user(row) if row else None

    async def get(self, user_id: UUID) -> User | None:
        row = await self.session.get(UserRow, user_id)
        company = current_tenant(self.session)
        if row is not None and company is not None:
            # Within a company's request, only its own people.
            member = await self.session.get(MembershipRow, (user_id, company))
            if member is None:
                return None
        return to_user(row) if row else None

    async def add(self, user: User) -> None:
        self.session.add(
            UserRow(
                id=user.id,
                email=user.email,
                password_hash=user.password_hash,
                is_active=user.is_active,
                created_at=user.created_at,
                role=user.role.value,
            )
        )
        await flush_unique(
            self.session, constraint="uq_users_email", column="users.email"
        )
        # A new person joins the company of whoever adds them (the company
        # today's data belongs to for the first administrator).
        company = current_tenant(self.session)
        if company is None:
            await ensure_default_tenant(self.session)
            company = DEFAULT_TENANT_ID
        self.session.add(
            MembershipRow(
                user_id=user.id,
                tenant_id=company,
                role=user.role.value,
                created_at=user.created_at,
            )
        )
        await self.session.flush()

    async def list_all(self) -> list[User]:
        query = select(UserRow).where(UserRow.deleted_at.is_(None))
        company = current_tenant(self.session)
        if company is not None:
            # People are listed by the company they belong to.
            query = query.join(
                MembershipRow,
                (MembershipRow.user_id == UserRow.id)
                & (MembershipRow.tenant_id == company),
            )
        rows = await self.session.scalars(query.order_by(UserRow.email))
        return [to_user(row) for row in rows]

    async def update(
        self,
        user_id: UUID,
        *,
        role: Role | None = None,
        is_active: bool | None = None,
        permissions: Mapping[str, bool] | None = None,
    ) -> None:
        values: dict[str, object] = {}
        if role is not None:
            values["role"] = role.value
        if permissions is not None:
            values["permissions"] = clean(permissions)
        if is_active is not None:
            values["is_active"] = is_active
        if values:
            await self.session.execute(
                update(UserRow).where(UserRow.id == user_id).values(**values)
            )

    async def active_admin_count(self) -> int:
        """Active admins: of this company within a company's request."""
        query = (
            select(func.count())
            .select_from(UserRow)
            .where(
                UserRow.is_active.is_(True),
                UserRow.deleted_at.is_(None),
                UserRow.role == Role.ADMIN.value,
            )
        )
        company = current_tenant(self.session)
        if company is not None:
            query = query.join(
                MembershipRow,
                (MembershipRow.user_id == UserRow.id)
                & (MembershipRow.tenant_id == company),
            )
        return int(await self.session.scalar(query) or 0)

    async def other_companies(self, user_id: UUID) -> int:
        """How many companies, besides this request's, the login belongs to."""
        query = (
            select(func.count())
            .select_from(MembershipRow)
            .where(MembershipRow.user_id == user_id)
        )
        company = current_tenant(self.session)
        if company is not None:
            query = query.where(MembershipRow.tenant_id != company)
        return int(await self.session.scalar(query) or 0)

    async def is_platform_owner(self, user_id: UUID) -> bool:
        from relay.infrastructure.platform import is_platform_owner

        return is_platform_owner(await self.session.get(UserRow, user_id))

    async def leave_company(self, user_id: UUID) -> None:
        """Take the login out of this request's company only."""
        company = current_tenant(self.session)
        if company is None:
            return
        await self.session.execute(
            delete(MembershipRow).where(
                MembershipRow.user_id == user_id, MembershipRow.tenant_id == company
            )
        )

    async def delete(self, user_id: UUID) -> bool:
        """Remove a user; one with review history is hidden and disabled
        instead, and their email freed. Returns True when fully removed."""
        row = await self.session.get(UserRow, user_id)
        if row is None:
            return True
        try:
            async with self.session.begin_nested():
                await self.session.delete(row)
            return True
        except IntegrityError:
            row = await self.session.get(UserRow, user_id)
            if row is None:
                return True
            row.is_active = False
            row.deleted_at = datetime.now(UTC)
            row.email = f"{row.email}#deleted-{str(row.id)[:8]}"[:254]
            return False

    async def disable(self, user_id: UUID) -> None:
        await self.session.execute(
            update(UserRow).where(UserRow.id == user_id).values(is_active=False)
        )

    async def set_password(self, user_id: UUID, password_hash: str) -> None:
        await self.session.execute(
            update(UserRow)
            .where(UserRow.id == user_id)
            .values(password_hash=password_hash)
        )

    async def list_active(self) -> list[User]:
        rows = await self.session.scalars(
            select(UserRow).where(UserRow.is_active.is_(True)).order_by(UserRow.email)
        )
        return [to_user(row) for row in rows]


class SqlDeviceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, device_id: UUID, *, for_update: bool = False) -> Device | None:
        query = select(DeviceRow).where(DeviceRow.id == device_id)
        if for_update:
            query = query.with_for_update()
        row = await self.session.scalar(query)
        return to_device(row) if row else None

    async def list(self, *, limit: int, offset: int) -> list[Device]:
        rows = await self.session.scalars(
            select(DeviceRow)
            .where(DeviceRow.deleted_at.is_(None))
            .order_by(DeviceRow.created_at, DeviceRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [to_device(row) for row in rows]

    async def remove(self, device_id: UUID) -> bool:
        """Delete a device. One that collected receipts, images or SMS is
        hidden instead so its evidence stays. True when fully removed."""
        row = await self.session.get(DeviceRow, device_id)
        if row is None:
            return True
        await self.session.execute(
            delete(SmsSourceLinkRow).where(
                or_(
                    SmsSourceLinkRow.receipt_device_id == device_id,
                    SmsSourceLinkRow.sms_device_id == device_id,
                )
            )
        )
        evidence = await self.session.scalar(
            select(RawEventRow.id).where(RawEventRow.device_id == device_id).limit(1)
        )
        if evidence is None:
            # Training examples would go with the device but leave their
            # images on disk: keep it hidden until they are deleted on purpose.
            evidence = await self.session.scalar(
                select(TrainingExampleRow.id)
                .where(TrainingExampleRow.device_id == device_id)
                .limit(1)
            )
        if evidence is None:
            try:
                async with self.session.begin_nested():
                    await self.session.delete(row)
                return True
            except IntegrityError:
                row = await self.session.get(DeviceRow, device_id)
                if row is None:
                    return True
        now = datetime.now(UTC)
        row.deleted_at = now
        row.updated_at = now
        row.status = DeviceStatus.DISABLED  # enrollment refuses a disabled one
        suffix = f"#deleted-{str(row.id)[:8]}"
        row.external_device_id = row.external_device_id[: 128 - len(suffix)] + suffix
        return False

    async def name_in_use(self, name: str, exclude: UUID | None = None) -> bool:
        query = select(DeviceRow.id).where(
            func.lower(func.trim(DeviceRow.name)) == name.strip().lower(),
            DeviceRow.status != DeviceStatus.DISABLED,
        )
        if exclude is not None:
            query = query.where(DeviceRow.id != exclude)
        return await self.session.scalar(query.limit(1)) is not None

    async def add(self, device: Device) -> None:
        self.session.add(
            DeviceRow(
                id=device.id,
                external_device_id=device.external_device_id,
                name=device.name,
                platform=device.platform,
                app_version=device.app_version,
                status=device.status,
                created_at=device.created_at,
                updated_at=device.updated_at,
                last_seen_at=device.last_seen_at,
                branch_id=device.branch_id,
            )
        )
        await flush_unique(
            self.session,
            constraint="uq_devices_external_device_id",
            column="devices.external_device_id",
        )
        self.session.add(
            ConfigurationRow(
                device_id=device.id, version=1, schema_version=1, settings={}
            )
        )
        await self.session.flush()

    async def save(self, device: Device) -> None:
        await self.session.execute(
            update(DeviceRow)
            .where(DeviceRow.id == device.id)
            .values(
                name=device.name,
                status=device.status,
                app_version=device.app_version,
                updated_at=device.updated_at,
                **({"branch_id": device.branch_id} if device.branch_id else {}),
            )
        )


class SqlUnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = SqlUserRepository(session)
        self.devices = SqlDeviceRepository(session)
        self.agents = SqlAgentRepository(session)
        self.events = SqlEventRepository(session)
        self.binaries = SqlBinaryRepository(session)
        self.processing = SqlProcessingRepository(session)
        self.operations = SqlOperationsRepository(session)
        self.training = SqlTrainingRepository(session)
        self.sms_verification = SqlSmsVerificationRepository(session)
        self.recovery = SqlRecoveryRepository(session)

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()
