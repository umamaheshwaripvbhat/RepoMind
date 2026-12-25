"""Atomic global monthly LLM spending guard with PostgreSQL row-locked lease reservations.

Concurrency & lifecycle invariants:
- **PostgreSQL atomic upsert + row lock:** Creates the UTC month's global ledger row
  via `INSERT ... ON CONFLICT (month_key) DO NOTHING` followed by `SELECT ... FOR UPDATE`,
  serializing simultaneous reservations across separate DB sessions and worker processes
  with zero first-row creation races.
- **Lease tokens (fencing) & heartbeats:** Active streaming workers renew their
  reservation lease alongside heartbeats so long-running Gemini requests never lose
  their reservation while running. Stale/restarted workers holding an outdated
  `lease_token` are fenced out from mutating or settling a newer attempt.
- **Cancellation race safety:** `cancel_chat_run` passes `only_if_not_started=True`
  when cancelling a `QUEUED` run so it can release a reservation ONLY if no worker has
  marked execution started. Once `mark_llm_budget_execution_started` succeeds, the
  reservation remains held until the worker safely terminates and settles/releases it.
- **Uncertain-state conservatism:** If an expired reservation NEVER started execution
  (`execution_started_at is None`), it is safely reclaimed (`EXPIRED`, `$0.00`). If an
  expired reservation HAD started calling Gemini (`execution_started_at is not None`)
  and the worker crashed without settling, its actual provider usage is uncertain —
  RepoMind settles it conservatively at `reserved_usd` (`EXPIRED_UNCERTAIN`) rather
  than silently treating uncertain spend as zero.

Cost accounting terminology (strictly distinct):
1. **Application-estimated spend (`settled_spend_usd`)**: Computed by RepoMind from
   provider-reported billable token counts × `LLM_PRICING_JSON` (or conservative
   fallback estimates for interrupted/uncertain calls).
2. **Reserved spend (`reserved_spend_usd`)**: Conservative maximum USD currently held
   for queued or in-flight hosted LLM requests.
3. **Actual provider billing**: Authoritative Google Cloud / OpenAI invoice (this
   application guard is a safety control, never a guaranteed cloud invoice cap).
"""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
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
_DEFAULT_RESERVATION_TTL_SECONDS = 900  # 15 minutes; renewed by active worker heartbeats

# Used ONLY for SQLite in-process unit tests (PostgreSQL uses atomic upsert + FOR UPDATE).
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
    lease_token: str | None = None
    bypassed: bool = False


def _utcnow(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC)


def _month_key_and_start(now: datetime | None = None) -> tuple[str, datetime]:
    ref = _utcnow(now)
    month_start = datetime(ref.year, ref.month, 1, 0, 0, 0, tzinfo=UTC)
    return f"{ref.year:04d}-{ref.month:02d}", month_start


def _dialect_name(db: Session) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else "sqlite"


