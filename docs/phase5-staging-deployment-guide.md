# RepoMind — Phase 5.1: Final Private Staging Deployment Guide

> **Verified `main` Commit:** `3db5cbfae5762609b12b81b9a24987a7b5ca8896` (`3db5cbf`)  
> **Portfolio Milestone Preserved:** `92fcd993d04096a78b72e3fadb318e1078129533` (`92fcd99`)  
> **Preparation Branch:** `phase5-staging-prep` (no changes to `main`)  
> **Status:** Planning & configuration preparation only. **No hosting purchased, no VM provisioned, no DNS configured, no secrets or API keys created, no R2 bucket created, and nothing deployed.**

---

## 1. Recommended Staging Architecture & Hosting Provider

### Hosting Selection
- **Provider:** **DigitalOcean**
- **Region:** **Bengaluru (`BLR1`)** — local Indian region near Bengaluru *(note: actual round-trip latency will be measured during staging verification rather than assumed upfront)*.
- **Instance:** **Basic Droplet — Regular**
  - **8 vCPU** (shared)
  - **16 GB RAM**
  - **320 GB SSD**
  - **6 TB outbound transfer**
  - **Current listed base price:** **\$96.00/month** (\$0.14286/hour, 672-hour monthly cap).
- **Operating System:** Ubuntu 24.04 LTS (x86_64).
- **Deployment Cadence:** **Five-day validation sprint (120 hours)** rather than continuous 24/7 hosting. Destroy the Droplet immediately after validation completes to stop compute billing *(powering off a Droplet does NOT stop billing)*.

### Stack Topology (Single VM, Docker Compose Production Config)
- **Caddy 2.9** (`caddy:2.9-alpine`, static `172.28.0.10` on internal `proxy` network): Automatic HTTPS for `staging.<YOUR_DOMAIN>`, **HTTP Basic Auth** (plus optional IP allowlist) protecting both frontend and `/api/*`, and `flush_interval -1` for unbuffered SSE streaming.
- **Next.js 15 Standalone Frontend** (`frontend/Dockerfile.prod`, non-root `nextjs` UID `10001`, 512 MiB limit).
- **FastAPI Backend** (`backend/Dockerfile.prod`, non-root `appuser` UID `10001`, `FORWARDED_ALLOW_IPS=172.28.0.10`, 2 GiB limit).
- **Celery Worker** (`backend/Dockerfile.prod`, `--concurrency=1 --max-tasks-per-child=50`, queues `default,indexing,chat,evals`, 3 GiB limit).
- **PostgreSQL 16 + pgvector** (`pgvector/pgvector:pg16`, private `internal` network only, 2 GiB limit).
- **Redis 7** (`redis:7-alpine`, private `internal` network only, AOF + `noeviction` + password auth, 384 MiB limit).
- **Shared Persistent Storage:** Identical named volumes mounted into both `backend` and `worker` for `/data/repos`, `/data/bm25`, and `/data/hf-cache`.

---

## 2. Gemini Model Migration & Application-Level Spending Guard

> **Important:** `gemini-2.5-flash` was shut down on **December 1, 2026**. Staging and application defaults have been migrated to **`gemini-3.5-flash-lite`** on the **paid API tier** (required for private/staging repository data privacy and higher rate limits).

### Configured Model & Paid Pricing
- **Provider:** `LLM_PROVIDER=gemini` (`LLM_FALLBACK_PROVIDER=none`)
- **Model:** `GEMINI_MODEL=gemini-3.5-flash-lite` *(kept configurable via environment variable; always verify current model availability with Google AI / Vertex before cutting a release — RepoMind intentionally avoids a hardcoded model shutdown denylist that would go stale)*
- **Verified Paid API Pricing:**
  - **Input:** \$0.30 per 1M tokens
  - **Output:** \$2.50 per 1M tokens
- **Pricing Configuration (`LLM_PRICING_JSON`):**
  ```json
  {"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}
  ```

