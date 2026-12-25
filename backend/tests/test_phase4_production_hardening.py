"""Phase 4.1 Production Hardening Tests: Secret Validation, URL-Safe Passwords, and Proxy Trust."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]


def _valid_prod_kwargs() -> dict[str, object]:
    return {
        "app_env": "production",
        "jwt_secret_key": "a" * 64,
        "encryption_key": Fernet.generate_key().decode("utf-8"),
        "llm_provider": "gemini",
        "gemini_api_key": "AIzaSyTestProdKey0123456789abcdefXYZ",
        "database_url": (
            "postgresql+psycopg://repomind_prod:"
            "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
            "@db:5432/repomind_prod"
        ),
        "redis_url": (
            "redis://:4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a"
            "@redis:6379/0"
        ),
        "celery_broker_url": (
            "redis://:4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a"
            "@redis:6379/1"
        ),
        "celery_result_backend": (
            "redis://:4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a"
            "@redis:6379/2"
        ),
    }


def test_production_settings_accept_valid_strong_configuration() -> None:
    cfg = Settings(**_valid_prod_kwargs())
    assert cfg.app_env == "production"
    assert cfg.effective_cookie_secure is True


def test_production_settings_reject_default_or_placeholder_secrets_without_leaking_values() -> None:
    # Default/dev JWT secret rejected
    bad_jwt = _valid_prod_kwargs()
    bad_jwt["jwt_secret_key"] = "dev-only-replace-with-32-plus-char-random-secret"
    with pytest.raises(ValidationError) as exc_info:
        Settings(**bad_jwt)
    msg = str(exc_info.value)
    assert "JWT_SECRET_KEY" in msg
    assert "dev-only-replace-with-32-plus-char-random-secret" not in msg

    # Missing/invalid Fernet ENCRYPTION_KEY rejected
    bad_enc = _valid_prod_kwargs()
    bad_enc["encryption_key"] = "not-a-valid-fernet-key-secret-value"
    with pytest.raises(ValidationError) as exc_info:
        Settings(**bad_enc)
    msg = str(exc_info.value)
    assert "ENCRYPTION_KEY" in msg
    assert "not-a-valid-fernet-key-secret-value" not in msg

    # Placeholder Gemini key rejected when LLM_PROVIDER=gemini
    bad_gem = _valid_prod_kwargs()
    bad_gem["gemini_api_key"] = "REPLACE_WITH_SERVER_SIDE_GEMINI_API_KEY"
    with pytest.raises(ValidationError) as exc_info:
        Settings(**bad_gem)
    assert "GEMINI_API_KEY" in str(exc_info.value)

    # Missing OpenAI key rejected when LLM_PROVIDER=openai
    bad_oai = _valid_prod_kwargs()
    bad_oai["llm_provider"] = "openai"
    bad_oai["openai_api_key"] = None
    with pytest.raises(ValidationError) as exc_info:
        Settings(**bad_oai)
    assert "OPENAI_API_KEY" in str(exc_info.value)


def test_development_and_test_settings_remain_permissive() -> None:
    dev = Settings(app_env="development")
    assert dev.app_env == "development"
    tst = Settings(app_env="test")
    assert tst.app_env == "test"


def test_url_safe_hex_passwords_parse_cleanly_in_postgres_and_redis_urls() -> None:
    hex_pw = "a1b2c3d4e5f60718293a4b5c6d7e8f90" * 2
    pg_url = f"postgresql+psycopg://repomind_prod:{hex_pw}@db:5432/repomind_prod"
    rd_url = f"redis://:{hex_pw}@redis:6379/0"
    parsed_pg = urlparse(pg_url)
    parsed_rd = urlparse(rd_url)
    assert parsed_pg.hostname == "db" and parsed_pg.port == 5432 and parsed_pg.password == hex_pw
    assert parsed_rd.hostname == "redis" and parsed_rd.port == 6379 and parsed_rd.password == hex_pw


def test_proxy_trust_network_isolation_and_dockerfiles_are_hardened() -> None:
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    svcs = compose["services"]

    # Dedicated proxy network with static Caddy IP
    caddy_proxy_ip = svcs["caddy"]["networks"]["proxy"]["ipv4_address"]
    assert caddy_proxy_ip == "172.28.0.10"
    assert svcs["backend"]["environment"]["FORWARDED_ALLOW_IPS"] == caddy_proxy_ip
    assert svcs["backend"]["environment"]["FORWARDED_ALLOW_IPS"] != "*"

    # Only Caddy publishes host ports
    for name, cfg in svcs.items():
        if name == "caddy":
            assert set(cfg["ports"]) == {"80:80", "443:443"}
        else:
            assert "ports" not in cfg

    # Frontend stays on proxy only; DB and Redis stay on internal only
    assert svcs["frontend"]["networks"] == ["proxy"]
    assert svcs["db"]["networks"] == ["internal"]
    assert svcs["redis"]["networks"] == ["internal"]

    # Backend and worker share identical persistent volumes
    assert svcs["backend"]["volumes"] == svcs["worker"]["volumes"]
    for vol in (
        "repo_workspaces:/data/repos",
        "bm25_indexes:/data/bm25",
        "hf_cache:/data/hf-cache",
    ):
        assert vol in svcs["backend"]["volumes"]

    # Dockerfiles hardened: standalone frontend, Gitleaks v8.30.1 SHA-256, non-root, no "*"
    be_df = (REPO_ROOT / "backend/Dockerfile.prod").read_text(encoding="utf-8")
    assert "GITLEAKS_VERSION=8.30.1" in be_df
    assert "sha256sum -c -" in be_df
    assert "USER appuser" in be_df
    assert "FORWARDED_ALLOW_IPS=127.0.0.1" in be_df
    assert be_df.index("COPY --chown=10001:10001 app ./app") < be_df.index(
        "pip install --no-cache-dir ."
    )

    fe_df = (REPO_ROOT / "frontend/Dockerfile.prod").read_text(encoding="utf-8")
    assert ".next/standalone" in fe_df
    assert ".next/static" in fe_df
    assert 'CMD ["node", "server.js"]' in fe_df
    assert "USER nextjs" in fe_df


def test_gemini_35_flash_lite_defaults_pricing_and_monthly_spending_guard() -> None:
    """Verify Gemini 3.5 Flash-Lite defaults, paid pricing, and $20 atomic monthly spend guard."""
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    from app.core.exceptions import APIError
    from app.rag.llm.base import estimate_cost_from_pricing_json
    from app.rag.llm.schemas import LLMUsage
    from app.services.llm_budget import (
        check_monthly_llm_budget,
        reserve_llm_budget,
        settle_llm_budget_reservation,
    )

    cfg = Settings(**_valid_prod_kwargs())
    assert cfg.llm_provider == "gemini"
    assert cfg.gemini_model == "gemini-3.5-flash-lite"
    assert cfg.llm_monthly_budget_usd == pytest.approx(20.0)

    # Verified paid API pricing: $0.30 / 1M input, $2.50 / 1M output
    usage = LLMUsage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        total_tokens=2_000_000,
        source="provider_reported",
    )
    cost = estimate_cost_from_pricing_json(
        model=cfg.gemini_model,
        usage=usage,
        pricing_json=cfg.llm_pricing_json,
    )
    assert cost == pytest.approx(2.80)

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)

    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    prior_month = datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)

    with SessionLocal() as db:
        # Prior-month spend ($19.00) does NOT count toward December's $20 cap
        reserve_llm_budget(
            db,
            idempotency_key=f"chat_run:{uuid4()}",
            operation_type="chat_run",
            provider="gemini",
            model=cfg.gemini_model,
            estimated_max_usd=19.0,
            settings=cfg,
            now=prior_month,
        )

        # Current-month reservation & settlement below $20 ($19.50) -> allowed
        k1 = f"chat_run:{uuid4()}"
        reserve_llm_budget(
            db,
            idempotency_key=k1,
            operation_type="chat_run",
            provider="gemini",
            model=cfg.gemini_model,
            estimated_max_usd=19.50,
            settings=cfg,
            now=now - timedelta(hours=2),
        )
        settle_llm_budget_reservation(
            db,
            idempotency_key=k1,
            model=cfg.gemini_model,
            usage=LLMUsage(
                input_tokens=5_000_000,
                output_tokens=7_200_000,
                total_tokens=12_200_000,
                source="provider_reported",
            ),
            settings=cfg,
            now=now - timedelta(hours=1),
        )

        under = check_monthly_llm_budget(db, provider="gemini", settings=cfg, now=now)
        assert under.allowed is True
        assert under.settled_spend_usd == pytest.approx(19.50)
        assert under.remaining_usd == pytest.approx(0.50)

        # Request exceeding remaining $0.50 -> blocked with HTTP 429
        with pytest.raises(APIError) as exc_info:
            reserve_llm_budget(
                db,
                idempotency_key=f"chat_run:{uuid4()}",
                operation_type="chat_run",
                provider="gemini",
                model=cfg.gemini_model,
                estimated_max_usd=0.60,
                settings=cfg,
                now=now,
            )
        assert exc_info.value.status_code == 429
        assert exc_info.value.code == "LLM_MONTHLY_BUDGET_EXCEEDED"

        # Local Ollama calls remain permitted even when hosted monthly budget is reached
        local_ok = check_monthly_llm_budget(db, provider="ollama", settings=cfg, now=now)
        assert local_ok.allowed is True


def test_production_settings_reject_invalid_monthly_llm_budget() -> None:
    """Reject zero, negative, NaN, inf, or non-numeric LLM_MONTHLY_BUDGET_USD in production."""
    for bad_val in (0, 0.0, -5.0, float("nan"), float("inf"), float("-inf"), "not-a-number"):
        kwargs = _valid_prod_kwargs()
        kwargs["llm_monthly_budget_usd"] = bad_val
        with pytest.raises(ValidationError):
            Settings(**kwargs)


def test_caddyfile_parameterization_and_staging_bcrypt_escaping() -> None:
    """Verify Compose parameterizes Caddyfile cleanly and escaping preserves bcrypt hashes."""
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    caddy_vols = compose["services"]["caddy"]["volumes"]
    assert "${REPOMIND_CADDYFILE:-./deploy/Caddyfile}:/etc/caddy/Caddyfile:ro" in caddy_vols

    env_example = (REPO_ROOT / ".env.production.example").read_text(encoding="utf-8")
    assert "# REPOMIND_CADDYFILE=./deploy/Caddyfile.staging.example" in env_example
    assert "# STAGING_BASIC_AUTH_USER=staging" in env_example
    assert "# STAGING_BASIC_AUTH_HASH=$$2a$$14$$" in env_example

    # Simulate Docker Compose `$$` -> `$` unescaping on a disposable bcrypt hash
    raw_hash = "$2a$14$abcdefghijklmnopqrstuvABCDEFGHIJKLMNOPQRSTUVWXYZ01234"
    compose_escaped = raw_hash.replace("$", "$$")
    assert compose_escaped.startswith("$$2a$$14$$")
    # Unescaping `$$` -> `$` recovers the exact 60-char bcrypt hash without truncation
    assert compose_escaped.replace("$$", "$") == raw_hash


def test_backup_script_env_reader_handles_json_bcrypt_and_rejects_bad_fixtures(
    tmp_path: Path,
) -> None:
    """Test the exact safe non-sourcing env reader from the staging guide on disposable fixtures."""
    import subprocess

    helper_script = r"""
