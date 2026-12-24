"""Workspace CRUD and role-based member management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import get_db
from app.core.rate_limit import get_client_ip
from app.schemas.auth import MessageResponse
from app.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceDetail,
    WorkspaceMemberInviteRequest,
    WorkspaceMemberItem,
    WorkspaceMemberRoleUpdateRequest,
    WorkspaceSummary,
    WorkspaceUpdateRequest,
)
from app.services.workspace_service import (
    create_workspace,
    delete_workspace,
    get_workspace_detail,
    invite_workspace_member,
    list_user_workspaces,
    list_workspace_members,
    remove_workspace_member,
    rename_workspace,
    update_member_role,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post(
    "",
    response_model=WorkspaceSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Create a new workspace owned by the authenticated user",
)
def post_workspace(
    payload: WorkspaceCreateRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> WorkspaceSummary:
    return create_workspace(
        db,
        user=auth.user,
        name=payload.name,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )


@router.get(
    "",
    response_model=list[WorkspaceSummary],
    summary="List workspaces accessible to the authenticated user",
)
def get_workspaces(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[WorkspaceSummary]:
    return list_user_workspaces(db, auth.user.id)


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceDetail,
    summary="Get workspace details and member list (requires membership)",
)
def get_workspace(
    workspace_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> WorkspaceDetail:
    return get_workspace_detail(db, workspace_id=workspace_id, user_id=auth.user.id)


@router.patch(
    "/{workspace_id}",
    response_model=WorkspaceSummary,
    dependencies=[Depends(enforce_csrf)],
    summary="Rename workspace (requires ADMIN or OWNER)",
)
def patch_workspace(
    workspace_id: UUID,
    payload: WorkspaceUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> WorkspaceSummary:
    return rename_workspace(
        db,
        workspace_id=workspace_id,
        user=auth.user,
        new_name=payload.name,
    )


@router.delete(
    "/{workspace_id}",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Delete a non-personal workspace (requires OWNER)",
)
def delete_workspace_endpoint(
    workspace_id: UUID,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    delete_workspace(
        db,
        workspace_id=workspace_id,
        user=auth.user,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    return MessageResponse(status="ok", message="Workspace deleted.")


@router.get(
    "/{workspace_id}/members",
    response_model=list[WorkspaceMemberItem],
    summary="List workspace members (requires VIEWER+ membership)",
)
def get_members(
    workspace_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[WorkspaceMemberItem]:
    return list_workspace_members(db, workspace_id=workspace_id, user_id=auth.user.id)


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Invite/add a registered user to the workspace (requires ADMIN or OWNER)",
)
def add_member(
    workspace_id: UUID,
    payload: WorkspaceMemberInviteRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> WorkspaceMemberItem:
    return invite_workspace_member(
        db,
        workspace_id=workspace_id,
        actor=auth.user,
        email=str(payload.email),
        role=payload.role,
    )


@router.patch(
    "/{workspace_id}/members/{member_user_id}",
    response_model=WorkspaceMemberItem,
    dependencies=[Depends(enforce_csrf)],
    summary="Update a member's workspace role (enforces OWNER/ADMIN hierarchy)",
)
def patch_member_role(
    workspace_id: UUID,
    member_user_id: UUID,
    payload: WorkspaceMemberRoleUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> WorkspaceMemberItem:
    return update_member_role(
        db,
        workspace_id=workspace_id,
        actor=auth.user,
        target_user_id=member_user_id,
        new_role=payload.role,
    )


@router.delete(
    "/{workspace_id}/members/{member_user_id}",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Remove a member from the workspace (protects sole OWNER)",
)
def delete_member(
    workspace_id: UUID,
    member_user_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    remove_workspace_member(
        db,
        workspace_id=workspace_id,
        actor=auth.user,
        target_user_id=member_user_id,
    )
    return MessageResponse(status="ok", message="Workspace member removed.")
