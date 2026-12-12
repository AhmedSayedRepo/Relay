"""Operator accounts: admins add, change and remove users.

A login is one person, and one person can work for several companies, so a
company admin changes only people who belong to their company alone; the
platform owner's account is never theirs to change. Someone given the
user-management permission who is not an admin cannot hand out more access
than they have.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from relay.application.account_recovery_ports import RecoveryRepository
from relay.application.errors import Conflict, NotFound
from relay.application.ports import PasswordHasher, UnitOfWork
from relay.domain.permissions import clean, granted
from relay.domain.users import Role, User

MIN_PASSWORD = 12

SHARED_LOGIN = (
    "This person also uses Relay in another company; only the platform owner "
    "can change their account."
)
OWNER_ACCOUNT = "The platform owner's account cannot be changed here."
ADMINS_ONLY = "Only an admin can give admin access or change an admin."
OWN_ACCESS = "You cannot change your own access."
MORE_THAN_YOURS = "You cannot give access you do not have yourself."
OWN_PASSWORD = "Change your own password from your account page."


class UserAdminUnitOfWork(UnitOfWork, Protocol):
    @property
    def recovery(self) -> RecoveryRepository: ...


class UserAdminService:
    def __init__(self, uow: UserAdminUnitOfWork, passwords: PasswordHasher) -> None:
        self.uow = uow
        self.passwords = passwords

    async def list(self) -> list[User]:
        return await self.uow.users.list_all()

    async def create(
        self, email: str, role: Role, password: str, actor: User | None = None
    ) -> User:
        if actor is not None and actor.role != Role.ADMIN:
            if role == Role.ADMIN:
                raise Conflict(ADMINS_ONLY)
            if not granted(role, None) <= granted(actor.role, actor.permissions):
                raise Conflict(MORE_THAN_YOURS)
        if not MIN_PASSWORD <= len(password) <= 1024:
            raise Conflict("Password must contain 12 to 1024 characters.")
        user = User(
            id=uuid4(),
            email=email.strip().lower(),
            password_hash=await self.passwords.hash(password),
            is_active=True,
            created_at=datetime.now(UTC),
            role=role,
        )
        await self.uow.users.add(user)
        await self.uow.commit()
        return user

    async def update(
        self,
        actor: User,
        user_id: UUID,
        *,
        role: Role | None = None,
        is_active: bool | None = None,
        password: str | None = None,
        permissions: Mapping[str, bool] | None = None,
    ) -> User:
        target = await self._get(user_id)
        if target.id == actor.id and password is not None:
            # Your own password changes only where the current one is asked
            # for (POST /auth/password): a stolen token must not set one.
            raise Conflict(OWN_PASSWORD)
        await self._may_change(actor, target)
        if actor.role != Role.ADMIN:
            self._within_own_access(actor, target, role, permissions)
        if target.id == actor.id and (
            (role is not None and role != Role.ADMIN) or is_active is False
        ):
            raise Conflict("You cannot remove your own admin access.")
        losing_admin = target.role == Role.ADMIN and target.is_active
        if losing_admin and (
            (role is not None and role != Role.ADMIN) or is_active is False
        ):
            await self._keep_an_admin()
        if password is not None:
            if not MIN_PASSWORD <= len(password) <= 1024:
                raise Conflict("Password must contain 12 to 1024 characters.")
            await self.uow.users.set_password(
                target.id, await self.passwords.hash(password)
            )
            # A reset link sent earlier must not set yet another password.
            await self.uow.recovery.close_reset_tokens(target.id, datetime.now(UTC))
        await self.uow.users.update(
            target.id, role=role, is_active=is_active, permissions=permissions
        )
        await self.uow.commit()
        return await self._get(user_id)

    async def delete(self, actor: User, user_id: UUID) -> bool:
        target = await self._get(user_id)
        if target.id == actor.id:
            raise Conflict("You cannot delete your own account.")
        if await self.uow.users.is_platform_owner(target.id):
            raise Conflict(OWNER_ACCOUNT)
        if actor.role != Role.ADMIN:
            self._within_own_access(actor, target, None, None)
        if target.role == Role.ADMIN and target.is_active:
            await self._keep_an_admin()
        if await self.uow.users.other_companies(target.id):
            # Their login stays for the other companies: leave this one only.
            await self.uow.users.leave_company(target.id)
            await self.uow.commit()
            return True
        removed = await self.uow.users.delete(target.id)
        await self.uow.commit()
        return removed

    async def _may_change(self, actor: User, target: User) -> None:
        """Password, role, status and permissions belong to the login, which
        every company the person works for shares."""
        if target.id == actor.id or await self.uow.users.is_platform_owner(actor.id):
            return
        if await self.uow.users.is_platform_owner(target.id):
            raise Conflict(OWNER_ACCOUNT)
        if await self.uow.users.other_companies(target.id):
            raise Conflict(SHARED_LOGIN)

    @staticmethod
    def _within_own_access(
        actor: User,
        target: User,
        role: Role | None,
        permissions: Mapping[str, bool] | None,
    ) -> None:
        if target.role == Role.ADMIN or role == Role.ADMIN:
            raise Conflict(ADMINS_ONLY)
        if target.id == actor.id and (role is not None or permissions is not None):
            raise Conflict(OWN_ACCESS)
        have = granted(actor.role, actor.permissions)
        if any(value and key not in have for key, value in clean(permissions).items()):
            raise Conflict(MORE_THAN_YOURS)
        if role is not None and not granted(role, target.permissions) <= have:
            raise Conflict(MORE_THAN_YOURS)
        # Nor take over someone with more access: their password, status
        # and access are theirs, or an admin's, to change.
        if not granted(target.role, target.permissions) <= have:
            raise Conflict(MORE_THAN_YOURS)

    async def _get(self, user_id: UUID) -> User:
        user = await self.uow.users.get(user_id)
        if user is None or "#deleted-" in user.email:
            raise NotFound("User not found.")
        return user

    async def _keep_an_admin(self) -> None:
        if await self.uow.users.active_admin_count() <= 1:
            raise Conflict("Relay needs at least one active admin.")
