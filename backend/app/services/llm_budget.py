"""Application-level monthly LLM spending guard.

Why an application-level guard instead of relying only on cloud billing alerts?
Cloud billing alerts are delayed and advisory — they email you after money is spent
rather than halting requests. This module sums real, provider-reported token costs
recorded in PostgreSQL (`chat_run_metrics.estimated_cost_usd`) for the current UTC
calendar month and blocks new hosted LLM requests once `LLM_MONTHLY_BUDGET_USD` is
reached.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.models.chat import ChatRunMetrics


@dataclass(frozen=True, slots=True)
class MonthlyBudgetStatus:
    allowed: bool
    spent_usd: float
    budget_usd: float
    remaining_usd: float | None
    month_start_utc: datetime


def _month_start_utc(now: datetime | None = None) -> datetime:
    ref = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return datetime(ref.year, ref.month, 1, 0, 0, 0, tzinfo=UTC)


def get_monthly_llm_spend_usd(db: Session, *, now: datetime | None = None) -> float:
    """Return total USD spend recorded for hosted LLM calls in the current UTC month."""
    month_start = _month_start_utc(now)
    # SQLite tests store naive UTC timestamps; PostgreSQL stores tz-aware TIMESTAMPTZ.
    month_start_naive = month_start.replace(tzinfo=None)
    stmt = select(func.coalesce(func.sum(ChatRunMetrics.estimated_cost_usd), 0.0)).where(
        ChatRunMetrics.estimated_cost_usd.is_not(None),
        ChatRunMetrics.llm_provider != "ollama",
        ChatRunMetrics.created_at >= month_start_naive,
    )
    total = db.scalar(stmt)
    return round(max(0.0, float(total or 0.0)), 6)


def check_monthly_llm_budget(
    db: Session,
    *,
    provider: str,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MonthlyBudgetStatus:
    """Evaluate whether a new LLM call is permitted under `LLM_MONTHLY_BUDGET_USD`."""
    cfg = settings or get_settings()
    month_start = _month_start_utc(now)
    budget = float(cfg.llm_monthly_budget_usd)

    # Local Ollama calls or explicitly disabled cap (0.0) are never blocked.
    if provider == "ollama" or budget <= 0.0:
        return MonthlyBudgetStatus(
            allowed=True,
            spent_usd=0.0,
            budget_usd=budget,
            remaining_usd=None,
            month_start_utc=month_start,
        )

    spent = get_monthly_llm_spend_usd(db, now=now)
    remaining = round(max(0.0, budget - spent), 6)
    return MonthlyBudgetStatus(
        allowed=spent < budget,
        spent_usd=spent,
        budget_usd=budget,
        remaining_usd=remaining,
        month_start_utc=month_start,
    )


def enforce_monthly_llm_budget(
    db: Session,
    *,
    provider: str,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MonthlyBudgetStatus:
    """Raise HTTP 429 APIError when the configured monthly LLM USD limit is reached."""
    status_obj = check_monthly_llm_budget(db, provider=provider, settings=settings, now=now)
    if not status_obj.allowed:
        raise APIError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="LLM_MONTHLY_BUDGET_EXCEEDED",
            message=(
                f"Monthly LLM spending limit (${status_obj.budget_usd:.2f} USD) has been "
                f"reached (month-to-date spend: ${status_obj.spent_usd:.4f} USD). "
                "New hosted LLM requests are paused until the next UTC month or until "
                "LLM_MONTHLY_BUDGET_USD is increased."
            ),
            details={
                "budget_usd": status_obj.budget_usd,
                "spent_usd": status_obj.spent_usd,
                "month_start_utc": status_obj.month_start_utc.isoformat(),
            },
        )
    return status_obj
