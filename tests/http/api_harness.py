"""M6 API 測試共用的 harness：真的 SQLite 檔 + FakeParser + FixedClock（11/24 二 09:00）。

repositories 由 bootstrap.build_sqlite_repos 建立，GET 端點拿到的是唯讀 repo（DB-16）。
"""

import uuid
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.adapters.fakes.clock import TAIPEI, FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.holidays import FakeHolidayCalendar
from app.adapters.fakes.parser import FakeParser
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.http.app import create_app
from app.adapters.identity.header import HeaderIdentity
from app.adapters.sqlite.audit import SqliteAuditLog
from app.adapters.sqlite.connection import connect, init_db, seed
from app.bootstrap import build_sqlite_repos
from app.domain.models import LeaveType, ParsedRequest


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


# 「下週三」= 12/2（三）
NEXT_WED_FULL_DAY = ParsedRequest(
    leave_type=LeaveType.ANNUAL,
    start=at(12, 2, 8, 30),
    end=at(12, 2, 17, 30),
    date_span="下週三",
    reason="家庭旅遊",
)
"""8h 特休，規則全過 → 自動核准。"""

NEXT_WED_AMBIGUOUS = replace(NEXT_WED_FULL_DAY, ambiguities=("不確定是不是整天",))
"""同上但 LLM 標了不確定點 → PARSE_AMBIGUOUS 轉人工；時數照算（480 分鐘），人工核准時可預留。"""


class ApiWorld:
    def __init__(self, db: Path, parsed: ParsedRequest, parser: FakeParser | None = None):
        self.db = db
        self.parser = parser if parser is not None else FakeParser(parsed)
        directory = FakeDirectory()
        app = create_app(
            identity=HeaderIdentity(directory),
            directory=directory,
            parser=self.parser,
            calendar=FakeHolidayCalendar(),
            clock=FixedClock(),
            repos=build_sqlite_repos(db),
            audit=SqliteAuditLog(db),
        )
        # 500 要以回應的形式拿到，SCALE-03 才能斷言「沒有 500」
        self.client = TestClient(app, raise_server_exceptions=False)

    def submit(
        self, user: str | None, text: str = "下週三請特休", key: str | None = "auto"
    ) -> httpx.Response:
        headers = {}
        if user is not None:
            headers["X-User-Id"] = user
        if key == "auto":
            key = str(uuid.uuid4())
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.post("/leave-requests", json={"text": text}, headers=headers)

    def review(self, user: str, request_id: str, action: str, version: int) -> httpx.Response:
        return self.client.post(
            f"/leave-requests/{request_id}/review",
            json={"action": action, "version": version},
            headers={"X-User-Id": user},
        )

    def get(self, user: str, path: str) -> httpx.Response:
        return self.client.get(path, headers={"X-User-Id": user})

    def submit_pending(self, user: str, parsed: ParsedRequest = NEXT_WED_AMBIGUOUS) -> dict:
        """送出一筆會轉人工的申請，回傳 response body。"""
        self.parser.result = parsed
        response = self.submit(user)
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "PENDING_REVIEW", body
        return body

    # 以下直接查資料庫，不經過被測的程式碼

    def reserved_minutes(self, employee_id: str, leave_type: str = "annual") -> int:
        with closing(connect(self.db)) as conn:
            return conn.execute(
                "SELECT reserved_minutes FROM balances WHERE employee_id = ? AND leave_type = ?",
                (employee_id, leave_type),
            ).fetchone()[0]

    def count_requests(self) -> int:
        with closing(connect(self.db)) as conn:
            return conn.execute("SELECT count(*) FROM leave_requests").fetchone()[0]

    def audit_rows(self) -> list[tuple[str, str, str, str]]:
        """audit_log 依寫入順序的 (at, actor, action, request_id)。"""
        with closing(connect(self.db)) as conn:
            return [
                tuple(row)
                for row in conn.execute(
                    "SELECT at, actor, action, request_id FROM audit_log ORDER BY id"
                )
            ]

    def stored_status(self, request_id: str) -> str:
        with closing(connect(self.db)) as conn:
            return conn.execute(
                "SELECT status FROM leave_requests WHERE id = ?", (request_id,)
            ).fetchone()[0]


def seeded_db(path: Path) -> Path:
    init_db(path)
    with closing(connect(path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    return path
