"""Atomic global monthly LLM spending guard with PostgreSQL row-locked reservations.

Why atomic reservations instead of summing completed metrics rows?
- Summing completed `chat_run_metrics` rows suffers from a TOCTOU concurrency race:
  two simultaneous requests can both observe `spent < budget` and both launch billable
  Gemini calls that push spend past the configured cap.
- This module locks the current UTC month's `llm_monthly_budget_ledgers` row via
  `SELECT ... FOR UPDATE` on PostgreSQL (and an equivalent serialized lock on SQLite
  test engines), reclaims any expired in-flight reservations from crashed workers,
  and atomically reserves a conservative maximum request cost BEFORE calling the LLM.
- After completion, cancellation, or failure, the reservation is settled with actual
  application-estimated spend (computed from provider-reported billable tokens ×
  `LLM_PRICING_JSON`, or a conservative partial fallback if a stream aborts mid-response
  without usage metadata) or released cleanly when no tokens were generated.

Cost accounting terminology (kept strictly separate):
1. **Application-estimated spend (`settled_spend_usd`)**: Computed by RepoMind from
   provider-reported token counts × `LLM_PRICING_JSON`.
2. **Reserved spend (`reserved_spend_usd`)**: Conservative maximum USD currently held
   for in-flight hosted LLM requests.
3. **Actual provider billing**: Authoritative Google Cloud / OpenAI invoice (never
   assumed identical to application estimates).
"""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.models.llm_budget import (
    BudgetReservationStatus,
    LlmBudgetReservation,
    LlmMonthlyBudgetLedger,
)
from app.rag.llm.base import estimate_cost_from_pricing_json
from app.rag.llm.schemas import LLMUsage

# Default fallback rates matching verified Gemini 3.5 Flash-Lite paid pricing
# (used only when reserving a hosted model missing from LLM_PRICING_JSON).
_DEFAULT_INPUT_PER_1M_USD = 0.30
_DEFAULT_OUTPUT_PER_1M_USD = 2.50
_MIN_RESERVATION_USD = 0.0001
_DEFAULT_RESERVATION_TTL_SECONDS = 900  # 15 minutes; reclaims crashed worker reservations

# Used ONLY for SQLite in-process unit tests (PostgreSQL uses row-level FOR UPDATE locks).
_SQLITE_LEDGER_LOCK = threading.RLock()


@dataclass(frozen=True, slots=True)
class MonthlyBudgetStatus:
    allowed: bool
    budget_usd: float
    settled_spend_usd: float
    reserved_spend_usd: float
    committed_spend_usd: float
    remaining_usd: float | None
    month_key: str
    month_start_utc: datetime


@dataclass(frozen=True, slots=True)
class BudgetReservationHandle:
    reservation_id: UUID | None
    idempotency_key: str
    month_key: str
    reserved_usd: float
    bypassed: bool = False


def _utcnow(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC)


def _month_key_and_start(now: datetime | None = None) -> tuple[str, datetime]:
    ref = _utcnow(now)
    month_start = datetime(ref.year, ref.month, 1, 0, 0, 0, tzinfo=UTC)
    return f"{ref.year:04d}-{ref.month:02d}", month_start


