"""Pydantic response schemas for health and readiness endpoints."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    environment: str


class DependencyCheck(BaseModel):
    status: Literal["ok", "error"]
    latency_ms: int | None = None
    version: str | None = None
    workers: int | None = None
    detail: str | None = None


class ReadinessChecks(BaseModel):
    database: DependencyCheck
    pgvector: DependencyCheck
    redis: DependencyCheck
    celery: DependencyCheck


class RuntimeMetadata(BaseModel):
    embedding_model: str
    embedding_model_version: str
    embedding_dim: int
    llm_primary_provider: str
    llm_fallback_provider: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    checks: ReadinessChecks
    runtime: RuntimeMetadata
