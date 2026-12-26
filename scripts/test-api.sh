#!/usr/bin/env bash
# Backend tests with a throwaway Postgres (removed afterwards). Extra arguments go to pytest.
# With TEST_DATABASE_URL set (CI), that database is used instead.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
  image=$(awk '/image:.*postgres/ {print $2}' compose.yaml)
  container=$(podman run -d --rm -e POSTGRES_PASSWORD=test -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data "$image" -c fsync=off)
  trap 'podman stop -t 1 "$container" >/dev/null' EXIT
  port=$(podman port "$container" 5432 | cut -d: -f2)
  # -h: during first start Postgres listens on its socket only, and that one is not the real start.
  for _ in $(seq 60); do
    podman exec "$container" pg_isready -q -h 127.0.0.1 && break
    sleep 0.5
  done
  export TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:$port/postgres"
fi
uv run pytest --cov --cov-fail-under=90 "$@"
