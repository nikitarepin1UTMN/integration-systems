"""Мок учебного стенда для локальной проверки workflow без доступа к нему.

Повторяет контракт из OpenAPI стенда:
  GET  /cms/spares?page=&size=   — BasicAuth, пагинация, максимум 10 на странице
  POST /auth/token               — {"username", "password"} -> {"token", "validUntil"}
  POST /report/csv               — Bearer, text/csv; отвечает как ExamResultDto
Только для тестов:
  POST /mock/period?value=N      — переключить период данных CMS (1 или 2)
  GET  /mock/last-report         — последний принятый CSV

Данные: в периоде 1 — детали SP-001..SP-100. В периоде 2 из CMS пропадают
SP-061..SP-100, у SP-001..SP-010 меняются цена/количество/дата и появляются
SP-101..SP-105. Правильный отчёт после двух прогонов — 105 строк.
"""

import base64
import csv
import io
import json
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

LOGIN, PASSWORD = "student36", "test-password"
TOKEN = "mock-token-36"
TYPES = ["ENGINE", "GEARBOX", "BRAKE", "CLUTCH", "BATTERY", "TIRE", "RADIATOR"]
STATUSES = ["AVAILABLE", "RESERVED", "OUT_OF_STOCK", "IN_TRANSIT", "DAMAGED"]
FIELDS = [
    "spareCode", "spareName", "spareDescription", "spareType",
    "spareStatus", "price", "quantity", "updatedAt",
]

state = {"period": 1, "last_report": ""}


def spare(n, version=1):
    return {
        "spareCode": f"SP-{n:03d}",
        "spareName": f"Spare Part {n}",
        # У каждой 7-й детали в описании есть ';' — проверка экранирования в CSV.
        "spareDescription": f"Описание детали {n}" + ("; с точкой с запятой" if n % 7 == 0 else ""),
        "spareType": TYPES[n % len(TYPES)],
        "spareStatus": STATUSES[(n + version) % len(STATUSES)],
        "price": f"{n * 1.5 + version:.2f}",
        "quantity": n * 3 + version,
        "updatedAt": f"2026-{8 + version:02d}-{n % 28 + 1:02d}T10:00:00.{n:06d}",
    }


def cms_data(period):
    if period == 1:
        return [spare(n) for n in range(1, 101)]
    changed = [spare(n, version=2) for n in range(1, 11)]
    same = [spare(n) for n in range(11, 61)]
    new = [spare(n, version=2) for n in range(101, 106)]
    return changed + same + new


def expected_report():
    """Последнее известное состояние каждой детали за оба периода."""
    latest = {s["spareCode"]: s for s in cms_data(1)}
    latest.update({s["spareCode"]: s for s in cms_data(2)})
    return latest


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body=None):
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/cms/spares":
            expected = "Basic " + base64.b64encode(f"{LOGIN}:{PASSWORD}".encode()).decode()
            if self.headers.get("Authorization") != expected:
                return self._send(HTTPStatus.UNAUTHORIZED)
            query = parse_qs(url.query)
            page = int(query.get("page", ["0"])[0])
            size = min(int(query.get("size", ["10"])[0]), 10)
            items = cms_data(state["period"])
            return self._send(HTTPStatus.OK, items[page * size:(page + 1) * size])
        if url.path == "/mock/last-report":
            return self._send(HTTPStatus.OK, {"csv": state["last_report"]})
        return self._send(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/auth/token":
            creds = json.loads(self._body() or b"{}")
            if creds.get("username") != LOGIN or creds.get("password") != PASSWORD:
                return self._send(HTTPStatus.UNAUTHORIZED)
            return self._send(
                HTTPStatus.OK, {"token": TOKEN, "validUntil": int(time.time() * 1000) + 3_600_000}
            )
        if url.path == "/report/csv":
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._send(HTTPStatus.UNAUTHORIZED)
            text = self._body().decode("utf-8")
            state["last_report"] = text
            return self._send(HTTPStatus.OK, self._grade(text))
        if url.path == "/mock/period":
            state["period"] = int(parse_qs(url.query)["value"][0])
            return self._send(HTTPStatus.OK, {"period": state["period"]})
        return self._send(HTTPStatus.NOT_FOUND)

    def _grade(self, text):
        rows = list(csv.reader(io.StringIO(text), delimiter=";"))
        got = {r[0]: dict(zip(FIELDS, r)) for r in rows if len(r) == len(FIELDS)}
        expected = expected_report() if state["period"] == 2 else {
            s["spareCode"]: s for s in cms_data(1)
        }
        missing = [code for code in expected if code not in got]
        inexact = [
            code for code, spare_ in expected.items()
            if code in got and any(str(spare_[f]) != got[code][f] for f in FIELDS)
        ]
        ok = not missing and not inexact and len(rows) == len(expected)
        return {
            "studentId": 36,
            "result": 5 if ok else 3,
            "lastSyncAt": time.strftime("%c"),
            "lastSyncMessage": (
                f"CSV содержит записей - {len(rows)}. Кол-во деталей не найденных в CSV - "
                f"{len(missing)}, Кол-во деталей с неточными данными - {len(inexact)}. "
                f"Кол-во ожидаемых записей - {len(expected)}"
            ),
            "period": state["period"],
        }

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
