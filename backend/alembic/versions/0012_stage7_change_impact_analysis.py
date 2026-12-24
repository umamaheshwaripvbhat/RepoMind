"""Add Stage 7 Change-Impact Analysis persistence tables.

Revision ID: 0012_stage7_change_impact
Revises: 0011_stage6_architecture_graph
Create Date: 2026-12-24 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0012_stage7_change_impact"
down_revision: str | None = "0011_stage6_architecture_graph"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "change_impact_analyses",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "repository_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="QUEUED"),
        sa.Column(
            "current_stage", sa.String(length=40), nullable=False, server_default="QUEUED"
        ),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "analysis_type",
            sa.String(length=32),
            nullable=False,
            server_default="manual_selection",
        ),
        sa.Column("base_revision", sa.String(length=128), nullable=True),
        sa.Column("target_revision", sa.String(length=128), nullable=True),
        sa.Column(
            "base_graph_version_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_graph_version_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("change_set_metadata", _json_type(), nullable=False, server_default="{}"),
        sa.Column("config_json", _json_type(), nullable=False, server_default="{}"),
        sa.Column("total_changed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_changed_symbols", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_affected_nodes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_affected_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_affected_modules", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("direct_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("indirect_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("critical_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("high_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("medium_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("low_impact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unresolved_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "test_recommendations_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("api_endpoints_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("nodes_visited", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("edges_traversed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("analysis_duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stage_timings_ms", _json_type(), nullable=False, server_default="{}"),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("ai_explanation", sa.Text(), nullable=True),
        sa.Column("ai_explanation_metadata", _json_type(), nullable=False, server_default="{}"),
        sa.Column("warnings", _json_type(), nullable=False, server_default="[]"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("celery_task_id", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_change_impact_analyses_repository_id",
        "change_impact_analyses",
        ["repository_id"],
    )
    op.create_index(
        "ix_change_impact_analyses_workspace_id",
        "change_impact_analyses",
        ["workspace_id"],
    )
    op.create_index(
        "ix_impact_analyses_repo_created",
        "change_impact_analyses",
        ["repository_id", "created_at"],
    )
    op.create_index(
        "ix_impact_analyses_repo_status",
        "change_impact_analyses",
        ["repository_id", "status"],
    )
    op.create_index(
        "ix_impact_analyses_workspace_repo",
        "change_impact_analyses",
        ["workspace_id", "repository_id"],
    )
    op.create_index(
        "ix_impact_analyses_idempotency",
        "change_impact_analyses",
        ["repository_id", "idempotency_key"],
    )

    op.create_table(
        "change_impact_items",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "analysis_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("affected_node_id", sa.String(length=128), nullable=False),
        sa.Column(
            "affected_file_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("entity_name", sa.String(length=255), nullable=False),
        sa.Column("qualified_name", sa.String(length=512), nullable=False),
        sa.Column("node_type", sa.String(length=32), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=True),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("impact_level", sa.String(length=24), nullable=False),
        sa.Column("impact_type", sa.String(length=32), nullable=False),
        sa.Column("impact_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("traversal_depth", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("primary_relationship_type", sa.String(length=32), nullable=True),
        sa.Column("relationship_path", _json_type(), nullable=False, server_default="[]"),
        sa.Column("alternate_paths", _json_type(), nullable=False, server_default="[]"),
        sa.Column("evidence", _json_type(), nullable=False, server_default="{}"),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_change_impact_items_analysis_id", "change_impact_items", ["analysis_id"])
    op.create_index(
        "ix_change_impact_items_repository_id", "change_impact_items", ["repository_id"]
    )
    op.create_index(
        "ix_change_impact_items_workspace_id", "change_impact_items", ["workspace_id"]
    )
    op.create_index(
        "ix_impact_items_analysis_level",
        "change_impact_items",
        ["analysis_id", "impact_level"],
    )
    op.create_index(
        "ix_impact_items_analysis_score",
        "change_impact_items",
        ["analysis_id", "impact_score"],
    )
    op.create_index(
        "ix_impact_items_analysis_node",
        "change_impact_items",
        ["analysis_id", "affected_node_id"],
    )

    op.create_table(
        "change_impact_test_recommendations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "analysis_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "test_file_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("test_file_path", sa.String(length=1024), nullable=False),
        sa.Column("test_name", sa.String(length=255), nullable=True),
        sa.Column("recommendation_type", sa.String(length=40), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("evidence", _json_type(), nullable=False, server_default="{}"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_change_impact_test_recommendations_analysis_id",
        "change_impact_test_recommendations",
        ["analysis_id"],
    )
    op.create_index(
        "ix_change_impact_test_recommendations_repository_id",
        "change_impact_test_recommendations",
        ["repository_id"],
    )
    op.create_index(
        "ix_change_impact_test_recommendations_workspace_id",
        "change_impact_test_recommendations",
        ["workspace_id"],
    )
    op.create_index(
        "ix_impact_tests_analysis_type",
        "change_impact_test_recommendations",
        ["analysis_id", "recommendation_type"],
    )

    op.create_table(
        "change_impact_api_endpoints",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "analysis_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("affected_node_id", sa.String(length=128), nullable=True),
        sa.Column("http_method", sa.String(length=16), nullable=True),
        sa.Column("route_path", sa.String(length=512), nullable=True),
        sa.Column(
            "interface_change_type",
            sa.String(length=40),
            nullable=False,
            server_default="dependency_only_change",
        ),
        sa.Column(
            "source_file_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("repository_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source_file_path", sa.String(length=1024), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("related_symbol", sa.String(length=255), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("relationship_path", _json_type(), nullable=False, server_default="[]"),
        sa.Column("evidence", _json_type(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_change_impact_api_endpoints_analysis_id",
        "change_impact_api_endpoints",
        ["analysis_id"],
    )
    op.create_index(
        "ix_change_impact_api_endpoints_repository_id",
        "change_impact_api_endpoints",
        ["repository_id"],
    )
    op.create_index(
        "ix_change_impact_api_endpoints_workspace_id",
        "change_impact_api_endpoints",
        ["workspace_id"],
    )
    op.create_index(
        "ix_impact_apis_analysis_method",
        "change_impact_api_endpoints",
        ["analysis_id", "http_method"],
    )


def downgrade() -> None:
    op.drop_table("change_impact_api_endpoints")
    op.drop_table("change_impact_test_recommendations")
    op.drop_table("change_impact_items")
    op.drop_table("change_impact_analyses")
