"""Enforce non-null immutable chunk_id on chat_citations for citation integrity.

Revision ID: 0010_chat_citation_chunk_id_not_null
Revises: 0009_stage5_chat_and_citations
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0010_chat_citation_chunk_id_not_null"
down_revision: str | None = "0009_stage5_chat_and_citations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Drop ON DELETE SET NULL FK so future repository re-indexing never nullifies chunk_id
    op.execute(
        "ALTER TABLE chat_citations DROP CONSTRAINT IF EXISTS chat_citations_chunk_id_fkey"
    )
    op.execute("DELETE FROM chat_citations WHERE chunk_id IS NULL")
    op.alter_column(
        "chat_citations",
        "chunk_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.create_index("ix_chat_citations_chunk_id", "chat_citations", ["chunk_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_citations_chunk_id", table_name="chat_citations")
    op.alter_column(
        "chat_citations",
        "chunk_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )
    op.create_foreign_key(
        "chat_citations_chunk_id_fkey",
        "chat_citations",
        "code_chunks",
        ["chunk_id"],
        ["id"],
        ondelete="SET NULL",
    )
