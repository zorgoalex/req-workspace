#!/bin/sh
set -eu

if [ "${1:-}" = "pytest" ] && [ -n "${TEST_DATABASE_URL:-}" ]; then
    export DATABASE_URL="$TEST_DATABASE_URL"
fi

alembic upgrade head
exec "$@"
