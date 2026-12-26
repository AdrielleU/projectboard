#!/usr/bin/env bash
# The same checks CI runs. Independent parts run side by side; every part always runs.
#   scripts/ci.sh           everything
#   scripts/ci.sh api|web   one half
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
names=() pids=()

check() { # name, command...
  local name=$1
  shift
  "$@" >"$out/$name" 2>&1 &
  names+=("$name") pids+=($!)
}

# shellcheck disable=SC2317,SC2329 # called through check()
audit_api() {
  uv export --frozen --all-groups --no-emit-project --quiet -o "$out/requirements.txt" &&
    uvx pip-audit==2.10.1 -r "$out/requirements.txt" --require-hashes --disable-pip --progress-spinner off
}

what=${1:-all}
if [[ $what == all || $what == api ]]; then
  uv sync --locked --all-groups --quiet || exit 1
  check api-format uv run ruff format --check .
  check api-lint uv run ruff check .
  check api-types uv run mypy
  check api-tests scripts/test-api.sh -q
  check api-audit audit_api
  check shell shellcheck scripts/ci.sh scripts/test-api.sh
fi
if [[ $what == all || $what == web ]]; then
  pnpm --dir web install --frozen-lockfile --silent || exit 1
  check web-format pnpm --dir web run format:check
  check web-lint pnpm --dir web run lint
  check web-types pnpm --dir web run types
  check web-tests pnpm --dir web run test
  check web-audit pnpm --dir web audit --audit-level high
  check web-build pnpm --dir web run build
fi

failed=0
for i in "${!pids[@]}"; do
  if wait "${pids[$i]}"; then
    echo "ok      ${names[$i]}"
  else
    echo "FAILED  ${names[$i]}"
    sed 's/^/        /' "$out/${names[$i]}"
    failed=1
  fi
done
exit $failed