def _is_sqlite(db: Session) -> bool:
    return _dialect_name(db) == "sqlite"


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
    """Atomically ensure the UTC month ledger row exists and lock it with FOR UPDATE."""
    now_db = _normalize_dt_for_db(db, now)

    if _dialect_name(db) == "postgresql":
        # Atomic upsert eliminates any first-row creation race across concurrent PG sessions.
        db.execute(
            pg_insert(LlmMonthlyBudgetLedger)
            .values(
                month_key=month_key,
                settled_spend_usd=0.0,
                reserved_spend_usd=0.0,
                updated_at=now_db,
            )
            .on_conflict_do_nothing(index_elements=["month_key"])
        )
        ledger = db.scalars(
            select(LlmMonthlyBudgetLedger)
            .where(LlmMonthlyBudgetLedger.month_key == month_key)
            .with_for_update()
        ).first()
        assert ledger is not None
        return ledger

    # SQLite fallback for local unit tests (serialized via _SQLITE_LEDGER_LOCK).
    stmt = select(LlmMonthlyBudgetLedger).where(
        LlmMonthlyBudgetLedger.month_key == month_key
    )
    ledger = db.scalars(stmt).first()
    if ledger is not None:
        return ledger

    nested = db.begin_nested()
    try:
        ledger = LlmMonthlyBudgetLedger(
            month_key=month_key,
            settled_spend_usd=0.0,
            reserved_spend_usd=0.0,
            updated_at=now_db,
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
    """Safely process expired reservations without silently dropping uncertain in-flight calls."""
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

    reclaimed_reserved = 0.0
    uncertain_settled = 0.0
    for row in stale:
        res_amt = float(row.reserved_usd or 0.0)
        reclaimed_reserved += res_amt
        if row.execution_started_at is None:
            # Never started calling Gemini (expired while still queued) -> safe to release.
            row.status = BudgetReservationStatus.EXPIRED.value
            row.settled_usd = 0.0
            row.usage_source = "unavailable"
        else:
            # Execution had started before worker vanished -> actual spend is uncertain.
            # Settle conservatively at reserved_usd so uncertain spend is NEVER silently zeroed.
            row.status = BudgetReservationStatus.EXPIRED_UNCERTAIN.value
            row.settled_usd = round(res_amt, 8)
            row.usage_source = "uncertain_conservative"
            uncertain_settled += res_amt
        row.settled_at = cutoff
        row.updated_at = cutoff

    ledger.reserved_spend_usd = round(
        max(0.0, float(ledger.reserved_spend_usd or 0.0) - reclaimed_reserved), 6
    )
    if uncertain_settled > 0.0:
        ledger.settled_spend_usd = round(
            max(0.0, float(ledger.settled_spend_usd or 0.0) + uncertain_settled), 6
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
    """Atomically reserve conservative max request cost against the global monthly budget."""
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
            lease_token=None,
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
                # Refresh expiry on idempotent re-check; never double-reserve.
                now_db = _normalize_dt_for_db(db, ref)
                existing.expires_at = _normalize_dt_for_db(
                    db, ref + timedelta(seconds=ttl_seconds)
                )
                existing.last_heartbeat_at = now_db
                existing.updated_at = now_db
                db.commit()
                return BudgetReservationHandle(
                    reservation_id=existing.id,
                    idempotency_key=existing.idempotency_key,
                    month_key=existing.month_key,
                    reserved_usd=float(existing.reserved_usd),
                    lease_token=existing.lease_token,
                )
            if existing.status in (
                BudgetReservationStatus.SETTLED.value,
                BudgetReservationStatus.EXPIRED_UNCERTAIN.value,
            ):
                return BudgetReservationHandle(
                    reservation_id=existing.id,
                    idempotency_key=existing.idempotency_key,
                    month_key=existing.month_key,
                    reserved_usd=0.0,
                    lease_token=existing.lease_token,
                    bypassed=True,
                )

        settled = round(max(0.0, float(ledger.settled_spend_usd or 0.0)), 6)
        reserved = round(max(0.0, float(ledger.reserved_spend_usd or 0.0)), 6)
        committed = round(settled + reserved, 6)
        projected = round(committed + reserve_usd, 6)

        if projected > budget + 1e-9:
            db.commit()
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
        new_lease = uuid4().hex

        if existing is not None:
            # Re-activate a previously RELEASED or cleanly EXPIRED (never-started) reservation.
            existing.month_key = month_key
            existing.provider = provider
            existing.model = model
            existing.status = BudgetReservationStatus.RESERVED.value
            existing.lease_token = new_lease
            existing.reserved_usd = reserve_usd
            existing.settled_usd = 0.0
            existing.execution_started_at = None
            existing.last_heartbeat_at = now_db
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
                lease_token=new_lease,
                reserved_usd=reserve_usd,
                settled_usd=0.0,
                execution_started_at=None,
                last_heartbeat_at=now_db,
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
            lease_token=res_row.lease_token,
        )


def mark_llm_budget_execution_started(
    db: Session,
    *,
    idempotency_key: str,
    lease_token: str | None = None,
    ttl_seconds: int = _DEFAULT_RESERVATION_TTL_SECONDS,
    now: datetime | None = None,
) -> str | None:
    """Atomically transition a RESERVED row from queued -> in-flight & return its fencing token.

    Returns `None` if the reservation was already released (e.g., cancelled before worker pickup),
    settled, expired, or fenced out by a mismatched `lease_token`.
    """
    ref = _utcnow(now)
    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        res_row = db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.idempotency_key == idempotency_key
            )
        ).first()
        if res_row is None:
            return None

        _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)
        db.refresh(res_row)

        if res_row.status != BudgetReservationStatus.RESERVED.value:
            return None
        if lease_token is not None and res_row.lease_token != lease_token:
            return None

        now_db = _normalize_dt_for_db(db, ref)
        exp_db = _normalize_dt_for_db(db, ref + timedelta(seconds=ttl_seconds))
        active_token = uuid4().hex
        res_row.lease_token = active_token
        res_row.execution_started_at = res_row.execution_started_at or now_db
        res_row.last_heartbeat_at = now_db
        res_row.expires_at = exp_db
        res_row.updated_at = now_db
        db.commit()
        return active_token


