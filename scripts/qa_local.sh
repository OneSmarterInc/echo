#!/bin/sh
# Isolated local QA: no production env, no host ports, no SMTP/IMAP provider.
set -eu
cd "$(dirname "$0")/.."
root="$PWD"
image="${QA_API_IMAGE:-echo-api}"
source="${1:-$root/backend}"
mode="${2:-tests}"
suffix="$(date +%s)-$$"
network="echo-qa-$suffix"
db="echo-qa-db-$suffix"
redis="echo-qa-redis-$suffix"
runner="echo-qa-tests-$suffix"
mkdir -p work/qa-plan work/qa-wheels
cleanup() {
  docker rm -f "$runner" "$db" "$redis" >/dev/null 2>&1 || true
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
docker run --rm --name "$runner" --network "$network" \
  -v "$source:/app:ro" -v "$root/scripts:/qa:ro" -v "$root/work/qa-plan:/evidence" -v "$root/work/qa-wheels:/wheels:ro" -e QA_MODE="$mode" \
  -e ECHO_TESTING=0 -e ECHO_DEBUG=1 -e PUBLIC_URL=https://echo.example.com -e POSTGRES_HOST=qa-db -e POSTGRES_USER=qa -e POSTGRES_DB=qa \
  -e REDIS_URL=redis://qa-redis:6379/0 -e PYTHONDONTWRITEBYTECODE=1 \
  "$image" python -c '
import os, secrets, sys
if os.environ["QA_MODE"] == "coverage":
    import subprocess
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--find-links=/wheels", "--target=/tmp/qa-tools", "coverage==7.18.0"], check=True)
    sys.path.insert(0, "/tmp/qa-tools")
    import coverage
    cov = coverage.Coverage(source=["/app/mailroom"], branch=True,
        omit=["*/migrations/*", "*/test_*.py", "*/tests.py"], data_file="/evidence/.coverage")
    cov.start()
from cryptography.fernet import Fernet
os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(64)
os.environ["ECHO_CREDENTIAL_KEY"] = Fernet.generate_key().decode()
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
import django
django.setup()
from django.core.management import call_command
from django.db import connection
from django.core.cache import cache
with connection.cursor() as cursor:
    cursor.execute("SELECT version()")
    print(cursor.fetchone()[0], flush=True)
cache.set("qa-only-connectivity", "ok", 5)
assert cache.get("qa-only-connectivity") == "ok"
print("Shared Redis connectivity verified", flush=True)
call_command("makemigrations", check=True, dry_run=True)
if os.environ["QA_MODE"] == "history":
    call_command("benchmark_workspace", sizes="1000,10000,50000", samples=3)
elif os.environ["QA_MODE"] == "benchmark":
    call_command("migrate", interactive=False, verbosity=0)
    import runpy
    runpy.run_path("/qa/qa_benchmark.py")
else:
    try:
        call_command("test", "mailroom", verbosity=2, interactive=False)
    finally:
        if os.environ["QA_MODE"] == "coverage":
            cov.stop()
            cov.save()
            cov.report()
            cov.xml_report(outfile="/evidence/coverage.xml")
            cov.html_report(directory="/evidence/coverage-html")
'
