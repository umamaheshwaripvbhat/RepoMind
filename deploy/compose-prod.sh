#!/usr/bin/env bash
# RepoMind Production Docker Compose Wrapper
# Ensures `--env-file .env.production` is always passed for Compose-file interpolation
# and never prints secret values to stdout/stderr.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.prod.yml"
ENV_FILE="${REPOMIND_PROD_ENV_FILE:-${REPO_ROOT}/.env.production}"

usage() {
  cat <<'EOF'
Usage: ./deploy/compose-prod.sh <command> [args...]

Safe commands:
  config          Validate Compose configuration without printing secret values (--quiet)
  build           Build production backend and frontend images
  status          Show running container status (`docker compose ps`)
  logs [svc...]   Tail service logs (`docker compose logs --tail=100 -f`)
  migrate         Run one-shot Alembic migration container (`alembic upgrade head`)
  up              Start or update production stack in detached mode
  down            Stop production containers (preserves persistent volumes)

Environment:
  REPOMIND_PROD_ENV_FILE   Override path to env file (default: .env.production)
EOF
}

if [[ $# -lt 1 ]]; then
  usage
  exit 1
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: Environment file not found: ${ENV_FILE}" >&2
  echo "Create it from .env.production.example (chmod 600) with real values before running." >&2
  exit 1
fi

CMD="$1"
shift

COMPOSE_ARGS=(--env-file "${ENV_FILE}" -f "${COMPOSE_FILE}")

case "${CMD}" in
  config)
    docker compose "${COMPOSE_ARGS[@]}" config --quiet
    echo "Compose configuration is valid."
    ;;
  build)
    docker compose "${COMPOSE_ARGS[@]}" build "$@"
    ;;
  status|ps)
    docker compose "${COMPOSE_ARGS[@]}" ps "$@"
    ;;
  logs)
    docker compose "${COMPOSE_ARGS[@]}" logs --tail=100 "$@"
    ;;
  migrate)
    docker compose "${COMPOSE_ARGS[@]}" run --rm migrate
    ;;
  up)
    docker compose "${COMPOSE_ARGS[@]}" up -d "$@"
    ;;
  down)
    docker compose "${COMPOSE_ARGS[@]}" down "$@"
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    echo "ERROR: Unsupported command '${CMD}'." >&2
    usage
    exit 1
    ;;
esac
