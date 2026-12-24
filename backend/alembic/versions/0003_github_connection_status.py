"""Add github_connection_status column to users for PAT/OAuth/GitHub App compatibility.

Revision ID: 0003_github_connection_status
Revises: 0002_auth_and_workspaces
Create Date: 2026-12-23 22:35:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_github_connection_status"
down_revision: str | Sequence[str] | None = "0002_auth_and_workspaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "github_connection_status",
            sa.String(length=20),
            nullable=False,
            server_default="not_connected",
        ),
    )
    op.execute(
        "UPDATE users SET github_connection_status = 'connected' "
        "WHERE github_pat_encrypted IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("users", "github_connection_status")
