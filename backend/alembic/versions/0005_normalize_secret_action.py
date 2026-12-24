"""Normalize legacy secret action values to explicit SecretAction enum values.

Revision ID: 0005_normalize_secret_action
Revises: 0004_repositories_and_ingestion
Create Date: 2026-12-23 22:53:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_normalize_secret_action"
down_revision: str | Sequence[str] | None = "0004_repositories_and_ingestion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE secret_scan_findings SET action_taken = 'excluded' "
        "WHERE action_taken = 'file_excluded'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE secret_scan_findings SET action_taken = 'file_excluded' "
        "WHERE action_taken = 'excluded'"
    )
