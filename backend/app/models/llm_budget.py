"""Global monthly LLM budget ledger and atomic per-request reservation models.

Terminology invariant (never conflate these three concepts):
- **Reserved spend (`reserved_spend_usd`)**: Conservative maximum estimated USD cost
  held atomically while hosted LLM requests are queued or in flight.
- **Application-estimated spend (`settled_spend_usd` / `settled_usd`)**: Estimated USD
  cost computed by RepoMind from provider-reported billable token counts (or conservative
  fallback estimates when streams abort/crash without usage metadata) multiplied by
  `LLM_PRICING_JSON`.
- **Actual provider billing**: Authoritative Google Cloud / OpenAI invoice (never
  assumed identical to application estimates; external calls outside RepoMind or
  provider-side rounding/retries cannot be measured by the application).
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BudgetReservationStatus(enum.StrEnum):
    RESERVED = "RESERVED"
    SETTLED = "SETTLED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"
    EXPIRED_UNCERTAIN = "EXPIRED_UNCERTAIN"


class LlmMonthlyBudgetLedger(Base):
    """Single row per UTC month (YYYY-MM) enforcing a global cap across all workspaces."""

    __tablename__ = "llm_monthly_budget_ledgers"

    month_key: Mapped[str] = mapped_column(String(7), primary_key=True)
    settled_spend_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    reserved_spend_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class LlmBudgetReservation(Base):
    """Idempotent, lease-fenced per-request budget reservation."""

    __tablename__ = "llm_budget_reservations"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_llm_budget_reservation_idempotency_key"),
        Index("ix_llm_budget_res_month_status_exp", "month_key", "status", "expires_at"),
        Index("ix_llm_budget_res_workspace", "workspace_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    month_key: Mapped[str] = mapped_column(
        String(7),
        ForeignKey("llm_monthly_budget_ledgers.month_key", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    operation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=BudgetReservationStatus.RESERVED.value
    )
    lease_token: Mapped[str] = mapped_column(
        String(64), nullable=False, default=lambda: uuid4().hex
    )
    reserved_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    settled_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unavailable")
    execution_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
