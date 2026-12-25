"""Phase 5.1 Atomic Global Monthly LLM Budget Guard & Concurrency Tests."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.database import Base
from app.core.exceptions import APIError
from app.models.llm_budget import BudgetReservationStatus, LlmBudgetReservation
from app.rag.llm.gemini import _extract_gemini_usage
from app.rag.llm.schemas import LLMGenerateResult, LLMModelInfo, LLMUsage
from app.services.impact.impact_explanations import generate_optional_ai_explanation
from app.services.llm_budget import (
    get_monthly_budget_status,
    release_llm_budget_reservation,
    reserve_llm_budget,
    settle_llm_budget_reservation,
)


def _make_session_factory(tmp_path: Path):
    db_path = tmp_path / "budget_guard.sqlite3"
    engine = create_engine(
        f"sqlite:///{db_path}",
        future=True,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _staging_settings(budget_usd: float = 20.0) -> Settings:
    return Settings(
        app_env="test",
        llm_provider="gemini",
        gemini_model="gemini-3.5-flash-lite",
        llm_pricing_json=(
            '{"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}'
        ),
        llm_monthly_budget_usd=budget_usd,
    )


def test_budget_just_below_exact_and_exceeding_cap(tmp_path: Path) -> None:
    SessionLocal = _make_session_factory(tmp_path)
    cfg = _staging_settings(budget_usd=20.0)
    now = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)

    with SessionLocal() as db:
        # 1. Request just below the budget ($19.00 reserved, settled at $18.00)
        k1 = f"chat_run:{uuid4()}"
        h1 = reserve_llm_budget(
            db,
            idempotency_key=k1,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=19.00,
            settings=cfg,
            now=now,
        )
        assert h1.reserved_usd == pytest.approx(19.00)
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.reserved_spend_usd == pytest.approx(19.00)
        assert st.settled_spend_usd == pytest.approx(0.0)
        assert st.remaining_usd == pytest.approx(1.00)

        # Settle with actual provider-reported tokens costing $18.00 (releases $19.00 reservation)
        settled = settle_llm_budget_reservation(
            db,
            idempotency_key=k1,
            model="gemini-3.5-flash-lite",
            usage=LLMUsage(
                input_tokens=10_000_000,
                output_tokens=6_000_000,
                total_tokens=16_000_000,
                source="provider_reported",
            ),
            settings=cfg,
            now=now,
        )
        assert settled == pytest.approx(18.00)
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.settled_spend_usd == pytest.approx(18.00)
        assert st.reserved_spend_usd == pytest.approx(0.0)
        assert st.remaining_usd == pytest.approx(2.00)

        # 2. Request reaching the exact $20.00 budget ($2.00 remaining) -> allowed
        k2 = f"chat_run:{uuid4()}"
        reserve_llm_budget(
            db,
            idempotency_key=k2,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=2.00,
            settings=cfg,
            now=now,
        )
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.committed_spend_usd == pytest.approx(20.00)
        assert st.remaining_usd == pytest.approx(0.0)

        # 3. Any further request exceeds $20.00 -> blocked with HTTP 429
        with pytest.raises(APIError) as exc_info:
            reserve_llm_budget(
                db,
                idempotency_key=f"chat_run:{uuid4()}",
                operation_type="chat_run",
                provider="gemini",
                model="gemini-3.5-flash-lite",
                estimated_max_usd=0.01,
                settings=cfg,
                now=now,
            )
        assert exc_info.value.status_code == 429
        assert exc_info.value.code == "LLM_MONTHLY_BUDGET_EXCEEDED"


def test_two_simultaneous_requests_competing_for_remaining_budget(tmp_path: Path) -> None:
    """Only one of two simultaneous requests competing for the last $0.50 may succeed."""
    SessionLocal = _make_session_factory(tmp_path)
    cfg = _staging_settings(budget_usd=20.0)
    now = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)

    # Pre-seed $19.50 settled spend, leaving exactly $0.50 remaining
    with SessionLocal() as db:
        seed_key = f"chat_run:{uuid4()}"
        reserve_llm_budget(
            db,
            idempotency_key=seed_key,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=19.50,
            settings=cfg,
            now=now,
        )
        settle_llm_budget_reservation(
            db,
            idempotency_key=seed_key,
            model="gemini-3.5-flash-lite",
            usage=LLMUsage(
                input_tokens=5_000_000,
                output_tokens=7_200_000,
                total_tokens=12_200_000,
                source="provider_reported",
            ),
            settings=cfg,
            now=now,
        )

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def _compete(idx: int) -> None:
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            try:
                reserve_llm_budget(
                    db,
                    idempotency_key=f"chat_run:concurrent-{idx}-{uuid4()}",
                    operation_type="chat_run",
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    estimated_max_usd=0.40,
                    settings=cfg,
                    now=now,
                )
                with lock:
                    results.append("reserved")
            except APIError as exc:
                assert exc.status_code == 429
                assert exc.code == "LLM_MONTHLY_BUDGET_EXCEEDED"
                with lock:
                    results.append("rejected")

    t1 = threading.Thread(target=_compete, args=(1,))
    t2 = threading.Thread(target=_compete, args=(2,))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert sorted(results) == ["rejected", "reserved"]
    with SessionLocal() as db:
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.committed_spend_usd == pytest.approx(19.90)
        assert st.committed_spend_usd <= 20.00


def test_failed_release_cancelled_streaming_retry_idempotency_and_worker_crash(
    tmp_path: Path,
) -> None:
    SessionLocal = _make_session_factory(tmp_path)
    cfg = _staging_settings(budget_usd=20.0)
    now = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)

    with SessionLocal() as db:
        # 1. Failed generation before tokens -> full reservation released
        k_fail = f"chat_run:{uuid4()}"
        reserve_llm_budget(
            db,
            idempotency_key=k_fail,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=1.00,
            settings=cfg,
            now=now,
        )
        released = release_llm_budget_reservation(db, idempotency_key=k_fail, now=now)
        assert released == pytest.approx(1.00)
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.reserved_spend_usd == pytest.approx(0.0)
        assert st.settled_spend_usd == pytest.approx(0.0)

        # 2. Cancelled mid-stream without provider usage -> conservative partial settlement
        k_cancel = f"chat_run:{uuid4()}"
        reserve_llm_budget(
            db,
            idempotency_key=k_cancel,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=1.00,
            settings=cfg,
            now=now,
        )
        partial_settled = settle_llm_budget_reservation(
            db,
            idempotency_key=k_cancel,
            model="gemini-3.5-flash-lite",
            usage=None,
            partial_output_chars=800,  # ~200 tokens
            estimated_input_tokens=2000,
            settings=cfg,
            now=now,
        )
        assert 0.0 < partial_settled < 1.00
        # Calling settle a second time (retry) MUST NOT double-charge
        again = settle_llm_budget_reservation(
            db,
            idempotency_key=k_cancel,
            model="gemini-3.5-flash-lite",
            usage=None,
            partial_output_chars=800,
            estimated_input_tokens=2000,
            settings=cfg,
            now=now,
        )
        assert again == pytest.approx(partial_settled)
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.reserved_spend_usd == pytest.approx(0.0)
        assert st.settled_spend_usd == pytest.approx(partial_settled)

        # 3. Retry with same idempotency_key while RESERVED never double-reserves
        k_retry = f"chat_run:{uuid4()}"
        h_a = reserve_llm_budget(
            db,
            idempotency_key=k_retry,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=2.50,
            settings=cfg,
            now=now,
        )
        h_b = reserve_llm_budget(
            db,
            idempotency_key=k_retry,
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=2.50,
            settings=cfg,
            now=now,
        )
        assert h_a.reservation_id == h_b.reservation_id
        st = get_monthly_budget_status(db, settings=cfg, now=now)
        assert st.reserved_spend_usd == pytest.approx(2.50)

        # 4. Worker crash / restart during in-flight request -> expired reservation reclaimed
        later = now + timedelta(minutes=20)
        st_after_crash = get_monthly_budget_status(db, settings=cfg, now=later)
        assert st_after_crash.reserved_spend_usd == pytest.approx(0.0)
        row = db.scalar(
            select(LlmBudgetReservation).where(LlmBudgetReservation.idempotency_key == k_retry)
        )
        assert row is not None and row.status == BudgetReservationStatus.EXPIRED.value


def test_month_boundary_reset_and_global_cross_workspace_budget(tmp_path: Path) -> None:
    SessionLocal = _make_session_factory(tmp_path)
    cfg = _staging_settings(budget_usd=20.0)
    dec_time = datetime(2026, 12, 31, 23, 55, 0, tzinfo=UTC)
    jan_time = datetime(2027, 1, 1, 0, 5, 0, tzinfo=UTC)

    ws_a = uuid4()
    ws_b = uuid4()

    with SessionLocal() as db:
        # Workspace A consumes $19.50 of the global $20.00 December budget
        reserve_llm_budget(
            db,
            idempotency_key=f"chat_run:{uuid4()}",
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            workspace_id=ws_a,
            estimated_max_usd=19.50,
            settings=cfg,
            now=dec_time,
        )

        # Workspace B shares the SAME global cap -> $0.60 request in December rejected
        with pytest.raises(APIError) as exc_info:
            reserve_llm_budget(
                db,
                idempotency_key=f"chat_run:{uuid4()}",
                operation_type="chat_run",
                provider="gemini",
                model="gemini-3.5-flash-lite",
                workspace_id=ws_b,
                estimated_max_usd=0.60,
                settings=cfg,
                now=dec_time,
            )
        assert exc_info.value.status_code == 429

        # On January 1st UTC, the new month ledger resets to $0.00 -> Workspace B succeeds
        st_jan = get_monthly_budget_status(db, settings=cfg, now=jan_time)
        assert st_jan.month_key == "2027-01"
        assert st_jan.committed_spend_usd == pytest.approx(0.0)
        h_jan = reserve_llm_budget(
            db,
            idempotency_key=f"chat_run:{uuid4()}",
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            workspace_id=ws_b,
            estimated_max_usd=0.60,
            settings=cfg,
            now=jan_time,
        )
        assert h_jan.month_key == "2027-01"


def test_impact_explanation_uses_atomic_budget_and_falls_back_when_exhausted(
    tmp_path: Path,
) -> None:
    SessionLocal = _make_session_factory(tmp_path)
    cfg = _staging_settings(budget_usd=20.0)
    now = datetime.now(UTC)

    class _FakeAdapter:
        def is_configured(self) -> bool:
            return True

        def get_model_info(self) -> LLMModelInfo:
            return LLMModelInfo(provider="gemini", model="gemini-3.5-flash-lite")

        def generate_text(self, messages, **kwargs) -> LLMGenerateResult:
            return LLMGenerateResult(
                content="Concise grounded impact summary.",
                provider="gemini",
                model="gemini-3.5-flash-lite",
                usage=LLMUsage(
                    input_tokens=1000,
                    output_tokens=200,
                    total_tokens=1200,
                    source="provider_reported",
                ),
            )

    class _FakeRouter:
        default_provider = "gemini"

        def get_adapter(self, provider: str):
            return _FakeAdapter()

    with SessionLocal() as db:
        # 1. Under budget -> generates AI explanation and settles reservation
        with (
            patch(
                "app.services.impact.impact_explanations.build_llm_router",
                return_value=_FakeRouter(),
            ),
            patch("app.services.llm_budget.get_settings", return_value=cfg),
        ):
            text, meta = generate_optional_ai_explanation(
                repository_name="demo-repo",
                deterministic_summary="1 symbol modified.",
                top_items=[],
                tests=[],
                apis=[],
                warnings=[],
                db=db,
                analysis_id=uuid4(),
                workspace_id=uuid4(),
            )
            assert text == "Concise grounded impact summary."
            assert meta["status"] == "generated"
            st = get_monthly_budget_status(db, settings=cfg, now=now)
            assert st.reserved_spend_usd == pytest.approx(0.0)
            assert st.settled_spend_usd > 0.0

        # 2. Exhaust the $20.00 global budget -> impact explanation falls back deterministically
        reserve_llm_budget(
            db,
            idempotency_key=f"chat_run:{uuid4()}",
            operation_type="chat_run",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_max_usd=round(20.0 - st.settled_spend_usd, 6),
            settings=cfg,
            now=now,
        )
        with (
            patch(
                "app.services.impact.impact_explanations.build_llm_router",
                return_value=_FakeRouter(),
            ),
            patch("app.services.llm_budget.get_settings", return_value=cfg),
        ):
            text2, meta2 = generate_optional_ai_explanation(
                repository_name="demo-repo",
                deterministic_summary="1 symbol modified.",
                top_items=[],
                tests=[],
                apis=[],
                warnings=[],
                db=db,
                analysis_id=uuid4(),
                workspace_id=uuid4(),
            )
            assert text2 is None
            assert meta2["status"] == "fallback_budget_exceeded"


def test_gemini_usage_extractor_includes_all_billable_token_categories() -> None:
    fake_resp = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=1000,
            tool_use_prompt_token_count=250,
            candidates_token_count=400,
            thoughts_token_count=300,
            total_token_count=1950,
        )
    )
    usage = _extract_gemini_usage(fake_resp)
    assert usage is not None
    assert usage.input_tokens == 1250
    assert usage.output_tokens == 700
    assert usage.total_tokens == 1950
    assert usage.source == "provider_reported"
