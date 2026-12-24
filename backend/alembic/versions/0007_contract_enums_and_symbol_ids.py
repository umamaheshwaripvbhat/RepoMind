"""Normalize Stage 2/3 contract enums and add code_chunks.symbol_ids.

Revision ID: 0007_contract_enums_and_symbol_ids
Revises: 0006_ast_parsing_and_chunking
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_contract_enums_and_symbol_ids"
down_revision: str | None = "0006_ast_parsing_and_chunking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "code_chunks",
        sa.Column(
            "symbol_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(
        """
        UPDATE code_chunks
        SET symbol_ids = jsonb_build_array(symbol_id::text)
        WHERE symbol_id IS NOT NULL AND symbol_ids = '[]'::jsonb
        """
    )

    op.alter_column(
        "repository_files",
        "parser_type",
        server_default=sa.text("'none'"),
        existing_type=sa.String(length=30),
        existing_nullable=False,
    )

    # Normalize historical enum strings to frozen API contract values
    op.execute(
        """
        UPDATE indexing_jobs
        SET state = 'COMPLETED'
        WHERE state IN ('READY_FOR_PARSING', 'READY_FOR_EMBEDDING')
        """
    )
    op.execute(
        """
        UPDATE indexing_jobs
        SET state = 'SCANNING'
        WHERE state = 'INVENTORY_COMPLETE'
        """
    )
    op.execute(
        """
        UPDATE repository_files
        SET parser_type = 'none'
        WHERE parser_type IN ('pending', 'skipped')
        """
    )
    op.execute(
        """
        UPDATE repository_files
        SET parser_type = 'fallback'
        WHERE parser_type = 'text_fallback'
        """
    )
    op.execute(
        """
        UPDATE repository_files
        SET parse_status = 'partial'
        WHERE parse_status = 'partial_error'
        """
    )
    op.execute(
        """
        UPDATE repository_files
        SET parse_status = 'parsed'
        WHERE parse_status = 'fallback'
        """
    )
    op.execute(
        """
        UPDATE code_symbols
        SET symbol_type = 'type'
        WHERE symbol_type = 'type_alias'
        """
    )
    op.execute(
        """
        UPDATE code_symbols
        SET symbol_type = 'function'
        WHERE symbol_type IN ('nested_function', 'arrow_function')
        """
    )


def downgrade() -> None:
    op.alter_column(
        "repository_files",
        "parser_type",
        server_default=sa.text("'pending'"),
        existing_type=sa.String(length=30),
        existing_nullable=False,
    )
    op.drop_column("code_chunks", "symbol_ids")
