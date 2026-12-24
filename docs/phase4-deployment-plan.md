# RepoMind v1.0 — Phase 4 Production Deployment Plan

> **Status:** Production preparation only (`phase4-production-prep` branch). **No infrastructure has been provisioned and no deployment has been executed.**

---

## 1. Audited Production Architecture

Based on the actual repository implementation (`backend/app/core/config.py`, `backend/app/workers/celery_app.py`, `backend/app/services/indexing_service.py`, `frontend/next.config.ts`), RepoMind runs as a single-origin reverse-proxied stack defined in [docker-compose.prod.yml](../docker-compose.prod.yml):

```mermaid
flowchart LR
    Internet["HTTPS Clients (Ports 80/443)"] --> Caddy["Caddy 2.9 (Auto-TLS + Security Headers)"]
    Caddy -->|"handle /api/* (flush_interval -1 for SSE)"| Backend["FastAPI Backend (uvicorn --workers 2, uid 10001)"]
    Caddy -->|"handle /*"| Frontend["Next.js 15 Production Server (npm run start, uid 10001)"]
    Backend -->|"Private internal network"| PG["PostgreSQL 16 + pgvector (No Public Port)"]
    Backend -->|"Private internal network + Auth"| Redis["Redis 7 (AOF + noeviction, No Public Port)"]
    Backend <-->|"Shared Named Volumes"| Storage["/data/repos · /data/bm25 · /data/hf-cache"]
    Worker["Celery Worker (concurrency=1, max-tasks-per-child=50)"] <-->|"Shared Named Volumes"| Storage
    Worker -->|"Private internal network"| PG
    Worker -->|"Private internal network + Auth"| Redis
    Migrate["One-Shot Migrate Container (alembic upgrade head)"] -->|"Runs Once Pre-Start"| PG
```

### Critical Storage Coupling Verified During Audit
- `backend/app/services/indexing_service.py` writes versioned `bm25s` indexes inside `REPO_WORKSPACE_DIR` (`/data/repos/<repo_id>/...`), while `backend` reads both sanitized repository source files (for the File Explorer) and `bm25s` indexes (for lexical/hybrid search).
- `docker-compose.prod.yml` therefore mounts the **exact same three named volumes** (`repo_workspaces:/data/repos`, `bm25_indexes:/data/bm25`, `hf_cache:/data/hf-cache`) into both `backend` and `worker` under identical non-root UID/GID `10001:10001`.
- Atomic BM25S publication (`build_and_publish_bm25_index` staging directory + atomic rename) prevents `backend` from ever reading a partial build.

---

## 2. Hosting Assumptions & Resource Sizing

**Recommended Initial Production Target:** Single hardened Linux VM (4 vCPU, 8 GB RAM, 80 GB encrypted SSD) running Docker Engine + Compose v2 (estimated **\$15–\$45/month** plus metered Gemini API usage).

| Service | Container Image | CPU Limit | RAM Limit | Notes |
| :--- | :--- | ---: | ---: | :--- |
| `caddy` | `caddy:2.9-alpine` | 0.5 | 256 MB | Auto-HTTPS via Let's Encrypt; `flush_interval -1` for SSE |
| `frontend` | `frontend/Dockerfile.prod` | 1.0 | 512 MB | Multi-stage Next.js `npm run start`, non-root `nextjs` |
| `backend` | `backend/Dockerfile.prod` | 2.0 | 2.0 GB | `uvicorn --workers 2`, non-root `appuser`, no `--reload` |
| `worker` | `backend/Dockerfile.prod` | 2.0 | 3.0 GB | Celery `--concurrency=1 --max-tasks-per-child=50` |
| `db` | `pgvector/pgvector:pg16` | 2.0 | 2.0 GB | `vector` + `pgcrypto` extensions (`0001_enable_pgvector`) |
| `redis` | `redis:7-alpine` | 0.5 | 384 MB | `--maxmemory 256mb --maxmemory-policy noeviction --appendonly yes` |