### Application-Level Monthly Spending Guard (`LLM_MONTHLY_BUDGET_USD=20.0`)
- Google Cloud billing alerts are advisory and delayed — RepoMind does **not** rely solely on them.
- `backend/app/services/llm_budget.py` maintains a **global, cross-workspace UTC monthly ledger** (`llm_monthly_budget_ledgers` + `llm_budget_reservations`, migration `0013_llm_budget_ledger`) using PostgreSQL row-level locking (`SELECT ... FOR UPDATE`).
- **Concurrency-Safe Atomic Reservations:** Before calling Gemini, RepoMind atomically reserves a conservative maximum request cost (`reserved_spend_usd`). Simultaneous requests are serialized on the month's ledger row so concurrent traffic cannot race past the `LLM_MONTHLY_BUDGET_USD` (`$20.00`) limit.
- **Settlement, Release & Crash Recovery:**
  - Completed calls settle with **application-estimated spend** computed from provider-reported billable token counts (`prompt_token_count` + `tool_use_prompt_token_count` for input; `candidates_token_count` + `thoughts_token_count` for output) multiplied by `LLM_PRICING_JSON`, releasing unused reservation headroom.
  - Failed or pre-token cancelled calls release 100% of their reservation; mid-stream cancellations/interruptions settle a conservative partial estimate and release the unused remainder.
  - Idempotent reservation keys (`chat_run:<id>`, `impact_analysis:<id>`) prevent retries from double-charging.
  - Stale in-flight reservations past their 15-minute TTL (e.g., after a worker crash/restart) are automatically expired and reclaimed.
  - Once `settled_spend_usd + reserved_spend_usd + requested_reservation_usd > $20.00`, new hosted chat runs return **HTTP 429 (`LLM_MONTHLY_BUDGET_EXCEEDED`)** and Stage 7 AI impact explanations fall back cleanly to deterministic summaries (`fallback_budget_exceeded`). Local `ollama` requests remain unaffected.
- **Cost Accounting Distinction & Unmeasurable Usage:**
  - **Application-estimated spend (`settled_spend_usd`):** Calculated by RepoMind from API-reported token counts × `LLM_PRICING_JSON` (not a provider invoice).
  - **Reserved spend (`reserved_spend_usd`):** Conservative maximum USD temporarily held for active in-flight calls.
  - **Actual provider billing:** Authoritative Google Cloud invoice. RepoMind **cannot** measure calls made with the same API key outside RepoMind, provider-side internal retries/rounding, or unbilled/aborted partial streams where the provider omits `usage_metadata`.

---

## 3. Cost & Budget Breakdown (Compute vs Total Estimated Costs)

> **Important Disclaimer:** All totals below are **estimates** based on published base rates as of December 2026. Final bills depend on actual measured runtime hours, token usage, exchange rates, bank FX fees, and applicable taxes — no total monthly bill is guaranteed without measured usage.

### A. Five-Day Validation Sprint Estimate (120 Hours — Recommended)

| Cost Category | Calculation / Assumption | Estimated Base (USD) |
| :--- | :--- | ---: |
| **Compute Only (DigitalOcean BLR1 16 GB)** | `120 hrs × $0.14286/hr` (destroy Droplet after Day 5) | **\$17.14** |
| **Off-Machine Backups (Cloudflare R2)** | 10 GB free storage + free Class A/B ops (staging dumps <500 MB) | **\$0.00** |
| **Staging Domain** | Owned domain required (if buying a new `.dev`/`.com`: ~\$10–\$15/yr upfront, ~\$0.20 amortized over 5 days) | **\$0.00** *(if reusing owned domain)* or **~\$12.00 upfront/yr** |
| **Gemini Paid API (`gemini-3.5-flash-lite`)** | ~200–500 test chat turns (~4.5k in / 700 out ≈ \$0.0031/turn); hard app guard at \$20.00 | **\$0.62 – \$1.55** *(capped at \$20.00)* |
| **Subtotal (Before Taxes & Domain Upfront)** | Compute + R2 + expected API usage | **\$17.76 – \$18.69** |
| **Estimated Taxes & Card FX (~18% GST + ~2–3.5% FX)** | Applies if billed to an Indian GST profile / INR card | **+\$3.55 – \$4.00** |
| **Total Estimated 5-Day Sprint Cost** | Excluding annual domain purchase if you already own one | **~\$21 – \$23** *(or ~\$33–\$38 if purchasing a new annual domain)* |

### B. 30-Day Continuous Hosting Estimate (Reference Only)

