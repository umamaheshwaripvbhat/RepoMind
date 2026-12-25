# RepoMind v1.0 — Phase 4 Production Deployment Plan

> **Status:** Production preparation only (`phase4-production-prep` branch). **No infrastructure has been provisioned, no DNS has been changed, and no deployment has been executed.**

---

## 1. Audited Production Architecture

Based on the actual repository implementation (`backend/app/core/config.py`, `backend/app/workers/celery_app.py`, `backend/app/services/indexing_service.py`, `frontend/next.config.ts`), RepoMind runs as a single-origin reverse-proxied stack defined in [docker-compose.prod.yml](../docker-compose.prod.yml) and invoked exclusively through [`./deploy/compose-prod.sh`](../deploy/compose-prod.sh):

```mermaid
flowchart LR
    Internet["HTTPS Clients (Ports 80/443)"] --> Caddy["Caddy 2.9 (public + proxy 172.28.0.10)"]
    Caddy -->|"proxy net: /api/* (flush_interval -1)"| Backend["FastAPI Backend (uvicorn --forwarded-allow-ips 172.28.0.10)"]
    Caddy -->|"proxy net: /*"| Frontend["Next.js 15 Standalone (node server.js, uid 10001)"]
    Backend -->|"internal net (private)"| PG["PostgreSQL 16 + pgvector (No Public Port)"]
    Backend -->|"internal net + auth"| Redis["Redis 7 (AOF + noeviction, No Public Port)"]
    Backend <-->|"Shared Named Volumes"| Storage["/data/repos · /data/bm25 · /data/hf-cache"]
    Worker["Celery Worker (concurrency=1, max-tasks-per-child=50)"] <-->|"Shared Named Volumes"| Storage
    Worker -->|"internal net (private)"| PG
    Worker -->|"internal net + auth"| Redis
    Migrate["One-Shot Migrate Container (alembic upgrade head)"] -->|"Runs Once Pre-Start"| PG
```

### Critical Storage Coupling Verified During Audit
- `backend/app/services/indexing_service.py` writes versioned `bm25s` indexes inside `REPO_WORKSPACE_DIR` (`/data/repos/<repo_id>/...`), while `backend` reads both sanitized repository source files (File Explorer) and `bm25s` indexes (lexical/hybrid search).
- `docker-compose.prod.yml` mounts the **exact same three named volumes** (`repo_workspaces:/data/repos`, `bm25_indexes:/data/bm25`, `hf_cache:/data/hf-cache`) into both `backend` and `worker` under identical non-root UID/GID `10001:10001`.
- Atomic BM25S publication (staging directory + verify + atomic rename) prevents `backend` from reading a partial build.

---

## 2. Resource Sizing & Memory Capacity Assessment

### Container Memory Limits Audit (`docker-compose.prod.yml`)

| Service | Container Image | CPU Limit | RAM Limit | Runtime Role & Memory Drivers |
| :--- | :--- | ---: | ---: | :--- |
| `caddy` | `caddy:2.9-alpine` | 0.5 | 256 MiB | Auto-TLS + HTTP/2 + unbuffered SSE proxy |
| `frontend` | `frontend/Dockerfile.prod` | 1.0 | 512 MiB | Next.js standalone (`node server.js`), zero devDeps |
| `backend` | `backend/Dockerfile.prod` | 2.0 | 2.0 GiB | 2 Uvicorn workers + query embedding + optional Cross-Encoder reranking |
| `worker` | `backend/Dockerfile.prod` | 2.0 | 3.0 GiB | Celery (`--concurrency=1`, `--max-tasks-per-child=50`), batch BGE embedding + Tree-sitter + NetworkX |
| `db` | `pgvector/pgvector:pg16` | 2.0 | 2.0 GiB | PostgreSQL buffers + `pgvector` HNSW index memory |
| `redis` | `redis:7-alpine` | 0.5 | 384 MiB | `--maxmemory 256mb --maxmemory-policy noeviction --appendonly yes` |
| **Sum of Container Limits** | — | **8.0 vCPU max** | **8.125 GiB** | **Exceeds an 8 GB VM before OS, Docker daemon, and page-cache overhead** |

### Workload Memory Evaluation & Staging VM Recommendation
- **Why an 8 GB VM is NOT sufficient:** Configured container ceilings alone total **8.125 GiB** before Linux kernel, Docker Engine, and filesystem page cache (~1–1.5 GiB). Under concurrent repository ingestion (`worker` running `BAAI/bge-small-en-v1.5` batch embedding + Tree-sitter + NetworkX) and simultaneous hybrid/reranked search or chat (`backend` running 2 Uvicorn workers + `cross-encoder/ms-marco-MiniLM-L-6-v2`), an 8 GB host risks OOM kills or heavy swap thrashing.
- **Model & Cache Footprint:**
  - `BAAI/bge-small-en-v1.5` (~133 MB on disk in `/data/hf-cache`) + PyTorch CPU runtime: ~600–900 MiB RSS per process that loads it.
  - `cross-encoder/ms-marco-MiniLM-L-6-v2` (~90 MB on disk) + PyTorch runtime: ~350–500 MiB RSS when reranking is invoked.
  - Because `backend` runs `--workers 2`, each Uvicorn worker that serves dense/reranked search can hold its own model copy unless warmed/shared, making the 2 GiB backend limit tight under concurrent search load.