### ML Model Memory Footprint (`worker` & `backend`)
- `BAAI/bge-small-en-v1.5` (384d, ~133 MB weights) + PyTorch CPU runtime: ~600–900 MB RSS.
- `cross-encoder/ms-marco-MiniLM-L-6-v2` (~90 MB weights): ~350–500 MB RSS.
- Combined peak during batch embedding (`EMBEDDING_BATCH_SIZE=32`) + reranking + Tree-sitter parsing stays safely inside the 3.0 GB worker limit with `--concurrency=1` and `--max-tasks-per-child=50` recycling long-lived Python heap fragmentation.

---

## 3. Production Security Controls

- **Single-Origin Host-Only Cookies:** Caddy serves both `/` and `/api/*` on `https://$REPOMIND_DOMAIN`. Leaving `COOKIE_DOMAIN` empty issues host-only `HttpOnly; Secure; SameSite=Lax` cookies enforced by `Settings.effective_cookie_secure` (`APP_ENV=production`).
- **CSRF & CORS:** Double-Submit CSRF (`X-CSRF-Token`) required on all mutating endpoints; `CORS_ALLOWED_ORIGINS` locked to the single HTTPS origin.
- **Zero Hardcoded Credentials:** `docker-compose.prod.yml` uses `${VAR:?required}` fail-fast guards for `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `REPOMIND_DOMAIN`, and `CADDY_ACME_EMAIL`. Template values in [`.env.production.example`](../.env.production.example) are placeholders only.
- **Private Data Plane:** PostgreSQL (`5432`) and Redis (`6379`) live exclusively on the `internal: true` Docker network with zero host port mappings; Redis requires `--requirepass`.
- **Non-Root Containers:** Both `backend/Dockerfile.prod` (`appuser`, UID 10001) and `frontend/Dockerfile.prod` (`nextjs`, UID 10001) drop root privileges.

---

## 4. Database Migrations & Redis Recovery Behaviour

- **Safe Single-Runner Migrations:** The one-shot `migrate` service executes `alembic upgrade head` once and exits (`restart: "no"`). `backend` and `worker` wait for `migrate: condition: service_completed_successfully`, preventing concurrent migration races across multiple Uvicorn workers or replicas.
- **Required PostgreSQL Extensions:** Verified in `0001_enable_pgvector.py` (`CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pgcrypto;`).
- **Redis `noeviction` Exhaustion Behaviour:** Because Celery queues and Redis Streams must never be silently dropped, Redis uses `--maxmemory-policy noeviction`. If Redis hits 256 MB (e.g., stuck chat streams or huge backlog), writes return `OOM command not allowed` instead of corrupting queues. **Recovery:** inspect stream lengths (`XLEN`), trim stale completed chat/job streams, verify worker liveness, and raise `--maxmemory` if sustained concurrency grows.

---

## 5. Monitoring, Backups & Rollback

- **Health & Readiness:** External uptime checks poll `GET https://$REPOMIND_DOMAIN/api/v1/health` (liveness) and `GET https://$REPOMIND_DOMAIN/api/v1/ready` (DB, `pgvector`, Redis, Celery ping).
- **Alert Thresholds:** `/api/v1/ready` returning `503`, Celery worker healthcheck failure, Redis memory > 80% of `maxmemory`, PostgreSQL disk > 80%, or sustained HTTP 5xx > 1%.
- **Backups & Rollback:** Full encrypted `pg_dump`, off-machine retention (14–30 days), restore drill, and immutable `GIT_SHA` rollback steps are documented in [docs/runbooks/backup-and-rollback.md](runbooks/backup-and-rollback.md).

---

## 6. Remaining Risks & Pre-Deployment Blockers

1. **Multi-Node Scaling:** Scaling `backend` and `worker` across *multiple* VMs will require replacing local Docker volumes (`/data/repos`, `/data/bm25`) with a shared POSIX/NFS store (e.g., AWS EFS) or syncing versioned BM25S tarballs via object storage.
2. **Docker Build Verification on Target Host:** Docker is not installed on the local macOS development laptop; `docker compose -f docker-compose.prod.yml build` and runtime smoke tests must be executed on a Docker-enabled host or CI runner before public launch.
3. **Production Secret Provisioning & Domain DNS:** Fresh `JWT_SECRET_KEY`, `ENCRYPTION_KEY`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `GEMINI_API_KEY` (with billing cap), and DNS `A`/`AAAA` records are intentionally deferred until explicit Phase 4 deployment approval.
