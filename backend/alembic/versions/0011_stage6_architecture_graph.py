"""Add Stage 6 versioned architecture graph tables and chat graph-expansion metrics.

Revision ID: 0011_stage6_architecture_graph
Revises: 0010_chat_citation_chunk_id_not_null
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011_stage6_architecture_graph"
down_revision: str | None = "0010_chat_citation_chunk_id_not_null"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "graph_index_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("version_key", sa.String(length=80), unique=True, nullable=False),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_revision", sa.String(length=128), nullable=False),
        sa.Column("chunk_index_version", sa.String(length=64), nullable=True),
        sa.Column(
            "graph_schema_version", sa.String(length=32), nullable=False, server_default="1.0"
        ),
        sa.Column("build_status", sa.String(length=30), nullable=False, server_default="BUILDING"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("node_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("edge_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unresolved_edge_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("build_duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "statistics",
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
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_graph_index_versions_repository_id", "graph_index_versions", ["repository_id"]
    )
    op.create_index(
        "ix_graph_index_versions_workspace_id", "graph_index_versions", ["workspace_id"]
    )
    op.create_index(
        "ix_graph_versions_repo_active",
        "graph_index_versions",
        ["repository_id", "is_active"],
    )
    op.create_index(
        "ix_graph_versions_repo_revision",
        "graph_index_versions",
        ["repository_id", "source_revision"],
    )

    op.create_table(
        "graph_build_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "triggered_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "graph_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("celery_task_id", sa.String(length=155), nullable=True),
        sa.Column("source_revision", sa.String(length=128), nullable=True),
        sa.Column("force_rebuild", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="QUEUED"),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_stage", sa.String(length=60), nullable=False, server_default="QUEUED"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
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
    op.create_index("ix_graph_build_jobs_repository_id", "graph_build_jobs", ["repository_id"])
    op.create_index("ix_graph_build_jobs_workspace_id", "graph_build_jobs", ["workspace_id"])
    op.create_index(
        "ix_graph_build_jobs_graph_version_id", "graph_build_jobs", ["graph_version_id"]
    )
    op.create_index("ix_graph_build_jobs_celery_task_id", "graph_build_jobs", ["celery_task_id"])
    op.create_index(
        "ix_graph_build_jobs_repo_created",
        "graph_build_jobs",
        ["repository_id", "created_at"],
    )
    op.create_index(
        "ix_graph_build_jobs_workspace_status",
        "graph_build_jobs",
        ["workspace_id", "status"],
    )

    op.create_table(
        "graph_nodes",
        sa.Column("row_id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column(
            "graph_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("graph_index_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("node_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("qualified_name", sa.String(length=512), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=40), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("start_column", sa.Integer(), nullable=True),
        sa.Column("end_column", sa.Integer(), nullable=True),
        sa.Column("commit_sha", sa.String(length=128), nullable=True),
        sa.Column("parser_type", sa.String(length=30), nullable=True),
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
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("graph_version_id", "node_id", name="uq_graph_nodes_version_node_id"),
    )
    op.create_index("ix_graph_nodes_graph_version_id", "graph_nodes", ["graph_version_id"])
    op.create_index("ix_graph_nodes_repository_id", "graph_nodes", ["repository_id"])
    op.create_index("ix_graph_nodes_workspace_id", "graph_nodes", ["workspace_id"])
    op.create_index(
        "ix_graph_nodes_repo_ver_type",
        "graph_nodes",
        ["repository_id", "graph_version_id", "node_type"],
    )
    op.create_index("ix_graph_nodes_ver_file", "graph_nodes", ["graph_version_id", "file_path"])
    op.create_index("ix_graph_nodes_ver_name", "graph_nodes", ["graph_version_id", "name"])
    op.create_index(
        "ix_graph_nodes_ver_qname", "graph_nodes", ["graph_version_id", "qualified_name"]
    )
    op.create_index("ix_graph_nodes_ver_symbol", "graph_nodes", ["graph_version_id", "symbol_id"])

    op.create_table(
        "graph_edges",
        sa.Column("row_id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("edge_id", sa.String(length=64), nullable=False),
        sa.Column(
            "graph_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("graph_index_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_node_id", sa.String(length=64), nullable=False),
        sa.Column("target_node_id", sa.String(length=64), nullable=False),
        sa.Column("relation_type", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column(
            "resolution_method",
            sa.String(length=40),
            nullable=False,
            server_default="ast_structural",
        ),
        sa.Column("source_file_path", sa.Text(), nullable=True),
        sa.Column("source_line", sa.Integer(), nullable=True),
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
        sa.UniqueConstraint("graph_version_id", "edge_id", name="uq_graph_edges_version_edge_id"),
    )
    op.create_index("ix_graph_edges_graph_version_id", "graph_edges", ["graph_version_id"])
    op.create_index("ix_graph_edges_repository_id", "graph_edges", ["repository_id"])
    op.create_index("ix_graph_edges_workspace_id", "graph_edges", ["workspace_id"])
    op.create_index(
        "ix_graph_edges_ver_source", "graph_edges", ["graph_version_id", "source_node_id"]
    )
    op.create_index(
        "ix_graph_edges_ver_target", "graph_edges", ["graph_version_id", "target_node_id"]
    )
    op.create_index(
        "ix_graph_edges_ver_rel", "graph_edges", ["graph_version_id", "relation_type"]
    )
    op.create_index("ix_graph_edges_repo_ver", "graph_edges", ["repository_id", "graph_version_id"])

    # Backward-compatible Stage 6 graph-expansion metrics on chat_run_metrics
    op.add_column(
        "chat_run_metrics",
        sa.Column("original_retrieved_chunk_count", sa.Integer(), nullable=True),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column("graph_expanded_chunk_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column("graph_traversal_latency_ms", sa.Float(), nullable=True),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column("graph_nodes_visited", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column("graph_edges_traversed", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column(
            "graph_expansion_status",
            sa.String(length=32),
            nullable=False,
            server_default="disabled",
        ),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column("graph_version_used", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "chat_run_metrics",
        sa.Column(
            "graph_warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    for col in (
        "graph_warnings",
        "graph_version_used",
        "graph_expansion_status",
        "graph_edges_traversed",
        "graph_nodes_visited",
        "graph_traversal_latency_ms",
        "graph_expanded_chunk_count",
        "original_retrieved_chunk_count",
    ):
        op.drop_column("chat_run_metrics", col)

    op.drop_table("graph_edges")
    op.drop_table("graph_nodes")
    op.drop_table("graph_build_jobs")
    op.drop_table("graph_index_versions")
