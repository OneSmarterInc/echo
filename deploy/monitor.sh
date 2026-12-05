#!/bin/bash
set -euo pipefail
cd "${ECHO_ROOT:?Set ECHO_ROOT}"
failure="${ECHO_MONITOR_FAILURE:-}"
for service in api worker beat; do
  container=$(docker compose ps -aq "$service")
  if [[ -z "$container" ]] || [[ "$(docker inspect --format '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container")" != running/healthy ]]; then
    failure="${failure} ${service} is not healthy;"
  fi
done
docker compose run --rm --no-deps api python manage.py check_operations --notify --failure "$failure"
