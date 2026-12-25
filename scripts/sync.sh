#!/bin/sh
# Один прогон синхронизации: CMS -> БД исторических данных -> CSV в Report API.
# Использование: ./scripts/sync.sh  (переменные окружения берутся из файла .env)
set -e
cd "$(dirname "$0")/.."

docker compose up -d --wait
docker compose exec -T -e N8N_RUNNERS_BROKER_PORT=5680 n8n n8n execute --id=CmsSyncReport001 > /dev/null

echo "Последний запуск синхронизации:"
docker compose exec -T history-db psql -U history -d history -x -c \
  "SELECT started_at, duration_ms, received, inserted, updated, deleted, csv_rows,
          total_in_db, deleted_in_db, report_result, report_period, report_message
   FROM sync_log ORDER BY id DESC LIMIT 1"
