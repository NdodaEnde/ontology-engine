#!/usr/bin/env bash
# Nightly backup. Put it in cron:
#   0 2 * * * /opt/ontology/deploy/backup.sh >> /var/log/oe-backup.log 2>&1
#
# A backup you have not restored is not a backup. OPERATIONS.md has the restore
# procedure; run it against a scratch database on a schedule, not during an
# incident.
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a

KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
STAMP="$(date +%F-%H%M)"
FILE="/backups/${OE_TENANT_DB}-${STAMP}.dump"

docker compose exec -T postgres pg_dump \
  --format=custom --no-owner \
  -U "${POSTGRES_USER:-postgres}" -d "${OE_TENANT_DB}" -f "${FILE}"

echo "$(date -Iseconds) wrote ${FILE}"

# Prune locally. This is NOT off-machine storage — copy ./backups somewhere
# else, or a lost machine is a lost client.
find ./backups -name "${OE_TENANT_DB}-*.dump" -mtime "+${KEEP_DAYS}" -delete
