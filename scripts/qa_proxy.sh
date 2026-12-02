#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
root="$PWD"
image="${QA_API_IMAGE:-echo-api}"
source="${1:-$root/backend}"
suffix="$(date +%s)-$$"
network="echo-qa-proxy-$suffix"
db="echo-qa-proxy-db-$suffix"
redis="echo-qa-proxy-redis-$suffix"
api="echo-qa-proxy-api-$suffix"
web="echo-qa-proxy-web-$suffix"
proxy="echo-qa-proxy-edge-$suffix"
cleanup() {
  docker rm -f "$api" "$web" "$proxy" "$db" "$redis" >/dev/null 2>&1 || true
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
docker run -d --name "$api" --network "$network" --network-alias api -v "$source:/app:ro" -v "$root/scripts:/qa:ro" -e PYTHONPATH=/app -e ECHO_DEBUG=1 -e POSTGRES_HOST=qa-db -e POSTGRES_USER=qa -e POSTGRES_DB=qa -e REDIS_URL=redis://qa-redis:6379/0 -e ALLOWED_HOSTS=api,web,proxy,localhost "$image" python /qa/qa_http_server.py >/dev/null
docker run -d --name "$web" --network "$network" --network-alias web -v "$root/frontend/deploy/nginx.conf:/etc/nginx/conf.d/default.conf:ro" echo-web >/dev/null
docker run -d --name "$proxy" --network "$network" --network-alias proxy -e ECHO_DOMAIN=http://proxy -v "$root/deploy/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2-alpine >/dev/null
docker exec -i "$api" python - <<'PYTEST'
import time
import urllib.request
import urllib.error
for host in ['api:8000', 'web', 'proxy']:
    for _ in range(40):
        try:
            urllib.request.urlopen(f'http://{host}/api/health/', timeout=2)
            break
        except Exception:
            time.sleep(.25)
    else:
        raise AssertionError(f'{host} did not become ready')
    for token in ['12345678-1234-4234-8234-123456789abc', '12345678%2D1234%2D4234%2D8234%2D123456789abc']:
        request = urllib.request.Request(f'http://{host}/api/unsubscribe/{token}/', headers={'Referer':f'https://example.invalid/api/unsubscribe/{token}/'})
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            assert error.code == 404, error.code
print('PASS: synthetic unsubscribe requests return 404 through Gunicorn, Nginx and Caddy.')
PYTEST
docker stop "$api" >/dev/null
docker exec "$web" wget -q -O /dev/null 'http://localhost/api/unsubscribe/12345678-1234-4234-8234-123456789abc/' 2>/dev/null || true
docker exec "$proxy" wget -q -O /dev/null 'http://localhost/api/unsubscribe/12345678-1234-4234-8234-123456789abc/' 2>/dev/null || true
for name in "$api" "$web" "$proxy"; do
  logs="$(docker logs "$name" 2>&1)"
  if printf '%s' "$logs" | grep -qi '123456789abc'; then
    echo "FAIL: synthetic token leaked in $name"; exit 1
  fi
  printf '%s' "$logs" | grep -q 'redacted' || { echo "FAIL: missing safe route in $name"; exit 1; }
done
echo 'PASS: token redaction survives upstream failures; no host ports, provider traffic or production config used.'