| Cost Category | Calculation / Assumption | Estimated Base (USD) |
| :--- | :--- | ---: |
| **Compute Only (DigitalOcean BLR1 16 GB)** | Monthly cap (`672 hrs × $0.14286/hr`) | **\$96.00** |
| **Off-Machine Backups (Cloudflare R2)** | <10 GB encrypted `pg_dump` archives (free tier; \$0.015/GB-mo above 10 GB) | **\$0.00** |
| **Domain (Amortized)** | ~\$10–\$15/year | **~\$1.00 – \$1.25** |
| **Gemini Paid API (`gemini-3.5-flash-lite`)** | Moderate staging (~1,000–3,000 turns/mo); hard app cap at \$20.00 | **\$3.10 – \$9.30** *(capped at \$20.00)* |
| **Subtotal (Before Taxes)** | | **\$100.10 – \$106.55** |
| **Estimated Taxes & Card FX (~18% GST + ~2–3.5% FX)** | Indian billing / international USD card | **+\$20.00 – \$23.00** |
| **Total Estimated 30-Day Cost** | Subject to actual measured usage | **~\$120 – \$130 / month** *(up to ~\$145 if full \$20 API cap is spent)* |

### C. Potential Additional Charges to Watch For
- **Forgetting to destroy the Droplet:** Stopping/powering off a Droplet still incurs the full \$0.14286/hr compute charge; you must **Destroy** it when the sprint ends.
- **DigitalOcean Automated Backups / Snapshots:** Optional DO backups add +20% (~\$19.20/mo); snapshots cost \$0.06/GB-month. Leave DO backups off and use encrypted Cloudflare R2 `pg_dump` instead.
- **Outbound Transfer Overages:** Above 6 TB/month costs \$0.01/GB (unlikely in private staging).
- **International Card Markup:** Indian credit/debit cards typically add 2%–3.5% forex markup + GST on the forex fee when charged in USD.

---

## 4. Private Staging Access & Domain Requirements

### Domain Requirement (`staging.<YOUR_DOMAIN>`)
- Automatic HTTPS via Caddy / Let's Encrypt **requires a real domain you own** with DNS control.
- Use a dedicated subdomain such as `staging.<YOUR_DOMAIN>` with a DNS `A` record pointing to the Droplet's public IPv4 (TTL `300s`).
- If using Cloudflare DNS, keep the record **DNS-only (grey cloud)** so Caddy completes Let's Encrypt TLS directly without proxy interference.

### Caddy Basic Authentication + Optional IP Allowlist
- Set `REPOMIND_CADDYFILE=./deploy/Caddyfile.staging.example` in `.env.production` (mounts [deploy/Caddyfile.staging.example](../deploy/Caddyfile.staging.example) read-only into Caddy via `${REPOMIND_CADDYFILE:-./deploy/Caddyfile}` **without** overwriting the tracked production `deploy/Caddyfile`).
- **Consistent Protection:** The `basic_auth` directive sits at the top of the `{$REPOMIND_DOMAIN}` site block so it protects **both** Next.js frontend routes (`/*`) and FastAPI routes (`/api/*`) uniformly.
- **SSE Compatibility:** `flush_interval -1` stays enabled on `/api/*`. Once the browser authenticates via Basic Auth on `https://staging.<YOUR_DOMAIN>`, browser `fetch()` / `EventSource` requests on the same origin automatically attach the `Authorization: Basic ...` header alongside RepoMind's `HttpOnly` cookies and `X-CSRF-Token`, allowing SSE token streaming to work without interruption.
- **Optional IP Allowlist:** If you have a stable client IP, copy `deploy/Caddyfile.staging.example` to an untracked `deploy/Caddyfile.staging.local`, uncomment the `@not_allowed` `remote_ip` block, and point `REPOMIND_CADDYFILE=./deploy/Caddyfile.staging.local`.

---

## 5. Off-Machine Encrypted Backups (Cloudflare R2 + `age`)

> **Note:** Do **not** create an R2 account or bucket until staging is approved.

### 1. Cloudflare R2 Bucket Setup (Manual, Post-Approval)
1. In Cloudflare Dashboard → **R2 Object Storage**, create a private bucket (e.g., `repomind-staging-backups`, Asia-Pacific location hint).
2. Under **R2 → Manage R2 API Tokens**, create a **scoped API token** with **Object Read & Write** permission restricted strictly to `repomind-staging-backups`.
3. Configure a **Bucket Lifecycle Rule** to automatically expire objects older than **30 days** (minimum 14 days).
4. Record your R2 endpoint URL (`https://<ACCOUNT_ID>.r2.cloudflarestorage.com`), Access Key ID, and Secret Access Key (store only on the staging VM in `/root/.r2-backup.env` with `chmod 600`).

