"""Собирает n8n/workflows/cms-sync.json из SQL и JS-фрагментов.

Workflow хранится в репозитории готовым JSON (его импортирует n8n),
а этот скрипт нужен, чтобы удобно править SQL/JS без ручного экранирования.
Запуск: python3 scripts/build_workflow.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "n8n" / "workflows" / "cms-sync.json"

WORKFLOW_ID = "CmsSyncReport001"
PG_CREDENTIAL = {"postgres": {"id": "HistoryDbPg00001", "name": "History DB (Postgres)"}}
CMS_PAGE_SIZE = 10  # максимум, который разрешает CMS

BASIC_AUTH = "=Basic {{ ($env.STUDENT_LOGIN + ':' + $env.STUDENT_PASSWORD).base64Encode() }}"
RETRY = {"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 2000}

PREPARE_JS = r"""
// Собираем все страницы CMS в один пакет и убираем дубли по spareCode.
const spares = new Map();
for (const item of $input.all()) {
  const s = item.json;
  if (!s || !s.spareCode) continue;
  spares.set(String(s.spareCode), s);
}

const text = (v) => (v === undefined || v === null ? null : String(v));
const rows = [...spares.values()].map((s) => ({
  spare_code: String(s.spareCode),
  spare_name: text(s.spareName),
  spare_description: text(s.spareDescription),
  spare_type: text(s.spareType),
  spare_status: text(s.spareStatus),
  price: text(s.price),
  quantity: s.quantity === undefined || s.quantity === null ? null : Number(s.quantity),
  updated_at: text(s.updatedAt),
}));

if (rows.length === 0) {
  throw new Error('CMS вернула 0 деталей: синхронизацию останавливаем, чтобы не пометить всё удалённым');
}

const payload = JSON.stringify(rows);
if (payload.includes('$cms$')) {
  throw new Error('В данных встретился разделитель $cms$, запрос собрать нельзя');
}
// startedAtMs запоминаем здесь, в первом же узле обработки, чтобы в конце
// посчитать, сколько длился весь прогон.
return [{ json: { received: rows.length, payload, startedAtMs: Date.now() } }];
""".strip()

UPSERT_SQL = """
WITH incoming AS (
    SELECT * FROM json_to_recordset($cms${{ $json.payload }}$cms$::json) AS x(
        spare_code TEXT, spare_name TEXT, spare_description TEXT, spare_type TEXT,
        spare_status TEXT, price TEXT, quantity INTEGER, updated_at TEXT
    )
),
changed AS (
    SELECT i.spare_code
    FROM incoming i
    JOIN parts s USING (spare_code)
    WHERE (s.spare_name, s.spare_description, s.spare_type, s.spare_status,
           s.price, s.quantity, s.updated_at, s.is_deleted)
          IS DISTINCT FROM
          (i.spare_name, i.spare_description, i.spare_type, i.spare_status,
           i.price, i.quantity, i.updated_at, FALSE)
),
upserted AS (
    INSERT INTO parts (spare_code, spare_name, spare_description, spare_type,
                        spare_status, price, quantity, updated_at)
    SELECT spare_code, spare_name, spare_description, spare_type,
           spare_status, price, quantity, updated_at
    FROM incoming
    ON CONFLICT (spare_code) DO UPDATE SET
        spare_name        = EXCLUDED.spare_name,
        spare_description = EXCLUDED.spare_description,
        spare_type        = EXCLUDED.spare_type,
        spare_status      = EXCLUDED.spare_status,
        price             = EXCLUDED.price,
        quantity          = EXCLUDED.quantity,
        updated_at        = EXCLUDED.updated_at,
        is_deleted        = FALSE,
        deleted_at        = NULL,
        last_seen_at      = now()
    RETURNING (xmax = 0) AS inserted
),
deleted AS (
    -- Деталей больше нет в CMS: не удаляем, а помечаем, история сохраняется.
    UPDATE parts SET is_deleted = TRUE, deleted_at = now()
    WHERE NOT is_deleted
      AND spare_code NOT IN (SELECT spare_code FROM incoming)
    RETURNING spare_code
)
SELECT
    (SELECT count(*) FROM incoming)::int                        AS received,
    (SELECT count(*) FROM upserted WHERE inserted)::int         AS inserted,
    (SELECT count(*) FROM changed)::int                         AS updated,
    (SELECT count(*) FROM deleted)::int                         AS deleted;
""".strip()

SELECT_SQL = """
SELECT spare_code, spare_name, spare_description, spare_type, spare_status,
       price, quantity, updated_at
FROM parts
ORDER BY spare_code;
""".strip()

CSV_JS = r"""
// CSV для Report API: без заголовка, разделитель ';', перенос строки \n, UTF-8.
const COLUMNS = [
  'spare_code', 'spare_name', 'spare_description', 'spare_type',
  'spare_status', 'price', 'quantity', 'updated_at',
];

