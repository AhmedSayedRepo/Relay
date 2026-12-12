from typing import Annotated, Any, cast
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field, SecretStr

from relay.application.account_recovery import AccountRecoveryService
from relay.application.auth import AuthService
from relay.application.errors import AuthenticationFailed
from relay.application.ports import AccessToken
from relay.domain.users import User
from relay.infrastructure.config import Settings
from relay.infrastructure.email_settings import env_config
from relay.infrastructure.mailer import SmtpMailer, send_quietly
from relay.infrastructure.platform import platform_mail
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.reset_email import reset_email_html
from relay.infrastructure.security import (
    REMEMBER_LIFETIME,
    Argon2Passwords,
    JwtTokens,
    password_fingerprint,
)
from relay.presentation.dependencies import (
    AuthenticatedUser,
    auth_service,
    bearer,
    unit_of_work,
)
from relay.presentation.schemas import (
    InputModel,
    LoginRequest,
    TokenResponse,
    UserResponse,
)
from relay.presentation.throttle import LoginThrottle
from relay.presentation.trusted_device import remember_device, trusted_device

router = APIRouter(prefix="/auth", tags=["Authentication"])

NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=1024)]
Uow = Annotated[SqlUnitOfWork, Depends(unit_of_work)]


async def outgoing_mailer(request: Request, uow: SqlUnitOfWork) -> Any:
    """The mailer for reset links: a test fake, else the platform's sender,
    else the server's SMTP settings (.env). None when email is off.

    Never a company's own sender: a reset link can be for anyone on the
    server, and a company admin can read what their Gmail sent."""
    if request.app.state.mailer is not None:
        return request.app.state.mailer
    settings = cast(Settings, request.app.state.settings)
    config = await platform_mail(uow.session, settings) or env_config(settings)
    return SmtpMailer(config) if config is not None else None


async def recovery_service(
    request: Request, uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)]
) -> AccountRecoveryService:
    settings = cast(Settings, request.app.state.settings)
    ready = bool(settings.operator_public_url) and (
        await outgoing_mailer(request, uow) is not None
    )
    return AccountRecoveryService(
        uow,
        cast(Argon2Passwords, request.app.state.passwords),
        public_url=settings.operator_public_url if ready else None,
        reset_minutes=settings.password_reset_minutes,
        reset_html=reset_email_html,
    )


Recovery = Annotated[AccountRecoveryService, Depends(recovery_service)]


class RecoveryOptionsResponse(BaseModel):
    email_reset: bool


class ResetRequest(InputModel):
    email: EmailStr = Field(max_length=254)


class ResetConfirmRequest(InputModel):
    token: str = Field(min_length=20, max_length=128)
    new_password: NewPassword


class PasswordChangeRequest(InputModel):
    current_password: SecretStr = Field(min_length=1, max_length=1024)
    new_password: NewPassword


SESSION_COOKIE = "relay_session"