### 2. Encryption with `age`
- Generate the `age` keypair **on your local laptop** (never store the private key on the staging VM):
  ```bash
  age-keygen -o repomind-staging-backup.key
  ```
- Copy only the `age1...` **public key** to the VM (`BACKUP_AGE_PUBLIC_KEY`). Keep `repomind-staging-backup.key` safely in your password manager.

### 3. Daily Encrypted Backup & R2 Upload Script

> **Why this script never runs `source /opt/repomind/.env.production`:**
> Reproducing `source` in Bash against a Docker Compose `.env.production` file containing `LLM_PRICING_JSON={"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}` and `STAGING_BASIC_AUTH_HASH=$$2a$$14$$...` exits `0` while **silently corrupting values** (stripping all JSON double-quotes from `LLM_PRICING_JSON` and expanding every `$$` in `STAGING_BASIC_AUTH_HASH` to the Bash shell PID) and risks executing arbitrary shell syntax. Instead, this script reads **only** `POSTGRES_USER` and `POSTGRES_DB` as literal data without `source` or `eval`, rejects missing/empty/duplicate keys, and validates PostgreSQL identifier syntax before invoking `pg_dump`.

```bash
#!/usr/bin/env bash
set -euo pipefail

# 0. Require root execution and restrictive file-creation mask before touching disk
if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "ERROR: This backup script must be run as root (EUID=0)." >&2
  exit 1
fi
umask 077

ENV_FILE="/opt/repomind/.env.production"
R2_ENV_FILE="/root/.r2-backup.env"   # root-only 0600; holds AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, R2_ENDPOINT, R2_BUCKET, BACKUP_AGE_PUBLIC_KEY
OUT_DIR="/var/backups/repomind/postgres"

# Verify /root/.r2-backup.env is a regular file owned by root with mode 0600
if [[ -L "$R2_ENV_FILE" || ! -f "$R2_ENV_FILE" ]]; then
  echo "ERROR: R2 env file missing or not a regular file: ${R2_ENV_FILE}" >&2
  exit 1
fi
r2_meta="$(stat -c '%u:%a' "$R2_ENV_FILE")"
if [[ "$r2_meta" != "0:600" ]]; then
  echo "ERROR: Unsafe ownership/permissions on ${R2_ENV_FILE} (expected 0:600, got ${r2_meta})." >&2
  exit 1
fi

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
  if [[ "$count" -eq 0 ]]; then
    echo "ERROR: Required key '${key}' is missing from ${file}." >&2
    return 1
  fi
  if [[ "$count" -gt 1 ]]; then
    echo "ERROR: Duplicate key '${key}' found in ${file}." >&2
    return 1
  fi
  if [[ -z "$found" ]]; then
    echo "ERROR: Required key '${key}' is empty in ${file}." >&2
    return 1
  fi
  printf '%s' "$found"
}

POSTGRES_USER="$(read_env_key "$ENV_FILE" POSTGRES_USER)"
POSTGRES_DB="$(read_env_key "$ENV_FILE" POSTGRES_DB)"

# Validate PostgreSQL identifiers strictly before passing to pg_dump
if [[ ! "$POSTGRES_USER" =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ ]]; then
  echo "ERROR: Invalid POSTGRES_USER identifier in ${ENV_FILE}." >&2
  exit 1
fi
if [[ ! "$POSTGRES_DB" =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ ]]; then
  echo "ERROR: Invalid POSTGRES_DB identifier in ${ENV_FILE}." >&2
  exit 1
fi

# Read R2 credentials & age public key from root-only 0600 file (no shell eval/source)
AWS_ACCESS_KEY_ID="$(read_env_key "$R2_ENV_FILE" AWS_ACCESS_KEY_ID)"
AWS_SECRET_ACCESS_KEY="$(read_env_key "$R2_ENV_FILE" AWS_SECRET_ACCESS_KEY)"
R2_ENDPOINT="$(read_env_key "$R2_ENV_FILE" R2_ENDPOINT)"
R2_BUCKET="$(read_env_key "$R2_ENV_FILE" R2_BUCKET)"
BACKUP_AGE_PUBLIC_KEY="$(read_env_key "$R2_ENV_FILE" BACKUP_AGE_PUBLIC_KEY)"
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY

# Create backup directory if missing (root:root, 0700) and verify existing ownership/mode
if [[ ! -e "$OUT_DIR" ]]; then
  install -d -m 0700 -o 0 -g 0 "$OUT_DIR"
fi
if [[ -L "$OUT_DIR" || ! -d "$OUT_DIR" ]]; then
  echo "ERROR: Backup directory is a symlink or not a directory: ${OUT_DIR}" >&2
  exit 1
fi
dir_meta="$(stat -c '%u:%g:%a' "$OUT_DIR")"
if [[ "$dir_meta" != "0:0:700" ]]; then
  echo "ERROR: Unsafe ownership/permissions on ${OUT_DIR} (expected 0:0:700, got ${dir_meta})." >&2
  exit 1
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RAW_DUMP="${OUT_DIR}/repomind_${STAMP}.dump"
ENC_DUMP="${OUT_DIR}/repomind_${STAMP}.dump.age"
BACKUP_SUCCEEDED=0

cleanup() {
  local exit_code=$?
  trap - EXIT INT TERM HUP
  rm -f "${RAW_DUMP:-}"
  if [[ "$BACKUP_SUCCEEDED" -ne 1 ]]; then
    rm -f "${ENC_DUMP:-}"
  fi
  exit "$exit_code"
}
trap 'cleanup' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# 1. Dump PostgreSQL in custom compressed format into a 0600 file
install -m 0600 /dev/null "$RAW_DUMP"
docker compose --env-file "$ENV_FILE" -f /opt/repomind/docker-compose.prod.yml \
  exec -T db pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc --no-owner \
  > "$RAW_DUMP"

# 2. Encrypt at rest with age public key (0600) and immediately delete plaintext dump
install -m 0600 /dev/null "$ENC_DUMP"
age -r "${BACKUP_AGE_PUBLIC_KEY}" -o "$ENC_DUMP" "$RAW_DUMP"
chmod 0600 "$ENC_DUMP"
rm -f "$RAW_DUMP"

# 3. Upload ONLY the encrypted .dump.age archive to Cloudflare R2
AWS_DEFAULT_REGION=auto aws s3 cp \
  "$ENC_DUMP" \
  "s3://${R2_BUCKET}/postgres/repomind_${STAMP}.dump.age" \
  --endpoint-url "${R2_ENDPOINT}"

# Mark backup complete so EXIT cleanup preserves the locally retained encrypted archive
BACKUP_SUCCEEDED=1

# 4. Retain local encrypted archives for 14 days (R2 lifecycle retains 30 days)
find "$OUT_DIR" -name "repomind_*.dump.age" -mtime +14 -delete
echo "Backup completed and uploaded: postgres/repomind_${STAMP}.dump.age"
```

