"""Add Stage 3 AST parsing tables (symbols, chunks, imports, relationships, metadata).

Revision ID: 0006_ast_parsing_and_chunking
Revises: 0005_normalize_secret_action
Create Date: 2026-12-23 23:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_ast_parsing_and_chunking"
down_revision: str | Sequence[str] | None = "0005_normalize_secret_action"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Extend repositories with Stage 3 parsing version and counters
    op.add_column("repositories", sa.Column("current_index_version", sa.String(64), nullable=True))
    op.add_column(
        "repositories",
        sa.Column("symbol_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repositories",
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repositories",
        sa.Column("parsing_error_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repositories",
        sa.Column("last_parsed_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 2. Extend repository_files with parsing metadata
    op.add_column(
        "repository_files",
        sa.Column("parser_type", sa.String(30), nullable=False, server_default="pending"),
    )
    op.add_column(
        "repository_files",
        sa.Column("parse_status", sa.String(30), nullable=False, server_default="pending"),
    )
    op.add_column("repository_files", sa.Column("parse_error", sa.Text(), nullable=True))
    op.add_column(
        "repository_files",
        sa.Column("symbol_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repository_files",
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("repository_files", sa.Column("index_version", sa.String(64), nullable=True))

    # 3. code_symbols
    op.create_table(
        "code_symbols",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("index_version", sa.String(64), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("symbol_name", sa.String(255), nullable=False),
        sa.Column("qualified_name", sa.String(512), nullable=False),
        sa.Column("symbol_type", sa.String(40), nullable=False),
        sa.Column("language", sa.String(40), nullable=False),
        sa.Column(
            "parent_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("start_column", sa.Integer(), nullable=False),
        sa.Column("end_column", sa.Integer(), nullable=False),
        sa.Column("start_byte", sa.Integer(), nullable=False),
        sa.Column("end_byte", sa.Integer(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("docstring", sa.Text(), nullable=True),
        sa.Column("is_exported", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_code_symbols_workspace_id", "code_symbols", ["workspace_id"])
    op.create_index("ix_code_symbols_repository_id", "code_symbols", ["repository_id"])
    op.create_index("ix_code_symbols_file_id", "code_symbols", ["file_id"])
    op.create_index("ix_code_symbols_parent_symbol_id", "code_symbols", ["parent_symbol_id"])
    op.create_index(
        "ix_code_symbols_repo_version", "code_symbols", ["repository_id", "index_version"]
    )
    op.create_index("ix_code_symbols_file_line", "code_symbols", ["file_id", "start_line"])
    op.create_index("ix_code_symbols_repo_name", "code_symbols", ["repository_id", "symbol_name"])

    # 4. code_chunks (Stage 4 will add pgvector embedding column & HNSW index)
    op.create_table(
        "code_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("index_version", sa.String(64), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("branch", sa.String(100), nullable=False, server_default="main"),
        sa.Column("language", sa.String(40), nullable=False),
        sa.Column("chunk_type", sa.String(40), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbol_name", sa.String(255), nullable=True),
        sa.Column("parent_symbol", sa.String(255), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "contains_redacted_secrets",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "repository_id",
            "index_version",
            "file_path",
            "start_line",
            "end_line",
            "content_hash",
            name="uq_code_chunks_dedup",
        ),
    )
    op.create_index("ix_code_chunks_workspace_id", "code_chunks", ["workspace_id"])
    op.create_index("ix_code_chunks_repository_id", "code_chunks", ["repository_id"])
    op.create_index("ix_code_chunks_file_id", "code_chunks", ["file_id"])
    op.create_index("ix_code_chunks_symbol_id", "code_chunks", ["symbol_id"])
    op.create_index(
        "ix_code_chunks_repo_version", "code_chunks", ["repository_id", "index_version"]
    )
    op.create_index(
        "ix_code_chunks_repo_branch_lang",
        "code_chunks",
        ["repository_id", "branch", "language"],
    )
    op.create_index("ix_code_chunks_file_order", "code_chunks", ["file_id", "chunk_index"])

    # 5. file_imports
    op.create_table(
        "file_imports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("index_version", sa.String(64), nullable=False),
        sa.Column("source_module", sa.Text(), nullable=False),
        sa.Column(
            "imported_names",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("alias", sa.String(120), nullable=True),
        sa.Column("import_kind", sa.String(30), nullable=False),
        sa.Column("is_relative", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("raw_statement", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_file_imports_workspace_id", "file_imports", ["workspace_id"])
    op.create_index("ix_file_imports_repository_id", "file_imports", ["repository_id"])
    op.create_index("ix_file_imports_file_id", "file_imports", ["file_id"])
    op.create_index(
        "ix_file_imports_repo_version", "file_imports", ["repository_id", "index_version"]
    )
    op.create_index("ix_file_imports_file_line", "file_imports", ["file_id", "line_number"])

    # 6. symbol_relationships
    op.create_table(
        "symbol_relationships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("index_version", sa.String(64), nullable=False),
        sa.Column(
            "source_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_symbols.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("target_name", sa.String(255), nullable=False),
        sa.Column("relationship_type", sa.String(40), nullable=False),
        sa.Column(
            "resolution_status", sa.String(30), nullable=False, server_default="static_verified"
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_symbol_relationships_workspace_id",
        "symbol_relationships",
        ["workspace_id"],
    )
    op.create_index(
        "ix_symbol_relationships_repository_id", "symbol_relationships", ["repository_id"]
    )
    op.create_index("ix_symbol_relationships_file_id", "symbol_relationships", ["file_id"])
    op.create_index(
        "ix_symbol_relationships_repo_version",
        "symbol_relationships",
        ["repository_id", "index_version"],
    )
    op.create_index("ix_symbol_relationships_source", "symbol_relationships", ["source_symbol_id"])

    # 7. parsing_job_metadata
    op.create_table(
        "parsing_job_metadata",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("indexing_jobs.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("index_version", sa.String(64), nullable=False),
        sa.Column("parser_engine", sa.String(40), nullable=False, server_default="tree-sitter"),
        sa.Column("files_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_parsed_ast", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_fallback_chunked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_with_errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbols_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunks_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("imports_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relationships_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "parsing_errors",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_parsing_job_metadata_workspace_id",
        "parsing_job_metadata",
        ["workspace_id"],
    )
    op.create_index(
        "ix_parsing_job_metadata_repository_id", "parsing_job_metadata", ["repository_id"]
    )
    op.create_index(
        "ix_parsing_job_meta_repo_version",
        "parsing_job_metadata",
        ["repository_id", "index_version"],
    )


def downgrade() -> None:
    op.drop_table("parsing_job_metadata")
    op.drop_table("symbol_relationships")
    op.drop_table("file_imports")
    op.drop_table("code_chunks")
    op.drop_table("code_symbols")
    op.drop_column("repository_files", "index_version")
    op.drop_column("repository_files", "chunk_count")
    op.drop_column("repository_files", "symbol_count")
    op.drop_column("repository_files", "parse_error")
    op.drop_column("repository_files", "parse_status")
    op.drop_column("repository_files", "parser_type")
    op.drop_column("repositories", "last_parsed_at")
    op.drop_column("repositories", "parsing_error_count")
    op.drop_column("repositories", "chunk_count")
    op.drop_column("repositories", "symbol_count")
    op.drop_column("repositories", "current_index_version")