def _client(request: Request) -> str:
    """The caller's address. Behind Caddy the backend is not reachable
    directly, and Caddy puts the real address last in X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    last = forwarded.rsplit(",", 1)[-1].strip()
    if last and len(last) <= 64:
        return last
    return request.client.host if request.client else "unknown"


def _fingerprint(password_hash: str) -> str:
    return password_fingerprint(password_hash)


def _set_session(
    request: Request,
    response: Response,
    user_id: UUID,
    password_hash: str,
    remember: bool = False,
    sid: UUID | None = None,
) -> None:
    settings = cast(Settings, request.app.state.settings)
    tokens = cast(JwtTokens, request.app.state.tokens)
    response.set_cookie(
        SESSION_COOKIE,
        tokens.issue_session(user_id, _fingerprint(password_hash), remember, sid),
        # Without "remember me" the cookie ends with the browser session.
        max_age=int(REMEMBER_LIFETIME.total_seconds()) if remember else None,
        httponly=True,
        secure=settings.app_env == "production",
        samesite="strict",
        path="/api/v1/auth",
    )


def _token_response(token: AccessToken) -> TokenResponse:
    return TokenResponse(
        access_token=token.access_token,
        token_type=token.token_type,
        expires_in=token.expires_in,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(auth_service)],
) -> TokenResponse:
    throttle = cast(LoginThrottle, request.app.state.login_throttle)
    email, client = str(body.email), _client(request)
    device = trusted_device(request, email)
    wait = throttle.retry_after(email, client, device)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-in attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    try:
        sid = uuid4()  # the sign-in: its cookie and access tokens share it
        token = await service.login(email, body.password.get_secret_value(), sid)
    except AuthenticationFailed:
        throttle.failed(email, client, device)
        raise
    throttle.succeeded(email, client, device)
    remember_device(request, response, email)
    user = await service.uow.users.get_by_email(str(body.email).strip().lower())
    if user is not None:
        _set_session(request, response, user.id, user.password_hash, body.remember, sid)
    return _token_response(token)


@router.post("/session", response_model=TokenResponse)
async def resume_session(
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(auth_service)],
) -> TokenResponse:
    """Renew the signed-in session from its httpOnly cookie: survives page
    reloads and a phone putting the browser to sleep, until it sits idle."""
    from relay.infrastructure.models import RevokedSessionRow

    tokens = cast(JwtTokens, request.app.state.tokens)
    value = request.cookies.get(SESSION_COOKIE, "")
    user: User | None = None
    user_id: UUID | None = None
    sid: UUID | None = None
    fingerprint = ""
    remember = False
    if value and len(value) <= 4096:
        try:
            user_id, fingerprint, remember, sid = tokens.session_claims(value)
        except AuthenticationFailed:
            user_id = None
        if user_id is not None and sid is not None:
            session = cast(SqlUnitOfWork, service.uow).session
            if await session.get(RevokedSessionRow, sid) is not None:
                user_id = None  # signed out: every copy of this cookie ends
        if user_id is not None:
            user = await service.uow.users.get(user_id)
            if user is not None and (
                not user.is_active or fingerprint != _fingerprint(user.password_hash)
            ):
                user = None
    if user is None:
        raise AuthenticationFailed("Session expired.")
    _set_session(request, response, user.id, user.password_hash, remember, sid)
    return _token_response(await service.refresh(user, sid=sid))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, uow: Uow) -> Response:
    """Sign out: the browser drops the cookie, and the server refuses the
    sign-in it belongs to, so a copy taken earlier stops working too."""
    from datetime import UTC, datetime

    from sqlalchemy import delete

    from relay.infrastructure.models import RevokedSessionRow

    tokens = cast(JwtTokens, request.app.state.tokens)
    value = request.cookies.get(SESSION_COOKIE, "")
    if value and len(value) <= 4096:
        try:
            _, _, _, sid = tokens.session_claims(value)
        except AuthenticationFailed:
            sid = None
        if sid is not None:
            now = datetime.now(UTC)
            await uow.session.execute(
                delete(RevokedSessionRow).where(RevokedSessionRow.expires_at < now)
            )
            if await uow.session.get(RevokedSessionRow, sid) is None:
                uow.session.add(
                    RevokedSessionRow(sid=sid, expires_at=now + tokens.longest_session)
                )
            await uow.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/api/v1/auth")
    return response


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    user: AuthenticatedUser,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    service: Annotated[AuthService, Depends(auth_service)],
) -> TokenResponse:
    """Sliding session: a valid token issued under the current password and
    tied to a sign-in that has not signed out can be exchanged for a new one,
    for at most the longest session (current_user refuses a signed-out one)."""
    token = await service.refresh(user, credentials.credentials if credentials else "")
    return TokenResponse(
        access_token=token.access_token,
        token_type=token.token_type,
        expires_in=token.expires_in,
    )


@router.get("/me", response_model=UserResponse)
async def me(user: AuthenticatedUser, uow: Uow) -> UserResponse:
    from relay.infrastructure.models import UserRow
    from relay.infrastructure.platform import is_platform_owner
    from relay.infrastructure.tenancy import TenantRow, current_tenant, tenants_of

    view = UserResponse.model_validate(user)
    row = await uow.session.get(UserRow, user.id)
    view.platform_admin = is_platform_owner(row)
    for company_id in await tenants_of(uow.session, user.id):
        company = await uow.session.get(TenantRow, company_id)
        if company is not None:
            view.companies.append(
                {
                    "id": str(company.id),
                    "name": company.name,
                    "name_ar": company.name_ar,
                }
            )
    view.company_id = current_tenant(uow.session)
    return view


@router.get("/recovery-options", response_model=RecoveryOptionsResponse)
async def recovery_options(service: Recovery) -> RecoveryOptionsResponse:
    return RecoveryOptionsResponse(email_reset=service.public_url is not None)


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
async def request_reset(
    body: ResetRequest,
    request: Request,
    service: Recovery,
    background: BackgroundTasks,
) -> dict[str, str]:
    email = await service.request_reset(str(body.email))
    mailer = await outgoing_mailer(request, cast(SqlUnitOfWork, service.uow))
    if email is not None and mailer is not None:
        background.add_task(send_quietly, mailer, email)
    # Same answer whether or not the account exists.
    return {"status": "accepted"}


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_reset(body: ResetConfirmRequest, service: Recovery) -> Response:
    await service.confirm_reset(body.token, body.new_password.get_secret_value())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeRequest,
    user: AuthenticatedUser,
    service: Recovery,
    request: Request,
    auth: Annotated[AuthService, Depends(auth_service)],
) -> Response:
    # Someone holding a stolen token must not guess the password here freely.
    throttle = cast(LoginThrottle, request.app.state.login_throttle)
    wait = throttle.password_check_wait(str(user.id))
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many wrong passwords. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    try:
        await service.change_password(
            user,
            body.current_password.get_secret_value(),
            body.new_password.get_secret_value(),
        )
    except AuthenticationFailed:
        throttle.password_check_failed(str(user.id))
        raise
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    # Other sessions end with the old password; this one carries on.
    fresh = await auth.uow.users.get(user.id)
    if fresh is not None:
        _set_session(request, response, fresh.id, fresh.password_hash)
    return response