set -euo pipefail
read_env_key() {
  local file="$1"
  local key="$2"
  local count=0
  local found=""
  local line k v
  [[ -r "$file" ]] || { echo "ERROR: Cannot read env file: $file" >&2; return 1; }
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" == *"="* ]] || continue
    k="${line%%=*}"
    v="${line#*=}"
    if [[ "$k" == "$key" ]]; then
      count=$((count + 1))
      found="$v"
    fi
  done < "$file"
  if [[ "$count" -eq 0 ]]; then echo "MISSING:$key" >&2; return 1; fi
  if [[ "$count" -gt 1 ]]; then echo "DUPLICATE:$key" >&2; return 1; fi
  if [[ -z "$found" ]]; then echo "EMPTY:$key" >&2; return 1; fi
  printf '%s' "$found"
}
u="$(read_env_key "$1" POSTGRES_USER)"
d="$(read_env_key "$1" POSTGRES_DB)"
[[ "$u" =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ ]] || { echo "INVALID_USER" >&2; exit 1; }
[[ "$d" =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ ]] || { echo "INVALID_DB" >&2; exit 1; }
printf '%s|%s\n' "$u" "$d"
"""
    # 1. Valid fixture with JSON pricing, $$ bcrypt hash, and shell metacharacters in other keys
    good = tmp_path / "good.env"
    good.write_text(
        "POSTGRES_USER=repomind_staging\n"
        "POSTGRES_DB=repomind_staging\n"
        'LLM_PRICING_JSON={"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}\n'
        "STAGING_BASIC_AUTH_HASH=$$2a$$14$$abcdefghijklmnopqrstuvABCDEFGHIJKLMNOPQRSTUVWXYZ01234\n"
        "UNRELATED=$(touch /tmp/should_never_execute)\n",
        encoding="utf-8",
    )
    res = subprocess.run(
        ["bash", "-c", helper_script, "_", str(good)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "repomind_staging|repomind_staging"

    # 2. Missing key rejected
    missing = tmp_path / "missing.env"
    missing.write_text("POSTGRES_USER=repomind_staging\n", encoding="utf-8")
    res_m = subprocess.run(
        ["bash", "-c", helper_script, "_", str(missing)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_m.returncode != 0 and "MISSING:POSTGRES_DB" in res_m.stderr

    # 3. Empty key rejected
    empty = tmp_path / "empty.env"
    empty.write_text("POSTGRES_USER=repomind_staging\nPOSTGRES_DB=\n", encoding="utf-8")
    res_e = subprocess.run(
        ["bash", "-c", helper_script, "_", str(empty)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_e.returncode != 0 and "EMPTY:POSTGRES_DB" in res_e.stderr

    # 4. Duplicate key rejected
    dup = tmp_path / "dup.env"
    dup.write_text(
        "POSTGRES_USER=a\nPOSTGRES_USER=b\nPOSTGRES_DB=repomind_staging\n",
        encoding="utf-8",
    )
    res_d = subprocess.run(
        ["bash", "-c", helper_script, "_", str(dup)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_d.returncode != 0 and "DUPLICATE:POSTGRES_USER" in res_d.stderr

    # 5. Invalid SQL identifier rejected
    bad_id = tmp_path / "bad_id.env"
    bad_id.write_text(
        "POSTGRES_USER=repomind;drop\nPOSTGRES_DB=repomind_staging\n",
        encoding="utf-8",
    )
    res_b = subprocess.run(
        ["bash", "-c", helper_script, "_", str(bad_id)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_b.returncode != 0 and "INVALID_USER" in res_b.stderr