- **Recommended Planning Candidate:** **16 GB RAM / 4 vCPU Linux VM with 80–100 GB encrypted SSD** (estimated **\$30–\$65/month** plus metered Gemini API usage).
  - *Honest uncertainty:* **16 GB is a planning candidate**, not an automatically verified requirement. Before public launch, run a staging load test (concurrent ingestion of a medium repo + 5 simultaneous hybrid-reranked searches + SSE chat) and measure actual RSS (`docker stats`) to confirm whether `backend` needs `--workers 1` or a tuned memory ceiling.

---

## 3. Production Security & Proxy Hardening

- **Narrowly Scoped Proxy Trust (No `--forwarded-allow-ips "*"`):**
  - `docker-compose.prod.yml` defines a dedicated internal `proxy` network (`172.28.0.0/24`) where Caddy holds static IP **`172.28.0.10`**.
  - `backend` sets `FORWARDED_ALLOW_IPS="172.28.0.10"` (and `Dockerfile.prod` defaults safely to `127.0.0.1`), so Uvicorn trusts `X-Forwarded-*` headers **only** from Caddy.
  - `frontend` attaches only to `proxy` (no DB/Redis access, no public ports). `db`, `redis`, and `migrate` attach only to `internal` (`internal: true`).
- **Single-Origin Host-Only Cookies:** Caddy serves `/` and `/api/*` on `https://$REPOMIND_DOMAIN`. Leaving `COOKIE_DOMAIN` empty issues host-only `HttpOnly; Secure; SameSite=Lax` cookies enforced by `Settings.effective_cookie_secure` (`APP_ENV=production`).
- **Fail-Fast Production Secret Validation (`backend/app/core/config.py`):** When `APP_ENV=production`, startup refuses to boot if `JWT_SECRET_KEY` is default/placeholder/<32 chars, if `ENCRYPTION_KEY` is missing/invalid Fernet, if the selected `LLM_PROVIDER` key is missing/placeholder, or if DB/Redis URLs fail URI parsing — without ever printing secret values.
- **URL-Safe Hex Passwords:** `.env.production.example` documents `openssl rand -hex 32` for `POSTGRES_PASSWORD` and `REDIS_PASSWORD` so special URI characters (`@`, `:`, `/`, `?`, `#`, `%`) never break connection string interpolation.
- **Verified Gitleaks Binary:** `backend/Dockerfile.prod` pins **Gitleaks `v8.30.1`** and verifies the official `amd64`/`arm64` SHA-256 checksum via `sha256sum -c` before extraction.
- **Reliable Compose Wrapper:** Always run `./deploy/compose-prod.sh <config|build|status|logs|migrate|up|down>` so `--env-file .env.production` is passed for Compose-file interpolation without exposing secrets.

---

## 4. Database Migrations, Redis Recovery & Monitoring

- **One-Shot Migrations:** `migrate` executes `alembic upgrade head` once (`restart: "no"`); `backend` and `worker` wait for `migrate: condition: service_completed_successfully`.
- **PostgreSQL Extensions:** `0001_enable_pgvector.py` enables `vector` and `pgcrypto`.
- **Redis `noeviction` Recovery:** If Redis reaches `256mb`, writes return `OOM command not allowed` instead of dropping Celery jobs or SSE streams. Inspect `XLEN` on completed streams, verify worker health, trim stale streams, or increase `--maxmemory`.
- **Monitoring:** Poll `GET /api/v1/health` (liveness) and `GET /api/v1/ready` (DB, `pgvector`, Redis, Celery). Alert on `503`, worker OOM/restarts, Redis memory > 80%, disk > 80%, or 5xx spikes.
- **Backups & Rollback:** See [docs/runbooks/backup-and-rollback.md](runbooks/backup-and-rollback.md).

---

## 5. Remaining Pre-Deployment Blockers

1. **Staging Load Measurement:** Validate actual RSS of `backend` (`--workers 2`) and `worker` under concurrent ingestion + reranked search on a 16 GB staging VM.
2. **Production Secrets & Domain:** Provision `.env.production` (`chmod 600`), DNS records for `REPOMIND_DOMAIN`, Gemini API billing cap, and off-machine encrypted backup bucket only after explicit deployment approval.
3. **Multi-Node Scaling (Future):** Scaling across multiple hosts requires shared POSIX/NFS storage or object-store BM25S synchronization.