def _is_sqlite(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "sqlite"


def _normalize_dt_for_db(db: Session, dt: datetime) -> datetime:
    utc_dt = _utcnow(dt)
    return utc_dt.replace(tzinfo=None) if _is_sqlite(db) else utc_dt


def _rates_for_model(model: str, pricing_json: str) -> tuple[float, float]:
    try:
        pricing_map = json.loads(pricing_json or "{}")
    except Exception:
        pricing_map = {}
    if isinstance(pricing_map, dict):
        entry = pricing_map.get(model)
        if isinstance(entry, dict):
            in_r = entry.get("input_per_1m_usd")
            out_r = entry.get("output_per_1m_usd")
            if in_r is not None and out_r is not None:
                return max(0.0, float(in_r)), max(0.0, float(out_r))
    return _DEFAULT_INPUT_PER_1M_USD, _DEFAULT_OUTPUT_PER_1M_USD


def estimate_max_request_cost_usd(
    *,
    model: str,
    pricing_json: str,
    max_input_tokens: int,
    max_output_tokens: int,
) -> float:
    """Compute a conservative upper-bound USD reservation for one hosted LLM request."""
    in_rate, out_rate = _rates_for_model(model, pricing_json)
    cost = (max(0, max_input_tokens) / 1_000_000.0) * in_rate + (
        max(0, max_output_tokens) / 1_000_000.0
    ) * out_rate
    return round(max(_MIN_RESERVATION_USD, cost), 6)


def _lock_or_create_ledger(
    db: Session, *, month_key: str, now: datetime
) -> LlmMonthlyBudgetLedger:
    """Acquire a row-level exclusive lock on the UTC month's global ledger row."""
    stmt = select(LlmMonthlyBudgetLedger).where(
        LlmMonthlyBudgetLedger.month_key == month_key
    )
    if not _is_sqlite(db):
        stmt = stmt.with_for_update()

    ledger = db.scalars(stmt).first()
    if ledger is not None:
        return ledger

    # Create the month row safely under concurrent first-of-month inserts.
    nested = db.begin_nested()
    try:
        ledger = LlmMonthlyBudgetLedger(
            month_key=month_key,
            settled_spend_usd=0.0,
            reserved_spend_usd=0.0,
            updated_at=_normalize_dt_for_db(db, now),
        )
        db.add(ledger)
        db.flush()
        nested.commit()
    except IntegrityError:
        nested.rollback()

    ledger = db.scalars(stmt).first()
    assert ledger is not None
    return ledger


def _reclaim_expired_reservations(
    db: Session, *, ledger: LlmMonthlyBudgetLedger, now: datetime
) -> int:
    """Expire stale in-flight reservations left behind by crashed/restarted workers."""
    cutoff = _normalize_dt_for_db(db, now)
    stale = list(
        db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.month_key == ledger.month_key,
                LlmBudgetReservation.status == BudgetReservationStatus.RESERVED.value,
                LlmBudgetReservation.expires_at <= cutoff,
            )
        ).all()
    )
    if not stale:
        return 0

    reclaimed_usd = 0.0
    for row in stale:
        row.status = BudgetReservationStatus.EXPIRED.value
        row.settled_usd = 0.0
        row.settled_at = cutoff
        row.updated_at = cutoff
        reclaimed_usd += float(row.reserved_usd or 0.0)

    ledger.reserved_spend_usd = round(
        max(0.0, float(ledger.reserved_spend_usd or 0.0) - reclaimed_usd), 6
    )
    ledger.updated_at = cutoff
    db.flush()
    return len(stale)


