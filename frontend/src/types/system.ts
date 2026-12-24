export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
}

export interface DependencyCheck {
  status: "ok" | "error";
  latency_ms?: number | null;
  version?: string | null;
  workers?: number | null;
  detail?: string | null;
}

export interface ReadinessResponse {
  status: "ready" | "degraded";
  checks: {
    database: DependencyCheck;
    pgvector: DependencyCheck;
    redis: DependencyCheck;
    celery: DependencyCheck;
  };
  runtime: {
    embedding_model: string;
    embedding_model_version: string;
    embedding_dim: number;
    llm_primary_provider: string;
    llm_fallback_provider: string;
  };
}

export interface ConnectivitySnapshot {
  apiBaseUrl: string;
  checkedAt: string;
  roundtripMs: number;
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  httpStatus: number | null;
  error: string | null;
}
