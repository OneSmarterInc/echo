#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
suffix="$(date +%s)-$$"
net="echo-log-check-$suffix"
api="echo-log-api-$suffix"
web="echo-log-web-$suffix"
proxy="echo-log-proxy-$suffix"
docker network create "$net" >/dev/null
cleanup() { docker rm -f "$api" "$web" "$proxy" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; }
trap cleanup EXIT
# No mail worker, no external recipient, no host ports, no data writes.
docker run -d --name "$api" --network "$net" --network-alias api --env-file .env -e ECHO_DEBUG=1 -e ALLOWED_HOSTS=api,web,proxy,localhost echo-api >/dev/null
docker network connect echo_default "$api"
docker run -d --name "$web" --network "$net" --network-alias web echo-web >/dev/null
docker run -d --name "$proxy" --network "$net" --network-alias proxy -e ECHO_DOMAIN=http://proxy -v "$PWD/deploy/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2-alpine >/dev/null
docker exec -i "$api" python - <<'PYTEST'
import time
import urllib.request
import urllib.error
for host in ['api:8000', 'web', 'proxy']:
    for _ in range(30):
        try:
            urllib.request.urlopen(f'http://{host}/api/health/', timeout=2)
            break
        except Exception:
            time.sleep(.2)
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
# Force proxy errors without sending email or changing the database.
docker stop "$api" >/dev/null
docker exec "$web" wget -q -O /dev/null 'http://localhost/api/unsubscribe/12345678-1234-4234-8234-123456789abc/' 2>/dev/null || true
docker exec "$proxy" wget -q -O /dev/null 'http://localhost/api/unsubscribe/12345678-1234-4234-8234-123456789abc/' 2>/dev/null || true
for name in "$api" "$web" "$proxy"; do
    logs="$(docker logs "$name" 2>&1)"
    if printf '%s' "$logs" | grep -qi '123456789abc'; then
        echo "FAIL: token leaked in $name"; exit 1
    fi
    printf '%s' "$logs" | grep -q 'redacted' || { echo "FAIL: missing safe route in $name"; exit 1; }
done
echo 'PASS: no synthetic token in application/proxy logs, including upstream failures.'
