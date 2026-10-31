#!/usr/bin/env bash
# One command, so a fix at 22:00 is boring.
#
# Order matters and is the fix for a real first-boot deadlock: the api container
# points at the tenant database, which does not exist until provisioning creates
# it — but provisioning must run INSIDE the compose network, because the stack
# deliberately publishes no Postgres port. So: postgres first, provision through
# a one-off api container, then the rest of the stack.
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo "no .env — copy .env.example and fill it in"; exit 1; }
set -a; . ./.env; set +a

for required in OE_DOMAIN POSTGRES_PASSWORD OE_RUNTIME_PASSWORD OE_TENANT_DB OE_JWT_SECRET OE_PACKS; do
  [ -n "${!required:-}" ] || { echo "missing in .env: $required"; exit 1; }
done

echo "→ pulling images"
docker compose pull --quiet postgres
echo "→ building caddy (with the rate-limit module)"
docker compose build --quiet caddy
[ -n "${OE_IMAGE:-}" ] && docker compose pull --quiet api 2>/dev/null || true

echo "→ starting postgres"
docker compose up -d --wait postgres

# Idempotent: re-running against an existing tenant re-applies fixtures, pack
# and generator, all of which no-op when nothing changed — so this doubles as
# the per-tenant upgrade step on every deploy.
# OE_PACKS lists runtime function modules (packs.healthcare.functions); the
# provisioner wants the pack packages (packs.healthcare).
PACK_ARGS=""
for m in ${OE_PACKS//,/ }; do PACK_ARGS="$PACK_ARGS --pack ${m%.functions}"; done
echo "→ provisioning tenant '${OE_TENANT_DB}'"
docker compose run --rm --no-deps --quiet-pull \
  -e OE_ENV=development \
  -e OE_RUNTIME_PASSWORD \
  api python scripts/provision_tenant.py \
    --admin-url "postgresql://${POSTGRES_USER:-postgres}:${POSTGRES_PASSWORD}@postgres:5432/postgres" \
    --database "${OE_TENANT_DB}" ${PACK_ARGS}

echo "→ starting the stack"
# --wait uses the image's own HEALTHCHECK — the same probe, one definition of
# healthy, and compose keeps watching it after we exit (restart on unhealthy).
docker compose up -d --wait --remove-orphans

echo "✅ healthy — https://${OE_DOMAIN}/console"
docker compose ps
