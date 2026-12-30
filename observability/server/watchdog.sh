#!/bin/sh
# Calls the uptime monitor only while logging works, so silence raises the alarm.
set -u

: "${INTERVAL:=300}"
: "${MAX_DISK_PERCENT:=80}"

problem() {
    # Loki does not free space when the disk fills up. It just stops saving.
    used=$(df -P /loki | awk 'NR == 2 { sub("%", "", $5); print $5 }')
    [ "${used:-100}" -lt "${MAX_DISK_PERCENT}" ] || { echo "disk is ${used:-?}% full"; return; }

    curl -fsS --max-time 10 --output /dev/null http://loki:3100/ready 2>/dev/null ||
        { echo "Loki is not ready"; return; }

    # The uptime monitor's own health checks reach both, so neither is ever quiet.
    for service in api nginx; do
        query="sum(count_over_time({project=\"registration-hub-production\",service=\"${service}\"}[15m]))"
        answer=$(curl -fsSG --max-time 30 --data-urlencode "query=${query}" \
            http://loki:3100/loki/api/v1/query 2>/dev/null)
        case "${answer}" in
            *'"value":['*) ;;
            *) echo "no ${service} logs in the last 15 minutes"; return ;;
        esac
    done
}

while true; do
    found=$(problem)
    if [ -n "${found}" ]; then
        echo "Not healthy: ${found}." >&2
    elif [ -n "${PING_URL_LOGGING:-}" ]; then
        # The URL is a secret, and curl can print it in an error.
        curl -fsS --max-time 10 --output /dev/null "${PING_URL_LOGGING}" 2>/dev/null ||
            echo "Monitor ping failed." >&2
    fi
    sleep "${INTERVAL}" &
    wait "$!"
done
