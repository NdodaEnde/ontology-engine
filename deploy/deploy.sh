#!/usr/bin/env bash
# One command, so a fix at 22:00 is boring.
#
# Refuses to run against an incomplete .env rather than starting a half-
# configured stack — the container would refuse anyway under OE_ENV=production,
# but failing here says which variable is missing.
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo "no .env — copy .env.example and fill it in"; exit 1; }
set -a; . ./.env; set +a

for required in OE_DOMAIN POSTGRES_PASSWORD OE_TENANT_DB OE_JWT_SECRET OE_PACKS; do
  [ -n "${!required:-}" ] || { echo "missing in .env: $required"; exit 1; }
done

echo "→ pulling images"
docker compose pull --quiet postgres caddy
[ -n "${OE_IMAGE:-}" ] && docker compose pull --quiet api 2>/dev/null || true

echo "→ starting"
docker compose up -d --remove-orphans

echo "→ waiting for health"
for _ in $(seq 1 60); do
  if docker compose exec -T api python -c \
      "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2)" \
      >/dev/null 2>&1; then
    echo "✅ healthy — https://${OE_DOMAIN}/console"
    docker compose ps
    exit 0
  fi
  sleep 2
done

echo "❌ did not become healthy; last logs:"
docker compose logs --tail=40 api
exit 1