def get_monthly_budget_status(
    db: Session,
    *,
    provider: str = "gemini",
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MonthlyBudgetStatus:
    """Return current global UTC month settled, reserved, and remaining USD budget."""
    cfg = settings or get_settings()
    ref = _utcnow(now)
    month_key, month_start = _month_key_and_start(ref)
    budget = float(cfg.llm_monthly_budget_usd)

    if provider == "ollama" or budget <= 0.0:
        return MonthlyBudgetStatus(
            allowed=True,
            budget_usd=budget,
            settled_spend_usd=0.0,
            reserved_spend_usd=0.0,
            committed_spend_usd=0.0,
            remaining_usd=None,
            month_key=month_key,
            month_start_utc=month_start,
        )

    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        ledger = _lock_or_create_ledger(db, month_key=month_key, now=ref)
        reclaimed = _reclaim_expired_reservations(db, ledger=ledger, now=ref)
        if reclaimed > 0:
            db.commit()
        settled = round(max(0.0, float(ledger.settled_spend_usd or 0.0)), 6)
        reserved = round(max(0.0, float(ledger.reserved_spend_usd or 0.0)), 6)
        committed = round(settled + reserved, 6)
        remaining = round(max(0.0, budget - committed), 6)
        return MonthlyBudgetStatus(
            allowed=committed < budget,
            budget_usd=budget,
            settled_spend_usd=settled,
            reserved_spend_usd=reserved,
            committed_spend_usd=committed,
            remaining_usd=remaining,
            month_key=month_key,
            month_start_utc=month_start,
        )


def reserve_llm_budget(
    db: Session,
    *,
    idempotency_key: str,
    operation_type: str,
    provider: str,
    model: str,
    workspace_id: UUID | None = None,
    max_input_tokens: int | None = None,
    max_output_tokens: int | None = None,
    estimated_max_usd: float | None = None,
    ttl_seconds: int = _DEFAULT_RESERVATION_TTL_SECONDS,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> BudgetReservationHandle:
    """Atomically reserve conservative max request cost against the global monthly budget.

    Idempotency invariant:
    - If `idempotency_key` already has an active `RESERVED` row, returns that handle
      without double-reserving.
    - If `idempotency_key` is already `SETTLED`, returns a bypassed handle without
      double-charging.
    - Raises HTTP 429 `LLM_MONTHLY_BUDGET_EXCEEDED` if `settled + reserved + reserve_usd > budget`.
    """
    cfg = settings or get_settings()
    ref = _utcnow(now)
    month_key, _ = _month_key_and_start(ref)
    budget = float(cfg.llm_monthly_budget_usd)

    if provider == "ollama" or budget <= 0.0:
        return BudgetReservationHandle(
            reservation_id=None,
            idempotency_key=idempotency_key,
            month_key=month_key,
            reserved_usd=0.0,
            bypassed=True,
        )

    if estimated_max_usd is not None:
        reserve_usd = round(max(_MIN_RESERVATION_USD, float(estimated_max_usd)), 6)
    else:
        in_tok = (
            max_input_tokens
            if max_input_tokens is not None
            else (cfg.chat_context_token_budget + cfg.chat_history_token_budget + 1000)
        )
        out_tok = (
            max_output_tokens if max_output_tokens is not None else cfg.llm_max_output_tokens
        )
        reserve_usd = estimate_max_request_cost_usd(
            model=model,
            pricing_json=cfg.llm_pricing_json,
            max_input_tokens=in_tok,
            max_output_tokens=out_tok,
        )

    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        ledger = _lock_or_create_ledger(db, month_key=month_key, now=ref)
        _reclaim_expired_reservations(db, ledger=ledger, now=ref)

        existing = db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.idempotency_key == idempotency_key
            )
        ).first()
        if existing is not None:
            if existing.status == BudgetReservationStatus.RESERVED.value:
                # Refresh expiry on retry of the same in-flight run; never double-reserve.
                existing.expires_at = _normalize_dt_for_db(
                    db, ref + timedelta(seconds=ttl_seconds)
                )
                existing.updated_at = _normalize_dt_for_db(db, ref)
                db.commit()
                return BudgetReservationHandle(
                    reservation_id=existing.id,
                    idempotency_key=existing.idempotency_key,
                    month_key=existing.month_key,
                    reserved_usd=float(existing.reserved_usd),
                )
            if existing.status == BudgetReservationStatus.SETTLED.value:
                return BudgetReservationHandle(
                    reservation_id=existing.id,
                    idempotency_key=existing.idempotency_key,
                    month_key=existing.month_key,
                    reserved_usd=0.0,
                    bypassed=True,
                )

        settled = round(max(0.0, float(ledger.settled_spend_usd or 0.0)), 6)
        reserved = round(max(0.0, float(ledger.reserved_spend_usd or 0.0)), 6)
        committed = round(settled + reserved, 6)
        projected = round(committed + reserve_usd, 6)

        if projected > budget + 1e-9:
            db.commit()  # persist any reclaimed expired reservations
            raise APIError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                code="LLM_MONTHLY_BUDGET_EXCEEDED",
                message=(
                    f"Monthly LLM spending limit (${budget:.2f} USD) would be exceeded "
                    f"(application-estimated spend: ${settled:.4f} USD, "
                    f"in-flight reserved: ${reserved:.4f} USD, "
                    f"requested reservation: ${reserve_usd:.4f} USD). "
                    "New hosted LLM requests are paused until the next UTC month or until "
                    "LLM_MONTHLY_BUDGET_USD is increased."
                ),
                details={
                    "budget_usd": budget,
                    "settled_spend_usd": settled,
                    "reserved_spend_usd": reserved,
                    "requested_reservation_usd": reserve_usd,
                    "remaining_usd": round(max(0.0, budget - committed), 6),
                    "month_key": month_key,
                },
            )

        now_db = _normalize_dt_for_db(db, ref)
        exp_db = _normalize_dt_for_db(db, ref + timedelta(seconds=ttl_seconds))

        if existing is not None:
            # Re-activate a previously RELEASED or EXPIRED reservation under same key (e.g. retry)
            existing.month_key = month_key
            existing.provider = provider
            existing.model = model
            existing.status = BudgetReservationStatus.RESERVED.value
            existing.reserved_usd = reserve_usd
            existing.settled_usd = 0.0
            existing.expires_at = exp_db
            existing.updated_at = now_db
            existing.settled_at = None
            res_row = existing
        else:
            res_row = LlmBudgetReservation(
                idempotency_key=idempotency_key,
                month_key=month_key,
                workspace_id=workspace_id,
                operation_type=operation_type,
                provider=provider,
                model=model,
                status=BudgetReservationStatus.RESERVED.value,
                reserved_usd=reserve_usd,
                settled_usd=0.0,
                expires_at=exp_db,
                created_at=now_db,
                updated_at=now_db,
            )
            db.add(res_row)

        ledger.reserved_spend_usd = round(reserved + reserve_usd, 6)
        ledger.updated_at = now_db
        db.commit()
        db.refresh(res_row)
        return BudgetReservationHandle(
            reservation_id=res_row.id,
            idempotency_key=res_row.idempotency_key,
            month_key=res_row.month_key,
            reserved_usd=float(res_row.reserved_usd),
        )


