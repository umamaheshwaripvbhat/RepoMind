"""Workspace management and strict backend role-based access control (RBAC).

Roles:
- OWNER: Full control (rename, delete non-personal workspace, manage all members/roles).
- ADMIN: Rename workspace and manage MEMBER/VIEWER memberships (cannot modify/assign OWNER
  or delete the workspace).
- MEMBER: Read workspace and use workspace resources (repositories/chats in future stages).
- VIEWER: Read-only access.
"""

import re
import secrets
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.models.auth_session import AuthenticationAuditEvent
from app.models.user import User
from app.models.workspace import ROLE_RANK, Workspace, WorkspaceMember, WorkspaceRole
from app.schemas.workspace import WorkspaceDetail, WorkspaceMemberItem, WorkspaceSummary

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _build_unique_slug(db: Session, name: str) -> str:
    base = _SLUG_RE.sub("-", name.lower()).strip("-")[:50] or "workspace"
    for _ in range(10):
        candidate = f"{base}-{secrets.token_hex(3)}"
        exists = db.scalar(select(Workspace.id).where(Workspace.slug == candidate))
        if not exists:
            return candidate
    return f"{base}-{secrets.token_hex(6)}"


def _member_count_map(db: Session, workspace_ids: list[UUID]) -> dict[UUID, int]:
    if not workspace_ids:
        return {}
    rows = db.execute(
        select(WorkspaceMember.workspace_id, func.count(WorkspaceMember.id))
        .where(WorkspaceMember.workspace_id.in_(workspace_ids))
        .group_by(WorkspaceMember.workspace_id)
    ).all()
    return {workspace_id: int(count) for workspace_id, count in rows}


def create_personal_workspace(db: Session, user: User) -> Workspace:
    """Create the default personal workspace automatically during registration."""
    first_name = user.full_name.split()[0]
    name = f"{first_name}'s Workspace"[:120]
    workspace = Workspace(
        name=name,
        slug=_build_unique_slug(db, name),
        owner_user_id=user.id,
        is_personal=True,
    )
    db.add(workspace)
    db.flush()

    membership = WorkspaceMember(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.OWNER.value,
        invited_by_user_id=user.id,
    )
    db.add(membership)
    return workspace


def list_user_workspaces(db: Session, user_id: UUID) -> list[WorkspaceSummary]:
    """Return every workspace the user belongs to along with their role and member count."""
    rows = db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id)
        .order_by(Workspace.is_personal.desc(), Workspace.created_at.asc())
    ).all()

    workspace_ids = [ws.id for ws, _ in rows]
    counts = _member_count_map(db, workspace_ids)

    return [
        WorkspaceSummary(
            id=ws.id,
            name=ws.name,
            slug=ws.slug,
            is_personal=ws.is_personal,
            owner_user_id=ws.owner_user_id,
            role=WorkspaceRole(role),
            member_count=counts.get(ws.id, 1),
            created_at=ws.created_at,
            updated_at=ws.updated_at,
        )
        for ws, role in rows
    ]


def get_membership_or_404(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> tuple[Workspace, WorkspaceMember]:
    """Verify workspace membership and role on the backend.

    Returns 404 when the workspace does not exist or the user is not a member
    (preventing cross-workspace UUID enumeration), and 403 when the user is a
    member but lacks the required role.
    """
    row = db.execute(
        select(Workspace, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(Workspace.id == workspace_id, WorkspaceMember.user_id == user_id)
    ).first()

    if row is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="WORKSPACE_NOT_FOUND",
            message="Workspace not found.",
        )

    workspace, membership = row
    current_role = WorkspaceRole(membership.role)
    if ROLE_RANK[current_role] < ROLE_RANK[min_role]:
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INSUFFICIENT_WORKSPACE_PERMISSIONS",
            message=f"This action requires at least the '{min_role.value}' role.",
            details={"required_role": min_role.value, "current_role": current_role.value},
        )
    return workspace, membership


