from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, model_validator

from relay.domain.devices import DeviceStatus
from relay.domain.permissions import granted
from relay.domain.users import Role


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(InputModel):
    email: EmailStr = Field(max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)
    # Keep this device signed in for REMEMBER_DAYS instead of the browser session.
    remember: bool = False


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    expires_in: int


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    is_active: bool
    created_at: datetime
    role: Role
    # Admin-set changes to the role defaults, and the permissions in effect.
    permissions: dict[str, bool] = {}
    granted: list[str] = []
    # The platform owner; the person's companies and the one in use.
    platform_admin: bool = False
    companies: list[dict[str, str | None]] = []
    company_id: UUID | None = None

    @model_validator(mode="after")
    def _granted(self) -> Self:
        self.granted = sorted(granted(self.role, self.permissions))
        return self


Name = Annotated[str, Field(min_length=1, max_length=120)]
Version = Annotated[str, Field(min_length=1, max_length=64)]


class DeviceCreateRequest(InputModel):
    external_device_id: str = Field(min_length=1, max_length=128)
    name: Name
    platform: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    app_version: Version | None = None
    status: DeviceStatus = DeviceStatus.PENDING
    branch_id: UUID | None = None


class DeviceUpdateRequest(InputModel):
    name: Name | None = None
    app_version: Version | None = None
    status: DeviceStatus | None = None
    branch_id: UUID | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one mutable field is required.")
        for key in ("name", "status", "branch_id"):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError("Only app_version can be null.")
        return self


class DeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    external_device_id: str
    name: str
    platform: str
    app_version: str | None
    status: DeviceStatus
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None
    branch_id: UUID | None = None


class DeviceListResponse(BaseModel):
    items: list[DeviceResponse]
    limit: int
    offset: int