def settle_llm_budget_reservation(
    db: Session,
    *,
    idempotency_key: str,
    model: str,
    usage: LLMUsage | None = None,
    partial_output_chars: int = 0,
    estimated_input_tokens: int = 0,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> float:
    """Settle an active reservation with application-estimated spend & release unused remainder.

    Idempotent: calling settle twice for the same `idempotency_key` never double-charges.
    """
    cfg = settings or get_settings()
    ref = _utcnow(now)

    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        res_row = db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.idempotency_key == idempotency_key
            )
        ).first()
        if res_row is None:
            return 0.0
        if res_row.status == BudgetReservationStatus.SETTLED.value:
            return float(res_row.settled_usd)
        if res_row.status == BudgetReservationStatus.RELEASED.value:
            return 0.0

        ledger = _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)

        # Compute application-estimated spend from provider-reported tokens when available.
        settled_usd: float | None = None
        usage_source = "unavailable"
        in_tokens: int | None = None
        out_tokens: int | None = None

        if usage is not None and usage.source == "provider_reported":
            in_tokens = usage.input_tokens
            out_tokens = usage.output_tokens
            usage_source = "provider_reported"
            settled_usd = estimate_cost_from_pricing_json(
                model=model,
                usage=usage,
                pricing_json=cfg.llm_pricing_json,
            )
            if settled_usd is None and in_tokens is not None and out_tokens is not None:
                in_r, out_r = _rates_for_model(model, cfg.llm_pricing_json)
                settled_usd = round(
                    max(0.0, (in_tokens / 1_000_000.0) * in_r + (out_tokens / 1_000_000.0) * out_r),
                    8,
                )

        if settled_usd is None:
            if partial_output_chars > 0 or estimated_input_tokens > 0:
                # Stream aborted/cancelled mid-response without provider usage metadata:
                # charge a conservative fallback estimate and release unused remainder.
                est_out = max(1, partial_output_chars // 4) if partial_output_chars > 0 else 0
                in_r, out_r = _rates_for_model(model, cfg.llm_pricing_json)
                fallback_cost = (max(0, estimated_input_tokens) / 1_000_000.0) * in_r + (
                    est_out / 1_000_000.0
                ) * out_r
                settled_usd = round(min(float(res_row.reserved_usd), max(0.0, fallback_cost)), 8)
                in_tokens = estimated_input_tokens or None
                out_tokens = est_out or None
                usage_source = "estimated_fallback"
            else:
                settled_usd = 0.0

        was_reserved = res_row.status == BudgetReservationStatus.RESERVED.value
        now_db = _normalize_dt_for_db(db, ref)
        res_row.status = BudgetReservationStatus.SETTLED.value
        res_row.model = model
        res_row.settled_usd = round(max(0.0, float(settled_usd)), 8)
        res_row.input_tokens = in_tokens
        res_row.output_tokens = out_tokens
        res_row.usage_source = usage_source
        res_row.settled_at = now_db
        res_row.updated_at = now_db

        if was_reserved:
            ledger.reserved_spend_usd = round(
                max(0.0, float(ledger.reserved_spend_usd or 0.0) - float(res_row.reserved_usd)),
                6,
            )
        ledger.settled_spend_usd = round(
            max(0.0, float(ledger.settled_spend_usd or 0.0) + float(res_row.settled_usd)),
            6,
        )
        ledger.updated_at = now_db
        db.commit()
        return float(res_row.settled_usd)


def release_llm_budget_reservation(
    db: Session,
    *,
    idempotency_key: str,
    now: datetime | None = None,
) -> float:
    """Release an unused reservation when a request fails or cancels before calling the LLM."""
    ref = _utcnow(now)
    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        res_row = db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.idempotency_key == idempotency_key
            )
        ).first()
        if res_row is None or res_row.status != BudgetReservationStatus.RESERVED.value:
            return 0.0

        ledger = _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)
        released_usd = float(res_row.reserved_usd or 0.0)
        now_db = _normalize_dt_for_db(db, ref)

        res_row.status = BudgetReservationStatus.RELEASED.value
        res_row.settled_usd = 0.0
        res_row.settled_at = now_db
        res_row.updated_at = now_db

        ledger.reserved_spend_usd = round(
            max(0.0, float(ledger.reserved_spend_usd or 0.0) - released_usd), 6
        )
        ledger.updated_at = now_db
        db.commit()
        return released_usd


# --- Backwards-compatible convenience helpers ---


def check_monthly_llm_budget(
    db: Session,
    *,
    provider: str,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MonthlyBudgetStatus:
    return get_monthly_budget_status(db, provider=provider, settings=settings, now=now)


def enforce_monthly_llm_budget(
    db: Session,
    *,
    provider: str,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MonthlyBudgetStatus:
    status_obj = get_monthly_budget_status(db, provider=provider, settings=settings, now=now)
    if not status_obj.allowed:
        raise APIError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="LLM_MONTHLY_BUDGET_EXCEEDED",
            message=(
                f"Monthly LLM spending limit (${status_obj.budget_usd:.2f} USD) has been "
                f"reached (application-estimated spend: ${status_obj.settled_spend_usd:.4f} USD, "
                f"in-flight reserved: ${status_obj.reserved_spend_usd:.4f} USD)."
            ),
            details={
                "budget_usd": status_obj.budget_usd,
                "settled_spend_usd": status_obj.settled_spend_usd,
                "reserved_spend_usd": status_obj.reserved_spend_usd,
                "month_key": status_obj.month_key,
            },
        )
    return status_obj