const cell = (value) => {
  if (value === undefined || value === null) return '';
  const s = String(value);
  // Экранируем только если без этого строка развалится на лишние колонки/строки.
  return /[;"\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
};

const lines = $input.all()
  .map((item) => item.json)
  .filter((row) => row.spare_code)
  .map((row) => COLUMNS.map((c) => cell(row[c])).join(';'));

return [{ json: { rows: lines.length, csv: lines.join('\n') } }];
""".strip()

LOG_SQL = """
INSERT INTO sync_log (duration_ms, received, inserted, updated, deleted, csv_rows,
                      total_in_db, deleted_in_db,
                      report_result, report_period, report_message)
VALUES (
    {{ Date.now() - $('Шаг 2. Собрать и почистить').first().json.startedAtMs }},
    {{ $('Шаг 3. Записать в историю (БД)').first().json.received }},
    {{ $('Шаг 3. Записать в историю (БД)').first().json.inserted }},
    {{ $('Шаг 3. Записать в историю (БД)').first().json.updated }},
    {{ $('Шаг 3. Записать в историю (БД)').first().json.deleted }},
    {{ $('Шаг 5. Собрать CSV').first().json.rows }},
    (SELECT count(*) FROM parts),
    (SELECT count(*) FROM parts WHERE is_deleted),
    {{ $json.result ?? 'NULL' }},
    {{ $json.period ?? 'NULL' }},
    $msg${{ String($json.lastSyncMessage ?? '').replaceAll('$msg$', '') }}$msg$
)
RETURNING *;
""".strip()


def node(name, node_type, version, position, parameters, **extra):
    data = {
        "parameters": parameters,
        "id": name,
        "name": name,
        "type": node_type,
        "typeVersion": version,
        "position": position,
    }
    data.update(extra)
    return data


nodes = [
    node("Старт вручную", "n8n-nodes-base.manualTrigger", 1, [0, 0], {}),
    node(
        "По расписанию (раз в час)",
        "n8n-nodes-base.scheduleTrigger",
        1.2,
        [0, 200],
        {"rule": {"interval": [{"field": "hours", "hoursInterval": 1}]}},
    ),
    node(
        "Шаг 1. Забрать детали из CMS",
        "n8n-nodes-base.httpRequest",
        4.2,
        [240, 100],
        {
            "url": "={{ $env.API_BASE_URL }}/cms/spares",
            "sendQuery": True,
            "queryParameters": {"parameters": [{"name": "size", "value": str(CMS_PAGE_SIZE)}]},
            "sendHeaders": True,
            "headerParameters": {"parameters": [{"name": "Authorization", "value": BASIC_AUTH}]},
            "options": {
                "pagination": {
                    "pagination": {
                        "parameters": {
                            "parameters": [{"name": "page", "value": "={{ $pageCount }}"}]
                        },
                        "paginationCompleteWhen": "other",
                        "completeExpression": (
                            "={{ !Array.isArray($response.body)"
                            f" || $response.body.length < {CMS_PAGE_SIZE} }}}}"
                        ),
                        "limitPagesFetched": True,
                        "maxRequests": 1000,
                    }
                },
                "timeout": 30000,
            },
        },
        alwaysOutputData=True,
        **RETRY,
    ),
    node(
        "Шаг 2. Собрать и почистить",
        "n8n-nodes-base.code",
        2,
        [480, 100],
        {"jsCode": PREPARE_JS},
    ),
    node(
        "Шаг 3. Записать в историю (БД)",
        "n8n-nodes-base.postgres",
        2.5,
        [720, 100],
        {"operation": "executeQuery", "query": "=" + UPSERT_SQL, "options": {}},
        credentials=PG_CREDENTIAL,
    ),
    node(
        "Шаг 4. Прочитать всю историю",
        "n8n-nodes-base.postgres",
        2.5,
        [960, 100],
        {"operation": "executeQuery", "query": SELECT_SQL, "options": {}},
        credentials=PG_CREDENTIAL,
    ),
    node("Шаг 5. Собрать CSV", "n8n-nodes-base.code", 2, [1200, 100], {"jsCode": CSV_JS}),
    node(
        "Шаг 6. Получить токен",
        "n8n-nodes-base.httpRequest",
        4.2,
        [1440, 100],
        {
            "method": "POST",
            "url": "={{ $env.API_BASE_URL }}/auth/token",
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": (
                "={{ JSON.stringify({ username: $env.STUDENT_LOGIN,"
                " password: $env.STUDENT_PASSWORD }) }}"
            ),
            "options": {"timeout": 30000},
        },
        **RETRY,
    ),
    node(
        "Шаг 7. Отправить отчёт",
        "n8n-nodes-base.httpRequest",
        4.2,
        [1680, 100],
        {
            "method": "POST",
            "url": "={{ $env.API_BASE_URL }}/report/csv",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [{"name": "Authorization", "value": "=Bearer {{ $json.token }}"}]
            },
            "sendBody": True,
            "contentType": "raw",
            "rawContentType": "text/csv; charset=utf-8",
            "body": "={{ $('Шаг 5. Собрать CSV').first().json.csv }}",
            "options": {"timeout": 60000},
        },
        **RETRY,
    ),
    node(
        "Шаг 8. Записать лог прогона",
        "n8n-nodes-base.postgres",
        2.5,
        [1920, 100],
        {"operation": "executeQuery", "query": "=" + LOG_SQL, "options": {}},
        credentials=PG_CREDENTIAL,
    ),
]


def link(target):
    return {"main": [[{"node": target, "type": "main", "index": 0}]]}


order = [n["name"] for n in nodes[2:]]
connections = {
    "Старт вручную": link(order[0]),
    "По расписанию (раз в час)": link(order[0]),
}
for current, nxt in zip(order, order[1:]):
    connections[current] = link(nxt)

workflow = {
    "id": WORKFLOW_ID,
    "name": "CMS → БД исторических данных → Report API",
    "active": False,
    "nodes": nodes,
    "connections": connections,
    "settings": {"executionOrder": "v1", "timezone": "Asia/Yekaterinburg"},
    "pinData": {},
    "tags": [],
}

OUT.write_text(json.dumps([workflow], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"written {OUT.relative_to(ROOT)}")
