from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from relay.application.agent import AgentService
from relay.application.errors import AuthenticationFailed, Forbidden
from relay.domain.agent import DevicePrincipal
from relay.infrastructure.config import Settings
from relay.infrastructure.device_security import DeviceTokens
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import TenantRow, all_tenants, set_request_tenant
from relay.presentation.dependencies import bearer, unit_of_work


def agent_service(
    request: Request, uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)]
) -> AgentService:
    settings = cast(Settings, request.app.state.settings)
    return AgentService(
        uow,
        cast(DeviceTokens, request.app.state.device_tokens),
        challenge_minutes=settings.enrollment_expire_minutes,
        refresh_days=settings.device_refresh_expire_days,
        coalesce_seconds=settings.device_contact_coalesce_seconds,
    )


Service = Annotated[AgentService, Depends(agent_service)]


async def current_device(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    service: Service,
) -> DevicePrincipal:
    if credentials is None or len(credentials.credentials) > 4096:
        raise AuthenticationFailed("Device authentication required.")
    principal = await service.authenticate(credentials.credentials)
    # The phone works for its company only.
    session = cast(SqlUnitOfWork, service.uow).session
    company = await session.scalar(
        select(DeviceRow.tenant_id)
        .where(DeviceRow.id == principal.device_id)
        .execution_options(**all_tenants())
    )
    # A suspended company's phones stop until the platform owner resumes it.
    if company is not None and (
        await session.scalar(select(TenantRow.status).where(TenantRow.id == company))
    ) not in (None, "ACTIVE"):
        raise Forbidden("This company is suspended.")
    set_request_tenant(company)
    return principal


AuthenticatedDevice = Annotated[DevicePrincipal, Depends(current_device)]
