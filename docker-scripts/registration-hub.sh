#!/bin/sh
set -eu

# Tells the uptime monitor that a job succeeded, so it can alert when these stop.
# The URL is a secret; curl does not print it on failure.
ping_monitor() {
    url="$1"
    shift
    [ -n "${url}" ] || return 0
    curl -fsS --max-time 5 --output /dev/null "$@" "${url}" || echo "Monitor ping failed." >&2
}

# Periodic jobs for the api container. A failed job is logged and retried: expiry at
# its next turn, the daily jobs after an hour. On TERM the running job finishes first,
# then the loop exits.
run_scheduler() {
    trap 'exit 0' TERM
    next_bank_sync=0
    next_purge=0
    while true; do
        if expired=$(/app/server/.venv/bin/python manage.py expire_unpaid_registrations); then
            # Runs every minute, so stay quiet when there was nothing to do.
            [ "${expired}" = "Expired 0 registration(s)." ] || echo "${expired}"
            ping_monitor "${PING_URL_EXPIRE_REGISTRATIONS:-}"
        else
            echo "Scheduler: expire_unpaid_registrations failed." >&2
        fi
        if [ "$(date +%s)" -ge "${next_bank_sync}" ]; then
            if /app/server/.venv/bin/python manage.py sync_banks; then
                next_bank_sync=$(($(date +%s) + 86400))
                # Once a day, so one lost ping would be a false alarm.
                ping_monitor "${PING_URL_SYNC_BANKS:-}" --retry 5 --retry-all-errors
            else
                echo "Scheduler: sync_banks failed; retrying in 1h." >&2
                next_bank_sync=$(($(date +%s) + 3600))
            fi
        fi
        if [ "$(date +%s)" -ge "${next_purge}" ]; then
            if /app/server/.venv/bin/python manage.py purge_activity; then
                next_purge=$(($(date +%s) + 86400))
            else
                echo "Scheduler: purge_activity failed; retrying in 1h." >&2
                next_purge=$(($(date +%s) + 3600))
            fi
        fi
        # Backgrounded because a trap only interrupts `wait`, not a foreground sleep.
        sleep 60 &
        wait "$!" || true
    done
}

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
        : "${ENABLE_SCHEDULER:=true}"

        echo "Running migrations..."
        /app/server/.venv/bin/python manage.py migrate --noinput

        set -- /app/server/.venv/bin/uvicorn \
            config.asgi:application \
            --host "${HOST}" \
            --port "${PORT}" \
            --proxy-headers \
            --forwarded-allow-ips "${FORWARDED_ALLOW_IPS}" \
            --ws-max-size "${UVICORN_WS_MAX_SIZE}" \
            "$@"

        case "${ENABLE_SCHEDULER}" in
            true | True | 1) ;;
            *)
                echo "Starting API server (scheduler disabled)..."
                exec "$@"
                ;;
        esac

        echo "Starting API server and scheduler..."
        "$@" &
        server=$!
        run_scheduler &
        scheduler=$!
        trap 'kill -TERM "${server}" "${scheduler}" 2>/dev/null || true' TERM INT

        # The container lives and dies with Uvicorn. A trapped signal interrupts
        # `wait`, so wait again until Uvicorn has really shut down.
        status=0
        wait "${server}" || status=$?
        while kill -0 "${server}" 2>/dev/null; do
            status=0
            wait "${server}" || status=$?
        done

        kill -TERM "${scheduler}" 2>/dev/null || true
        wait "${scheduler}" || true
        exit "${status}"
        ;;

    manage)
        shift
        cd /app/server
        exec /app/server/.venv/bin/python manage.py "$@"
        ;;

    backup)
        shift
        exec /usr/local/bin/backup "$@"
        ;;

    backup-loop)
        trap 'exit 0' TERM INT
        while true; do
            if /usr/local/bin/backup; then
                ping_monitor "${PING_URL_BACKUP:-}" --retry 5 --retry-all-errors
                sleep 86400 &
            else
                echo "Backup failed; retrying in 1h." >&2
                sleep 3600 &
            fi
            wait "$!" || true
        done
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
