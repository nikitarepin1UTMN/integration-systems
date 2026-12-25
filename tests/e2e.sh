#!/bin/sh
# E2E-проверка workflow на моке стенда: два периода данных, как в задании.
# Поднимает отдельный compose-проект и удаляет его после теста.
set -eu
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=integration-e2e
export API_BASE_URL=http://mock-api:8080
export STUDENT_LOGIN=student36
export STUDENT_PASSWORD=test-password
export N8N_ENCRYPTION_KEY=e2e-test-encryption-key
COMPOSE="docker compose -f docker-compose.yml -f tests/docker-compose.test.yml"

cleanup() { $COMPOSE down -v --remove-orphans > /dev/null 2>&1 || true; }
trap cleanup EXIT

run_sync() {
  $COMPOSE exec -T -e N8N_RUNNERS_BROKER_PORT=5680 n8n n8n execute --id=CmsSyncReport001 > /tmp/e2e-run.log 2>&1 \
    || { cat /tmp/e2e-run.log; exit 1; }
  $COMPOSE exec -T history-db psql -U history -d history -tA -c \
    "SELECT received || ' ' || inserted || ' ' || updated || ' ' || deleted || ' ' || csv_rows
            || ' ' || report_result || ' | ' || report_message
     FROM sync_log ORDER BY id DESC LIMIT 1"
}

check() {
  if [ "$1" = "$2" ]; then echo "  OK   $3: $1"; else echo "  FAIL $3: '$1' != '$2'"; exit 1; fi
}

cleanup
$COMPOSE up -d --wait

echo "Период 1:"
out=$(run_sync)
check "${out%% |*}" "100 100 0 0 100 5" "получено/добавлено/обновлено/удалено/в CSV/оценка"

echo "Период 1, повторный прогон (ничего не меняется):"
out=$(run_sync)
check "${out%% |*}" "100 0 0 0 100 5" "идемпотентность"

curl -s -X POST "http://localhost:18080/mock/period?value=2" > /dev/null

echo "Период 2:"
out=$(run_sync)
check "${out%% |*}" "65 5 10 40 105 5" "новые, изменённые и удалённые детали"
echo "  $(echo "$out" | sed 's/.*| //')"

history=$($COMPOSE exec -T history-db psql -U history -d history -tA -c \
  "SELECT count(*) FROM parts WHERE is_deleted")
check "$history" "40" "удалённые из CMS детали остались в БД"

# Новая фича: лог прогона пишет длительность и счётчики по БД.
stats=$($COMPOSE exec -T history-db psql -U history -d history -tA -c \
  "SELECT (duration_ms > 0) || ' ' || total_in_db || ' ' || deleted_in_db
   FROM sync_log ORDER BY id DESC LIMIT 1")
check "$stats" "true 105 40" "в логе есть длительность и счётчики (всего/удалено)"

echo "Все проверки пройдены."
