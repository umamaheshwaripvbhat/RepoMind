"""Pydantic v2 request and response schemas for workspace & member RBAC management."""

from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.workspace import WorkspaceRole
from app.schemas.common import UTCDatetime


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Workspace name must be at least 2 characters.")
        return cleaned


class WorkspaceUpdateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Workspace name must be at least 2 characters.")
        return cleaned


class WorkspaceMemberInviteRequest(BaseModel):
    email: EmailStr
    role: WorkspaceRole = WorkspaceRole.MEMBER

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class WorkspaceMemberRoleUpdateRequest(BaseModel):
    role: WorkspaceRole


class WorkspaceMemberItem(BaseModel):
    id: UUID
    user_id: UUID
    email: str
    full_name: str
    role: WorkspaceRole
    created_at: UTCDatetime


class WorkspaceSummary(BaseModel):
    id: UUID
    name: str
    slug: str
    is_personal: bool
    owner_user_id: UUID
    role: WorkspaceRole
    member_count: int
    created_at: UTCDatetime
    updated_at: UTCDatetime


class WorkspaceDetail(WorkspaceSummary):
    members: list[WorkspaceMemberItem]