### 4. Restore Verification Drill
1. Download the latest `.dump.age` from R2 via `aws s3 cp --endpoint-url "${R2_ENDPOINT}"`.
2. Decrypt using your offline private key (`age -d -i repomind-staging-backup.key -o /tmp/restore.dump repomind_<STAMP>.dump.age`).
3. Restore into a disposable `pgvector/pgvector:pg16` container with `CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pgcrypto;` and `pg_restore --no-owner --single-transaction`.
4. Verify `SELECT extversion FROM pg_extension WHERE extname='vector';` and row counts in `repositories`, `code_chunks`, and `graph_nodes`.
5. Delete `/tmp/restore.dump` immediately.

---

## 6. Secure Ubuntu 24.04 VM Setup & Exact Staging Deploy Commands

### A. Host Hardening (Run as `root` on Fresh Ubuntu 24.04 Droplet)
```bash
apt-get update && apt-get upgrade -y
apt-get install -y ca-certificates curl gnupg ufw fail2ban unattended-upgrades age git awscli

adduser --disabled-password --gecos "" deploy
usermod -aG sudo deploy
mkdir -p /home/deploy/.ssh && chmod 700 /home/deploy/.ssh
cp /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
chown -R deploy:deploy /home/deploy/.ssh && chmod 600 /home/deploy/.ssh/authorized_keys

cat >/etc/ssh/sshd_config.d/99-repomind-hardening.conf <<'EOF'
PermitRootLogin no
PasswordAuthentication no
PubkeyAuthentication yes
X11Forwarding no
MaxAuthTries 3
EOF
sshd -t && systemctl reload ssh

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp     # Prefer restricting to your IP: ufw allow from <YOUR_IP>/32 to any port 22 proto tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable
systemctl enable --now fail2ban

fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
echo 'vm.swappiness=10' > /etc/sysctl.d/99-repomind-swap.conf && sysctl -p /etc/sysctl.d/99-repomind-swap.conf

install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
usermod -aG docker deploy

cat >/etc/docker/daemon.json <<'EOF'
{"log-driver":"json-file","log-opts":{"max-size":"20m","max-file":"5"}}
EOF
systemctl restart docker
```

