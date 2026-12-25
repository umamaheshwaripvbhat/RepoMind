# RepoMind — Backup, Disaster Recovery & Rollback Runbook

> **Scope:** Operational procedures for RepoMind production deployments using `docker-compose.prod.yml`. No cloud storage accounts are provisioned or connected by this runbook.

---

## 1. PostgreSQL Encrypted Backups (14–30 Day Retention)

PostgreSQL 16 (`pgvector`) is RepoMind's system of record (users, workspaces, RBAC, repositories, AST symbols, chunks + 384d vectors, versioned architecture graphs, conversations, citations, and change-impact reports).

### Daily Encrypted Backup Procedure (Host Cron / Systemd Timer)

```bash
#!/usr/bin/env bash
set -euo pipefail

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_DIR="/var/backups/repomind/postgres"
mkdir -p "$OUT_DIR"

# 1. Dump PostgreSQL in compressed custom format from the private container
./deploy/compose-prod.sh status >/dev/null
docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc --no-owner \
  > "${OUT_DIR}/repomind_${STAMP}.dump"

# 2. Encrypt at rest before off-machine upload (age or GPG public key stored off-host)
age -r "${BACKUP_AGE_PUBLIC_KEY}" \
  -o "${OUT_DIR}/repomind_${STAMP}.dump.age" \
  "${OUT_DIR}/repomind_${STAMP}.dump"

# 3. Remove unencrypted local dump immediately
rm -f "${OUT_DIR}/repomind_${STAMP}.dump"

# 4. Upload encrypted artifact to off-machine object storage (e.g., S3 / Cloudflare R2 / Backblaze B2)
#    Configure lifecycle rule on the remote bucket for 14-30 day retention and Object Lock/versioning.
#    Example (uncomment once storage target is approved):
#    aws s3 cp "${OUT_DIR}/repomind_${STAMP}.dump.age" "s3://<bucket>/repomind/postgres/"

# 5. Enforce local 14-day retention
find "$OUT_DIR" -name "repomind_*.dump.age" -mtime +14 -delete
```

### Off-Machine Storage Requirements
- **Encryption:** Encrypt dumps *before* leaving the VM (`age` or `gpg`), with the decryption private key stored strictly outside the production host (e.g., hardware key / password manager).
- **Retention:** Minimum **14 days** daily snapshots (recommended **30 days** on off-machine object storage with versioning enabled).
- **Restore Drills:** Perform a monthly test restore into a disposable `pgvector/pgvector:pg16` container and verify `SELECT COUNT(*) FROM repositories;` and `SELECT extversion FROM pg_extension WHERE extname='vector';`.

---

## 2. Database Restore Procedure

```bash
# 1. Stop application traffic and background workers to prevent concurrent writes
docker compose --env-file .env.production -f docker-compose.prod.yml stop backend worker

# 2. Decrypt the target backup archive
age -d -i /secure/path/backup.key \
  -o /tmp/repomind_restore.dump \
  /var/backups/repomind/postgres/repomind_<STAMP>.dump.age

# 3. Restore into a clean target database (ensure pgvector & pgcrypto exist)
docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  psql -U "${POSTGRES_USER}" -d postgres -c "DROP DATABASE IF EXISTS ${POSTGRES_DB}; CREATE DATABASE ${POSTGRES_DB};"

docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -c "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pgcrypto;"

docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  pg_restore -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --no-owner --single-transaction \
  < /tmp/repomind_restore.dump

# 4. Remove decrypted temporary file and restart services
rm -f /tmp/repomind_restore.dump
./deploy/compose-prod.sh up backend worker
```

---

## 3. Repository & BM25S Storage Recovery

- `/data/repos` (sanitized repo clones/uploads) and `/data/bm25` (versioned `bm25s` indexes) are **derived/reproducible** from the source GitHub URLs or re-uploaded ZIP archives.
- If the repository volume is lost while PostgreSQL is intact:
  1. Recreate the empty named volumes (`repo_workspaces`, `bm25_indexes`) owned by UID/GID `10001:10001`.
  2. Trigger repository re-ingestion (for GitHub repos) or re-upload (for ZIP repos), followed by Parse → Index → Graph Rebuild; atomic index publication guarantees no corrupt state during rebuild.
- Optional: Snapshot `/data/repos` weekly if ZIP-uploaded repositories cannot be easily re-uploaded by users.

---

## 4. Immutable Docker Image Tagging & Rollback Procedure

### Release Tagging Convention
Always build and tag images with the exact Git commit SHA — never deploy mutable `:latest` tags:

```bash
export GIT_SHA="$(git rev-parse --short=12 HEAD)"
export REPOMIND_BACKEND_IMAGE="ghcr.io/<org>/repomind-backend:${GIT_SHA}"
export REPOMIND_FRONTEND_IMAGE="ghcr.io/<org>/repomind-frontend:${GIT_SHA}"
```

### Pre-Deploy Safety Gate
1. Take an encrypted `pg_dump` snapshot *immediately before* running `migrate` (`alembic upgrade head`).
2. Record the previous known-good `PREV_GIT_SHA`.

### Application Rollback (Backward-Compatible Migration)
```bash
# 1. Switch image tags in .env.production back to PREV_GIT_SHA
export REPOMIND_BACKEND_IMAGE="ghcr.io/<org>/repomind-backend:${PREV_GIT_SHA}"
export REPOMIND_FRONTEND_IMAGE="ghcr.io/<org>/repomind-frontend:${PREV_GIT_SHA}"

# 2. Recreate backend, worker, and frontend using the previous immutable images
./deploy/compose-prod.sh up --no-build backend worker frontend

# 3. Verify health and readiness
curl -fsS "https://${REPOMIND_DOMAIN}/api/v1/health"
curl -fsS "https://${REPOMIND_DOMAIN}/api/v1/ready"
```

### Migration Compatibility & Recovery Risks
- **Expand-and-Contract Rule:** Prefer additive migrations (new nullable columns/tables) so rolling back application code to `PREV_GIT_SHA` works *without* running `alembic downgrade`.
- **Destructive Migrations:** If a release dropped or renamed columns and must be rolled back, **stop `backend` and `worker` first** and restore the pre-deploy `pg_dump` snapshot (Section 2) rather than relying solely on `alembic downgrade`, which cannot recover dropped data.