def get_workspace_detail(db: Session, *, workspace_id: UUID, user_id: UUID) -> WorkspaceDetail:
    """Return workspace metadata plus member directory for any workspace member."""
    workspace, membership = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    members = list_workspace_members(db, workspace_id=workspace.id, user_id=user_id)
    return WorkspaceDetail(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        is_personal=workspace.is_personal,
        owner_user_id=workspace.owner_user_id,
        role=WorkspaceRole(membership.role),
        member_count=len(members),
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
        members=members,
    )


def create_workspace(
    db: Session,
    *,
    user: User,
    name: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> WorkspaceSummary:
    """Create a new workspace owned by the current user."""
    workspace = Workspace(
        name=name,
        slug=_build_unique_slug(db, name),
        owner_user_id=user.id,
        is_personal=False,
    )
    db.add(workspace)
    db.flush()

    membership = WorkspaceMember(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.OWNER.value,
        invited_by_user_id=user.id,
    )
    db.add(membership)
    db.add(
        AuthenticationAuditEvent(
            user_id=user.id,
            email=user.email,
            event_type="workspace_created",
            ip_address=ip_address,
            user_agent=user_agent,
            details={"workspace_id": str(workspace.id), "workspace_name": workspace.name},
        )
    )
    db.commit()
    db.refresh(workspace)

    return WorkspaceSummary(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        is_personal=workspace.is_personal,
        owner_user_id=workspace.owner_user_id,
        role=WorkspaceRole.OWNER,
        member_count=1,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def rename_workspace(
    db: Session,
    *,
    workspace_id: UUID,
    user: User,
    new_name: str,
) -> WorkspaceSummary:
    """Rename a workspace (requires ADMIN or OWNER)."""
    workspace, membership = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user.id, min_role=WorkspaceRole.ADMIN
    )
    workspace.name = new_name
    db.commit()
    db.refresh(workspace)

    counts = _member_count_map(db, [workspace.id])
    return WorkspaceSummary(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        is_personal=workspace.is_personal,
        owner_user_id=workspace.owner_user_id,
        role=WorkspaceRole(membership.role),
        member_count=counts.get(workspace.id, 1),
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def delete_workspace(
    db: Session,
    *,
    workspace_id: UUID,
    user: User,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Delete a workspace (requires OWNER; personal workspaces cannot be deleted)."""
    workspace, _ = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user.id, min_role=WorkspaceRole.OWNER
    )
    if workspace.is_personal:
        raise APIError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="PERSONAL_WORKSPACE_PROTECTED",
            message="Your default personal workspace cannot be deleted.",
        )

    workspace_name = workspace.name
    db.delete(workspace)
    db.add(
        AuthenticationAuditEvent(
            user_id=user.id,
            email=user.email,
            event_type="workspace_deleted",
            ip_address=ip_address,
            user_agent=user_agent,
            details={"workspace_id": str(workspace_id), "workspace_name": workspace_name},
        )
    )
    db.commit()


def list_workspace_members(
    db: Session, *, workspace_id: UUID, user_id: UUID
) -> list[WorkspaceMemberItem]:
    """List members of a workspace (requires VIEWER+ membership)."""
    get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at.asc())
    ).all()

    return [
        WorkspaceMemberItem(
            id=member.id,
            user_id=member.user_id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=WorkspaceRole(member.role),
            created_at=member.created_at,
        )
        for member, member_user in rows
    ]


def invite_workspace_member(
    db: Session,
    *,
    workspace_id: UUID,
    actor: User,
    email: str,
    role: WorkspaceRole,
) -> WorkspaceMemberItem:
    """Add an existing registered user to a workspace (requires ADMIN or OWNER)."""
    _, actor_membership = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=actor.id, min_role=WorkspaceRole.ADMIN
    )
    actor_role = WorkspaceRole(actor_membership.role)

    # Only OWNER can assign OWNER or ADMIN roles
    if actor_role != WorkspaceRole.OWNER and role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="ROLE_ASSIGNMENT_FORBIDDEN",
            message="Only workspace owners can assign owner or admin roles.",
        )

    target_user = db.scalar(select(User).where(User.email == email.lower()))
    if target_user is None or not target_user.is_active:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="USER_NOT_FOUND",
            message="No active RepoMind account found for that email address.",
        )

    existing = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == target_user.id,
        )
    )
    if existing is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="MEMBER_ALREADY_EXISTS",
            message="This user is already a member of the workspace.",
        )

    membership = WorkspaceMember(
        workspace_id=workspace_id,
        user_id=target_user.id,
        role=role.value,
        invited_by_user_id=actor.id,
    )
    db.add(membership)
    db.commit()
    db.refresh(membership)

    return WorkspaceMemberItem(
        id=membership.id,
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=WorkspaceRole(membership.role),
        created_at=membership.created_at,
    )


def update_member_role(
    db: Session,
    *,
    workspace_id: UUID,
    actor: User,
    target_user_id: UUID,
    new_role: WorkspaceRole,
) -> WorkspaceMemberItem:
    """Update a workspace member's role with strict OWNER/ADMIN hierarchy enforcement."""
    _, actor_membership = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=actor.id, min_role=WorkspaceRole.ADMIN
    )
    actor_role = WorkspaceRole(actor_membership.role)

    row = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == target_user_id,
        )
    ).first()
    if row is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="MEMBER_NOT_FOUND",
            message="Workspace member not found.",
        )

    target_membership, target_user = row
    target_current_role = WorkspaceRole(target_membership.role)

    if actor_role != WorkspaceRole.OWNER:
        if target_current_role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
            raise APIError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="ROLE_MODIFICATION_FORBIDDEN",
                message="Only workspace owners can modify owner or admin roles.",
            )
        if new_role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
            raise APIError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="ROLE_ASSIGNMENT_FORBIDDEN",
                message="Only workspace owners can assign owner or admin roles.",
            )

    if target_current_role == WorkspaceRole.OWNER and new_role != WorkspaceRole.OWNER:
        owner_count = db.scalar(
            select(func.count(WorkspaceMember.id)).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role == WorkspaceRole.OWNER.value,
            )
        )
        if int(owner_count or 0) <= 1:
            raise APIError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="LAST_OWNER_PROTECTED",
                message="A workspace must retain at least one owner.",
            )

    target_membership.role = new_role.value
    db.commit()
    db.refresh(target_membership)

    return WorkspaceMemberItem(
        id=target_membership.id,
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=WorkspaceRole(target_membership.role),
        created_at=target_membership.created_at,
    )


def remove_workspace_member(
    db: Session,
    *,
    workspace_id: UUID,
    actor: User,
    target_user_id: UUID,
) -> None:
    """Remove a member from a workspace with strict ownership protection."""
    _, actor_membership = get_membership_or_404(
        db, workspace_id=workspace_id, user_id=actor.id, min_role=WorkspaceRole.ADMIN
    )
    actor_role = WorkspaceRole(actor_membership.role)

    target_membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == target_user_id,
        )
    )
    if target_membership is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="MEMBER_NOT_FOUND",
            message="Workspace member not found.",
        )

    target_role = WorkspaceRole(target_membership.role)
    if actor_role != WorkspaceRole.OWNER and target_role in (
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
    ):
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="MEMBER_REMOVAL_FORBIDDEN",
            message="Only workspace owners can remove owners or admins.",
        )

    if target_role == WorkspaceRole.OWNER:
        owner_count = db.scalar(
            select(func.count(WorkspaceMember.id)).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role == WorkspaceRole.OWNER.value,
            )
        )
        if int(owner_count or 0) <= 1:
            raise APIError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="LAST_OWNER_PROTECTED",
                message="Cannot remove the sole owner of a workspace.",
            )

    db.delete(target_membership)
    db.commit()