### B. Application Deployment (Run as `deploy` User)

> **Release Pinning Policy:**
> - Staging **must** check out an exact, full 40-character, CI-verified commit SHA (`APPROVED_RELEASE_SHA`) in **detached HEAD** mode — never silently deploy a moving branch HEAD.
> - Private staging may deploy an approved, CI-verified commit directly from `phase5-staging-prep`. **Merging into `main` is a separate approval** and is not required for this private staging preparation.
> - Set `APPROVED_RELEASE_SHA` only after the final corrective commit on `phase5-staging-prep` passes GitHub Actions CI.

```bash
sudo mkdir -p /opt/repomind && sudo chown deploy:deploy /opt/repomind
cd /opt/repomind

# 1. Clone and fetch the staging branch, then verify and check out the exact approved SHA
export STAGING_BRANCH="phase5-staging-prep"
export APPROVED_RELEASE_SHA="<REPLACE_WITH_FULL_40_CHAR_CI_VERIFIED_COMMIT_SHA>"

git clone --no-checkout https://github.com/umamaheshwaripvbhat/RepoMind.git .
git fetch origin "${STAGING_BRANCH}"
git cat-file -e "${APPROVED_RELEASE_SHA}^{commit}"
git merge-base --is-ancestor "${APPROVED_RELEASE_SHA}" "origin/${STAGING_BRANCH}"
git checkout --detach "${APPROVED_RELEASE_SHA}"

# 2. Create .env.production with strict permissions (never overwrite tracked deploy/Caddyfile)
cp .env.production.example .env.production
chmod 600 .env.production

# 3. Populate .env.production with:
#   REPOMIND_DOMAIN=staging.<YOUR_DOMAIN>
#   CADDY_ACME_EMAIL=<YOUR_EMAIL>
#   REPOMIND_CADDYFILE=./deploy/Caddyfile.staging.example
#   STAGING_BASIC_AUTH_USER=staging
#   STAGING_BASIC_AUTH_HASH=<bcrypt hash with EVERY $ escaped as $$>
#   CORS_ALLOWED_ORIGINS=https://staging.<YOUR_DOMAIN>
#   REPOMIND_BACKEND_IMAGE=repomind-backend:${APPROVED_RELEASE_SHA:0:12}
#   REPOMIND_FRONTEND_IMAGE=repomind-frontend:${APPROVED_RELEASE_SHA:0:12}
#   GEMINI_MODEL=gemini-3.5-flash-lite
#   LLM_PRICING_JSON={"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}
#   LLM_MONTHLY_BUDGET_USD=20.0
#   Fresh POSTGRES_PASSWORD, REDIS_PASSWORD, JWT_SECRET_KEY, ENCRYPTION_KEY, GEMINI_API_KEY
nano .env.production

# 4. Validate, build, migrate, start, and verify
./deploy/compose-prod.sh config
./deploy/compose-prod.sh build
./deploy/compose-prod.sh up db redis
./deploy/compose-prod.sh migrate
./deploy/compose-prod.sh up
./deploy/compose-prod.sh status

# 5. Verify HTTPS + Basic Auth + health/readiness
curl -fsS -u "${STAGING_BASIC_AUTH_USER}:${STAGING_BASIC_AUTH_PLAINTEXT}" "https://staging.<YOUR_DOMAIN>/api/v1/health"
curl -fsS -u "${STAGING_BASIC_AUTH_USER}:${STAGING_BASIC_AUTH_PLAINTEXT}" "https://staging.<YOUR_DOMAIN>/api/v1/ready"
```

