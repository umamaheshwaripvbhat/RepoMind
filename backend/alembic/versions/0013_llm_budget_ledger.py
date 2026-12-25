"""Add global monthly LLM budget ledger and atomic reservation tables.

Revision ID: 0013_llm_budget_ledger
Revises: 0012_stage7_change_impact_analysis
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0013_llm_budget_ledger"
down_revision = "0012_stage7_change_impact_analysis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_monthly_budget_ledgers",
        sa.Column("month_key", sa.String(length=7), primary_key=True),
        sa.Column("settled_spend_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reserved_spend_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )

    op.create_table(
        "llm_budget_reservations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column(
            "month_key",
            sa.String(length=7),
            sa.ForeignKey("llm_monthly_budget_ledgers.month_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("operation_type", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="RESERVED"),
        sa.Column("lease_token", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("reserved_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("settled_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column(
            "usage_source", sa.String(length=32), nullable=False, server_default="unavailable"
        ),
        sa.Column("execution_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_llm_budget_reservation_idempotency_key"
        ),
    )
    op.create_index(
        "ix_llm_budget_res_month_status_exp",
        "llm_budget_reservations",
        ["month_key", "status", "expires_at"],
    )
    op.create_index(
        "ix_llm_budget_res_workspace",
        "llm_budget_reservations",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_llm_budget_res_workspace", table_name="llm_budget_reservations")
    op.drop_index("ix_llm_budget_res_month_status_exp", table_name="llm_budget_reservations")
    op.drop_table("llm_budget_reservations")
    op.drop_table("llm_monthly_budget_ledgers")
