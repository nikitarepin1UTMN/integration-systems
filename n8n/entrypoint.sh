#!/bin/sh
# Запуск n8n с автоматическим импортом workflow и подключения к БД из репозитория.
# n8n 3.x создаёт ключи шифрования только при `n8n start`, поэтому сначала
# поднимаем сервер, а импорт делаем, когда он ответил на /healthz.
set -e

READY_FLAG=/home/node/.n8n/.imported
rm -f "$READY_FLAG"

n8n start &
N8N_PID=$!

until wget -qO- http://localhost:5678/healthz > /dev/null 2>&1; do
  kill -0 "$N8N_PID" 2> /dev/null || exit 1
  sleep 1
done

n8n import:credentials --input=/import/credentials/history-db.json
n8n import:workflow --input=/import/workflows/cms-sync.json
touch "$READY_FLAG"
echo "Workflow и подключение к БД импортированы."

wait "$N8N_PID"