*(Note: Self-hosting Google Fonts via `@fontsource` / `next/font/local` remains a documented future production improvement to eliminate build-time font network fetches; it is not a staging blocker.)*

---

## 7. Staging Acceptance Tests (11 Mandatory Checks)

Execute all 11 checks against `https://staging.<YOUR_DOMAIN>`:

1. **HTTPS, Basic Auth & Secure Cookies:** Verify unauthenticated requests return `401` (Basic Auth), authenticated HTTPS loads with valid Let's Encrypt TLS, `Strict-Transport-Security` is set, login issues host-only `HttpOnly; Secure; SameSite=Lax` cookies, zero tokens exist in `localStorage`/`sessionStorage`, and mutating API calls require `X-CSRF-Token`.
2. **Login & Authentication:** Register a test user, confirm automatic personal workspace creation, log out, log back in, verify silent refresh rotation, and test logout-all.
3. **GitHub Repository Ingestion:** Ingest a public repository (e.g., `https://github.com/pallets/itsdangerous`) and confirm live progress through `QUEUED → FETCHING → SCANNING → PARSING → CHUNKING → EMBEDDING → BM25_INDEXING → COMPLETED`.
4. **Tree-sitter Parsing:** Open File Explorer and Symbol Inspector; confirm Python/JS/TS symbols and 1-based inclusive line ranges render accurately.
5. **BM25 & Vector Search:** Query Search Playground across `vector`, `bm25`, `hybrid`, and `hybrid_reranked` modes; confirm 384-dim `BAAI/bge-small-en-v1.5` scores, `bm25s` scores, RRF scores, and rerank scores.
6. **AI Chat, Citations & Spending Guard:** Ask an architecture question using `gemini-3.5-flash-lite`; verify SSE streams smoothly through Caddy Basic Auth (`flush_interval -1`), `[E1]` citations jump to exact source lines, provider-reported token usage and `estimated_cost_usd` are recorded, and verify the `$20.00` spending guard blocks requests when tested with a temporary low budget threshold.
7. **Architecture Graph:** Render React Flow graph, inspect node/edge details (`static_verified` vs `inferred`), expand neighborhood, and run a graph rebuild.
8. **Change-Impact Analysis:** Run manual selection and unified diff analysis; verify impacted symbols, regression test candidates, API endpoints, confidence scores, and static-analysis limitations.
9. **Celery Background Jobs & Memory Ceiling:** Monitor `docker stats` during concurrent ingestion + search + chat; verify `worker < 3g`, `backend < 2g`, zero OOM kills, and `/api/v1/ready` remains `200`.
10. **Persistent Storage:** Run `./deploy/compose-prod.sh down && ./deploy/compose-prod.sh up`; confirm PostgreSQL data, `/data/repos`, `/data/bm25`, and `/data/hf-cache` survive intact without re-downloading models or re-indexing.
11. **Backup & Restore:** Run the `pg_dump` + `age` + Cloudflare R2 upload script, download and decrypt the archive, restore into a disposable `pgvector/pgvector:pg16` container, and verify row counts + `vector` extension.

---

## 8. Beginner-Friendly Final Readiness Checklist

### 1. Accounts You Must Create
- [ ] **DigitalOcean account** (for the Bengaluru `BLR1` 16 GB Basic Droplet).
- [ ] **Domain registrar / DNS account** (e.g., Cloudflare Registrar) — only if you do not already own a domain.
- [ ] **Google AI Studio / Google Cloud paid-tier billing account** (for `gemini-3.5-flash-lite` API key + billing alert).
- [ ] **Cloudflare account** (for free-tier R2 encrypted backups).
- [ ] **UptimeRobot or Better Stack free account** (optional, for `/api/v1/health` & `/api/v1/ready` checks).

### 2. Information You Must Provide
- [ ] Your owned domain name for `staging.<YOUR_DOMAIN>`.
- [ ] Your ops email address for `CADDY_ACME_EMAIL`.
- [ ] Your SSH public key (`~/.ssh/id_ed25519.pub`) to log into the Droplet.
- [ ] *(Optional)* Your static public IP address if you also want IP allowlisting in Caddy.

