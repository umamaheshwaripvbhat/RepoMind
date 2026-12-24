"""Add Stage 4 pgvector embeddings, HNSW cosine index, and BM25S/vector version tracking.

Revision ID: 0008_embeddings_and_bm25_versioning
Revises: 0007_contract_enums_and_symbol_ids
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_embeddings_and_bm25_versioning"
down_revision: str | None = "0007_contract_enums_and_symbol_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Repository version-tracking columns (commit, chunking, embedding, vector, BM25S, reranker)
    op.add_column(
        "repositories", sa.Column("embedding_model", sa.String(length=150), nullable=True)
    )
    op.add_column(
        "repositories", sa.Column("embedding_model_version", sa.String(length=64), nullable=True)
    )
    op.add_column("repositories", sa.Column("embedding_dim", sa.Integer(), nullable=True))
    op.add_column(
        "repositories", sa.Column("vector_index_version", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "repositories",
        sa.Column("embedded_chunk_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repositories", sa.Column("bm25_index_version", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "repositories", sa.Column("bm25_commit_sha", sa.String(length=64), nullable=True)
    )
    op.add_column("repositories", sa.Column("bm25_index_path", sa.Text(), nullable=True))
    op.add_column(
        "repositories",
        sa.Column(
            "bm25_tokenizer_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "repositories",
        sa.Column(
            "reranker_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "repositories", sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True)
    )

    # 2. Vector storage & embedding provenance on code_chunks
    op.add_column("code_chunks", sa.Column("embedding", Vector(384), nullable=True))
    op.add_column(
        "code_chunks", sa.Column("embedding_text_hash", sa.String(length=64), nullable=True)
    )
    op.add_column("code_chunks", sa.Column("embedding_model", sa.String(length=150), nullable=True))
    op.add_column(
        "code_chunks", sa.Column("embedding_model_version", sa.String(length=64), nullable=True)
    )
    op.add_column("code_chunks", sa.Column("embedding_dim", sa.Integer(), nullable=True))
    op.add_column(
        "code_chunks", sa.Column("vector_index_version", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "code_chunks", sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_code_chunks_embedding_text_hash", "code_chunks", ["embedding_text_hash"])
    op.create_index(
        "ix_code_chunks_repo_file",
        "code_chunks",
        ["repository_id", "file_path"],
    )
    # HNSW Cosine Similarity Index on PostgreSQL pgvector
    op.execute(
        """
        CREATE INDEX idx_code_chunks_embedding_hnsw
        ON code_chunks
        USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        """
    )

    # 3. Dedicated Stage 4 index build audit/version table
    op.create_table(
        "index_build_metadata",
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
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("chunk_index_version", sa.String(length=64), nullable=False),
        sa.Column("vector_index_version", sa.String(length=64), nullable=False),
        sa.Column("bm25_index_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_model", sa.String(length=150), nullable=False),
        sa.Column("embedding_model_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="32"),
        sa.Column("chunks_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunks_embedded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunks_reused", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bm25_docs_indexed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "bm25_tokenizer_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "reranker_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("embedding_duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bm25_duration_ms", sa.Integer(), nullable=False, server_default="0"),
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
        "ix_index_build_metadata_workspace_id", "index_build_metadata", ["workspace_id"]
    )
    op.create_index(
        "ix_index_build_metadata_repository_id", "index_build_metadata", ["repository_id"]
    )
    op.create_index(
        "ix_index_build_meta_repo_created",
        "index_build_metadata",
        ["repository_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("index_build_metadata")
    op.execute("DROP INDEX IF EXISTS idx_code_chunks_embedding_hnsw")
    op.drop_index("ix_code_chunks_repo_file", table_name="code_chunks")
    op.drop_index("ix_code_chunks_embedding_text_hash", table_name="code_chunks")
    op.drop_column("code_chunks", "embedded_at")
    op.drop_column("code_chunks", "vector_index_version")
    op.drop_column("code_chunks", "embedding_dim")
    op.drop_column("code_chunks", "embedding_model_version")
    op.drop_column("code_chunks", "embedding_model")
    op.drop_column("code_chunks", "embedding_text_hash")
    op.drop_column("code_chunks", "embedding")

    op.drop_column("repositories", "last_indexed_at")
    op.drop_column("repositories", "reranker_config")
    op.drop_column("repositories", "bm25_tokenizer_config")
    op.drop_column("repositories", "bm25_index_path")
    op.drop_column("repositories", "bm25_commit_sha")
    op.drop_column("repositories", "bm25_index_version")
    op.drop_column("repositories", "embedded_chunk_count")
    op.drop_column("repositories", "vector_index_version")
    op.drop_column("repositories", "embedding_dim")
    op.drop_column("repositories", "embedding_model_version")
    op.drop_column("repositories", "embedding_model")
