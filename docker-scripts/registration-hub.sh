#!/bin/sh
set -eu

case "${1:-web}" in
    web)
        shift || true
        cd /app/web

        : "${HOST:=0.0.0.0}"
        : "${PORT:=3000}"
        export HOST PORT

        exec node build/index.js "$@"
        ;;

    api)
        shift || true
        cd /app/server

        : "${HOST:=0.0.0.0}"
        : "${PORT:=8000}"
        : "${FORWARDED_ALLOW_IPS:=127.0.0.1}"
        : "${UVICORN_WS_MAX_SIZE:=4096}"
        : "${UVICORN_LIMIT_CONCURRENCY:=200}"

        echo "Running migrations..."
        /app/server/.venv/bin/python manage.py migrate --noinput

        echo "Starting API server..."
        exec /app/server/.venv/bin/uvicorn \
            config.asgi:application \
            --host "${HOST}" \
            --port "${PORT}" \
            --proxy-headers \
            --forwarded-allow-ips "${FORWARDED_ALLOW_IPS}" \
            --ws-max-size "${UVICORN_WS_MAX_SIZE}" \
            --limit-concurrency "${UVICORN_LIMIT_CONCURRENCY}" \
            "$@"
        ;;

    manage)
        shift
        cd /app/server
        exec /app/server/.venv/bin/python manage.py "$@"
        ;;

    staging-reset)
        # Weekly demo reset: Sunday 04:00 in $TZ. Sleeping to the *next* slot
        # (strictly in the future) means a slot can never fire twice.
        cd /app/server
        while true; do
            now=$(date +%s)
            next=$(date -d "04:00 next sunday" +%s)
            echo "Next staging reset: $(date -d "@${next}")"
            sleep "$((next - now))"
            /app/server/.venv/bin/python manage.py reset_staging || echo "Staging reset failed; retrying next week."
        done
        ;;

    *)
        exec "$@"
        ;;
esac
