from collections.abc import AsyncIterator
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from relay.application.auth import AuthService
from relay.application.devices import DeviceService
from relay.application.errors import AuthenticationFailed, Forbidden
from relay.domain.permissions import allowed
from relay.domain.users import User
from relay.infrastructure.database import Database
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.security import Argon2Passwords, JwtTokens
from relay.infrastructure.tenancy import (
    BranchRow,
    MembershipRow,
    all_tenants,
    set_request_branch,
    set_request_tenant,
    tenants_of,
)

bearer = HTTPBearer(auto_error=False)


async def unit_of_work(request: Request) -> AsyncIterator[SqlUnitOfWork]:
    database = cast(Database, request.app.state.database)
    async with database.session() as session:
        yield SqlUnitOfWork(session)


def auth_service(
    request: Request, uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)]
) -> AuthService:
    return AuthService(
        uow,
        cast(Argon2Passwords, request.app.state.passwords),
        cast(JwtTokens, request.app.state.tokens),
    )


def device_service(
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> DeviceService:
    return DeviceService(uow)


async def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    service: Annotated[AuthService, Depends(auth_service)],
) -> User:
    if credentials is None or len(credentials.credentials) > 4096:
        raise AuthenticationFailed("Authentication required.")
    user = await service.current_user(credentials.credentials)
    await _signed_in(request, service, credentials.credentials)
    await _use_company(request, service, user)
    root = str(request.scope.get("root_path") or "")
    path = request.url.path.removeprefix(root) if root else request.url.path
    if not allowed(user.role, request.method, path, user.permissions):
        raise Forbidden("You do not have permission for this.")
    return user


async def _signed_in(request: Request, service: AuthService, token: str) -> None:
    """A token tied to a sign-in ends when that sign-in signs out."""
    from relay.infrastructure.models import RevokedSessionRow

    tokens = cast(JwtTokens, request.app.state.tokens)
    found = tokens.access_session(token)
    if found is None:
        return
    session = cast(SqlUnitOfWork, service.uow).session
    if await session.get(RevokedSessionRow, found[0]) is not None:
        raise AuthenticationFailed("Session expired.")


async def _use_company(request: Request, service: AuthService, user: User) -> None:
    """This request works for one of the person's companies: the one named in
    the X-Relay-Tenant header, else their first."""
    session = cast(SqlUnitOfWork, service.uow).session
    companies = await tenants_of(session, user.id)
    asked = request.headers.get("x-relay-tenant")
    if asked:
        try:
            chosen = UUID(asked)
        except ValueError as error:
            raise Forbidden("You do not belong to that company.") from error
        if chosen not in companies:
            raise Forbidden("You do not belong to that company.")
    elif companies:
        chosen = companies[0]
    else:
        member = await session.scalar(
            select(MembershipRow.tenant_id).where(MembershipRow.user_id == user.id)
        )
        if member is not None:
            raise Forbidden("Your company is suspended.")
        raise Forbidden("Your account is not in any company yet.")
    set_request_tenant(chosen)
    # The branch the portal shows (none: all branches).
    branch = request.headers.get("x-relay-branch")
    if branch:
        try:
            branch_id = UUID(branch)
        except ValueError as error:
            raise Forbidden("That branch is not in this company.") from error
        found = await session.scalar(
            select(BranchRow.id).where(
                BranchRow.id == branch_id, BranchRow.tenant_id == chosen
            ),
            execution_options=all_tenants(),
        )
        if found is None:
            raise Forbidden("That branch is not in this company.")
        set_request_branch(branch_id)


AuthenticatedUser = Annotated[User, Depends(current_user)]
