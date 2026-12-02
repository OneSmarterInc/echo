#!/bin/sh
# Disposable synthetic database restore and real Redis outage drill.
set -eu
cd "$(dirname "$0")/.."
root="$PWD"
suffix="$(date +%s)-$$"
network="echo-recovery-$suffix"
db="echo-recovery-db-$suffix"
redis="echo-recovery-redis-$suffix"
runner="echo-recovery-runner-$suffix"
cleanup() {
  docker rm -f "$runner" "$redis" "$db" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM
docker network create --internal "$network" >/dev/null
docker run -d --name "$db" --network "$network" --network-alias qa-db -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=qa -e POSTGRES_DB=qa postgres:17-alpine >/dev/null
docker run -d --name "$redis" --network "$network" --network-alias qa-redis redis:7-alpine >/dev/null
for attempt in $(seq 1 30); do
  if docker exec "$db" pg_isready -U qa >/dev/null && docker exec "$redis" redis-cli ping >/dev/null; then break; fi
  sleep 1
done
docker run -d --name "$runner" --network "$network" -v "$root/backend:/app:ro" -v "$root/scripts:/qa:ro" -e PYTHONPATH=/app -e ECHO_DEBUG=1 -e ALLOWED_HOSTS=testserver -e POSTGRES_HOST=qa-db -e POSTGRES_USER=qa -e POSTGRES_DB=qa -e REDIS_URL=redis://qa-redis:6379/0 "${QA_API_IMAGE:-echo-api}" sleep 600 >/dev/null
docker exec "$runner" python /qa/qa_recovery.py seed
# Dump stays inside the disposable database container, not in the repository.
docker exec "$db" sh -c 'pg_dump -U qa -Fc qa > /tmp/qa.dump'
docker exec "$db" createdb -U qa qa_restored
docker exec "$db" pg_restore -U qa -d qa_restored --exit-on-error /tmp/qa.dump
docker exec -e POSTGRES_DB=qa_restored "$runner" python /qa/qa_recovery.py verify
docker stop "$redis" >/dev/null
docker exec "$runner" python /qa/qa_recovery.py outage
docker start "$redis" >/dev/null
for attempt in $(seq 1 30); do
  if docker exec "$redis" redis-cli ping >/dev/null; then break; fi
  sleep 1
done
docker exec "$runner" python /qa/qa_recovery.py recovered
echo 'PASS: isolated restore/key recovery and actual Redis stop/restart drill complete.'