def renew_llm_budget_reservation_lease(
    db: Session,
    *,
    idempotency_key: str,
    lease_token: str,
    ttl_seconds: int = _DEFAULT_RESERVATION_TTL_SECONDS,
    now: datetime | None = None,
) -> bool:
    """Extend an active in-flight reservation's lease; returns False if fenced or terminal."""
    ref = _utcnow(now)
    lock_ctx = _SQLITE_LEDGER_LOCK if _is_sqlite(db) else nullcontext()
    with lock_ctx:
        res_row = db.scalars(
            select(LlmBudgetReservation).where(
                LlmBudgetReservation.idempotency_key == idempotency_key
            )
        ).first()
        if res_row is None:
            return False

        _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)
        db.refresh(res_row)

        if (
            res_row.status != BudgetReservationStatus.RESERVED.value
            or res_row.lease_token != lease_token
        ):
            return False

        now_db = _normalize_dt_for_db(db, ref)
        res_row.last_heartbeat_at = now_db
        res_row.expires_at = _normalize_dt_for_db(db, ref + timedelta(seconds=ttl_seconds))
        res_row.updated_at = now_db
        db.commit()
        return True


def settle_llm_budget_reservation(
    db: Session,
    *,
    idempotency_key: str,
    model: str,
    lease_token: str | None = None,
    usage: LLMUsage | None = None,
    partial_output_chars: int = 0,
    estimated_input_tokens: int = 0,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> float:
    """Settle an active reservation with application-estimated spend & release unused remainder.

    Fenced & idempotent:
    - Old workers holding an outdated `lease_token` cannot mutate or double-charge.
    - Already `SETTLED` or `EXPIRED_UNCERTAIN` rows return their settled amount safely.
    - If execution started and provider usage is completely missing, settles conservatively
      rather than silently recording `$0.00`.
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

        ledger = _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)
        db.refresh(res_row)

        if res_row.status in (
            BudgetReservationStatus.SETTLED.value,
            BudgetReservationStatus.EXPIRED_UNCERTAIN.value,
        ):
            return float(res_row.settled_usd)
        if res_row.status in (
            BudgetReservationStatus.RELEASED.value,
            BudgetReservationStatus.EXPIRED.value,
        ):
            return 0.0
        if lease_token is not None and res_row.lease_token != lease_token:
            return 0.0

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
                est_out = max(1, partial_output_chars // 4) if partial_output_chars > 0 else 0
                in_r, out_r = _rates_for_model(model, cfg.llm_pricing_json)
                fallback_cost = (max(0, estimated_input_tokens) / 1_000_000.0) * in_r + (
                    est_out / 1_000_000.0
                ) * out_r
                settled_usd = round(min(float(res_row.reserved_usd), max(0.0, fallback_cost)), 8)
                in_tokens = estimated_input_tokens or None
                out_tokens = est_out or None
                usage_source = "estimated_fallback"
            elif res_row.execution_started_at is not None:
                # Gemini was invoked but returned no usage metadata -> never silently zero!
                settled_usd = round(float(res_row.reserved_usd or 0.0), 8)
                usage_source = "uncertain_conservative"
            else:
                settled_usd = 0.0

        now_db = _normalize_dt_for_db(db, ref)
        res_row.status = BudgetReservationStatus.SETTLED.value
        res_row.model = model
        res_row.settled_usd = round(max(0.0, float(settled_usd)), 8)
        res_row.input_tokens = in_tokens
        res_row.output_tokens = out_tokens
        res_row.usage_source = usage_source
        res_row.settled_at = now_db
        res_row.updated_at = now_db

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
    lease_token: str | None = None,
    only_if_not_started: bool = False,
    now: datetime | None = None,
) -> float:
    """Release an unused reservation safely.

    When `only_if_not_started=True`, refuses to release if a worker has already begun
    calling the LLM (preventing cancellation races from dropping in-flight accounting).
    """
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

        ledger = _lock_or_create_ledger(db, month_key=res_row.month_key, now=ref)
        db.refresh(res_row)

        if res_row.status != BudgetReservationStatus.RESERVED.value:
            return 0.0
        if lease_token is not None and res_row.lease_token != lease_token:
            return 0.0
        if only_if_not_started and res_row.execution_started_at is not None:
            return 0.0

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