### 3. Secrets You Must Generate (Only After Provisioning — Never Commit to Git)
- [ ] `POSTGRES_PASSWORD` (`openssl rand -hex 32`)
- [ ] `REDIS_PASSWORD` (`openssl rand -hex 32`)
- [ ] `JWT_SECRET_KEY` (`openssl rand -hex 48`)
- [ ] `ENCRYPTION_KEY` (`python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
- [ ] `GEMINI_API_KEY` (paid-tier server-side key from Google AI Studio / GCP)
- [ ] `STAGING_BASIC_AUTH_USER` & `STAGING_BASIC_AUTH_HASH` (`caddy hash-password`)
- [ ] `age` backup keypair (`age-keygen -o repomind-staging-backup.key` — keep private key off the VM)
- [ ] Scoped Cloudflare R2 API Access Key ID & Secret Access Key

### 4. What Hosting Will Cost (Estimates Only)
- **5-day validation sprint (recommended):** **\$17.14 compute**; **~\$21–\$23 total** including expected Gemini API usage + ~18% GST + card FX (plus ~\$10–\$15/yr upfront if buying a new domain).
- **30-day continuous hosting:** **\$96.00 compute**; **~\$120–\$130/month total** including expected Gemini API usage + taxes/FX (hard app-level LLM cap at **\$20.00/mo**).

### 5. What Remains Unverified Until Staging Runs
- [ ] Actual network latency from Bengaluru to the `BLR1` Droplet.
- [ ] Live `gemini-3.5-flash-lite` response quality, streaming latency, and token usage on real repositories.
- [ ] Actual container RAM (`docker stats`) for `backend` (`--workers 2`, `2g` ceiling) and `worker` (`3g` ceiling) under concurrent ingestion + reranked search.
- [ ] End-to-end Caddy Basic Auth + Let's Encrypt TLS + SSE streaming + `HttpOnly` cookie behavior on a real domain.
- [ ] Live Cloudflare R2 encrypted backup upload and full restore drill.

---

## 9. End-of-Sprint Teardown Checklist (Strict Order)

> **CRITICAL WARNING:** **NEVER destroy the DigitalOcean Droplet before Step 3 and Step 4 confirm that the final encrypted PostgreSQL backup exists in Cloudflare R2 and passes integrity/decryption verification.**

Execute these steps in exact order at the end of the 5-day staging validation sprint:

1. **Stop accepting new application traffic:** Stop Caddy (`docker compose --env-file .env.production -f docker-compose.prod.yml stop caddy backend worker`) so no new writes occur during the final backup.
2. **Create the final encrypted PostgreSQL backup:** Run the daily backup script (Section 5.3) to dump PostgreSQL, encrypt with `age`, remove the plaintext dump, and upload the `.dump.age` archive to Cloudflare R2.
3. **Verify the backup archive and its integrity:** Download the uploaded `.dump.age` locally, decrypt it with your offline `age` private key, and verify `pg_restore --list` succeeds (and optionally test-restore into a disposable `pgvector/pgvector:pg16` container), then delete the local decrypted dump.
4. **Confirm retention in Cloudflare R2:** Verify the final `.dump.age` object is present in the R2 bucket with non-zero size and the expected 14–30 day lifecycle rule.
5. **Stop the Compose application:** Run `./deploy/compose-prod.sh down` on the VM.
6. **Destroy the DigitalOcean Droplet:** In DigitalOcean Control Panel, click **Destroy** on the `BLR1` Droplet *(remember: powering off does NOT stop billing — only Destroy stops compute charges)*.
7. **Remove or disable the staging DNS `A` record:** Delete the `staging.<YOUR_DOMAIN>` `A` record at your DNS provider so it never points to a recycled IP address.
8. **Revoke the staging Gemini API key:** Delete/revoke the staging `GEMINI_API_KEY` in Google AI Studio / Google Cloud.
9. **Revoke or remove staging-only credentials and secrets:** Revoke the staging Cloudflare R2 write token (keep read-only access if retaining backups), delete any temporary staging SSH keys or UptimeRobot monitors, and shred local temporary files.
10. **Review remaining cloud resources and billing:** Inspect DigitalOcean (verify 0 Droplets, 0 Volumes, 0 Snapshots, 0 Floating IPs), Cloudflare R2 usage, and Google Cloud billing to confirm no accidental recurring charges remain.
