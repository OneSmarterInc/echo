#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
root="$PWD"
image="${QA_API_IMAGE:-echo-api}"
source="${1:-$root/backend}"
suffix="$(date +%s)-$$"
network="echo-qa-browser-$suffix"
db="echo-qa-browser-db-$suffix"
redis="echo-qa-browser-redis-$suffix"
api="echo-qa-browser-api-$suffix"
cleanup() {
  docker rm -f "$api" "$db" "$redis" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM
docker network create --internal "$network" >/dev/null
docker run -d --name "$db" --network "$network" --network-alias qa-db -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=qa -e POSTGRES_DB=qa postgres:17-alpine >/dev/null
docker run -d --name "$redis" --network "$network" --network-alias qa-redis redis:7-alpine >/dev/null
for attempt in $(seq 1 30); do
  if docker exec "$db" pg_isready -U qa >/dev/null; then break; fi
  sleep 1
done
docker run -d --name "$api" --network "$network" -p 127.0.0.1:8199:8000 -v "$source:/app:ro" -v "$root/scripts:/qa:ro" -e PYTHONPATH=/app -e QA_BROWSER_FIXTURE=1 -e CSRF_TRUSTED_ORIGINS=http://127.0.0.1:5190 -e ECHO_DEBUG=1 -e POSTGRES_HOST=qa-db -e POSTGRES_USER=qa -e POSTGRES_DB=qa -e REDIS_URL=redis://qa-redis:6379/0 -e ALLOWED_HOSTS=127.0.0.1,localhost "$image" python /qa/qa_http_server.py >/dev/null
docker network connect bridge "$api"
printf 'Synthetic browser API listening on loopback 8199; stops after 300 seconds or interruption.\n'
sleep 300
