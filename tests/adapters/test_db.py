"""DB-01～08、11～15：資料庫本身就擋住壞資料（spec §6.5、§8 M4b）。

這些測試直接對 SQLite 下原始 SQL，繞過應用程式邏輯。
"""

import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.audit import SqliteAuditLog
from app.adapters.sqlite.connection import (
    SCHEMA_VERSION,
    SchemaVersionError,
    connect,
    connect_readonly,
    init_db,
    open_db,
    seed,
)
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.domain.models import (
    SYSTEM,
    AuditEvent,
    LeaveRequest,
    Minutes,
    Status,
    hours_to_minutes,
    minutes_to_hours,
)
from app.domain.reason_codes import ReasonCode

INSERT_REQUEST = (
    "INSERT INTO leave_requests "
    "(id, employee_id, submitted_at, text, status, reasons_json, decided_by, idempotency_key)"
    " VALUES (?, ?, '2026-11-24T09:00:00+08:00', '明天特休', ?, '[]', 'SYSTEM', ?)"
)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "leave.db"
    init_db(path)
    with closing(connect(path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    return path


@pytest.fixture
def conn(db: Path):
    with closing(connect(db)) as c:
        yield c


def make_request(
    request_id: str = "R1", text: str = "明天特休", minutes: Minutes | None = None
) -> LeaveRequest:
    return LeaveRequest(
        id=request_id,
        employee_id="E001",
        submitted_at=datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI),
        text=text,
        parsed=None,
        computed_minutes=minutes,
        status=Status.PENDING_REVIEW,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key=f"key-{request_id}",
        version=0,
    )


@pytest.mark.parametrize("opener", [connect, connect_readonly])
def test_db_01_connection_pragmas(db: Path, opener):
    with closing(opener(db)) as c:
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert c.execute("PRAGMA busy_timeout").fetchone()[0] >= 5000
        assert c.execute("PRAGMA synchronous").fetchone()[0] == 1  # 1 = NORMAL


def test_db_02_reserved_over_balance_rejected(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE balances SET reserved_minutes = balance_minutes + 1 "
            "WHERE employee_id = 'E003' AND leave_type = 'annual'"
        )


def test_db_03_negative_reserved_rejected(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE balances SET reserved_minutes = -1 "
            "WHERE employee_id = 'E001' AND leave_type = 'annual'"
        )


def test_db_04_request_for_unknown_employee_rejected(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT_REQUEST, ("R1", "E999", "PENDING_REVIEW", "k1"))


def test_db_05_duplicate_idempotency_key_rejected(conn: sqlite3.Connection):
    conn.execute(INSERT_REQUEST, ("R1", "E001", "PENDING_REVIEW", "same-key"))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT_REQUEST, ("R2", "E001", "PENDING_REVIEW", "same-key"))


@pytest.mark.parametrize(
    ("old", "new", "allowed"),
    [
        ("APPROVED", "PENDING_REVIEW", False),
        ("REJECTED", "APPROVED", False),
        ("APPROVED", "REJECTED", False),
        ("PENDING_REVIEW", "APPROVED", True),
        ("PENDING_REVIEW", "REJECTED", True),
    ],
)
def test_db_06_status_transition_guard(conn: sqlite3.Connection, old, new, allowed):
    conn.execute(INSERT_REQUEST, ("R1", "E001", old, "k1"))
    update = "UPDATE leave_requests SET status = ? WHERE id = 'R1'"

    if allowed:
        conn.execute(update, (new,))
        assert conn.execute("SELECT status FROM leave_requests").fetchone()[0] == new
    else:
        with pytest.raises(sqlite3.IntegrityError, match="invalid status transition"):
            conn.execute(update, (new,))


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        (INSERT_REQUEST, ("R1", "E001", "DONE", "k1")),
        (
            "INSERT INTO balances (employee_id, leave_type, balance_minutes) VALUES (?, ?, ?)",
            ("E001", "vacation", 480),
        ),
    ],
    ids=["status", "leave_type"],
)
def test_db_07_invalid_status_or_leave_type_rejected(conn: sqlite3.Connection, sql, params):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, params)


def test_db_08_sql_injection_text_stored_verbatim(db: Path, conn: sqlite3.Connection):
    text = "'); DROP TABLE leave_requests;--"
    repo = SqliteRequestRepo(db)

    repo.add(make_request(text=text))

    assert repo.get("R1").text == text
    assert conn.execute("SELECT count(*) FROM leave_requests").fetchone()[0] == 1


def test_db_11_readonly_connection_cannot_write(db: Path):
    with closing(connect_readonly(db)) as ro, pytest.raises(sqlite3.OperationalError):
        ro.execute("UPDATE balances SET reserved_minutes = 0")


def test_db_12_fresh_db_matches_expected_schema_version(db: Path):
    with closing(open_db(db)) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_db_12_schema_version_mismatch_refuses_start(db: Path, conn: sqlite3.Connection):
    conn.execute("PRAGMA user_version = 99")

    with pytest.raises(SchemaVersionError) as excinfo:
        open_db(db)

    assert "99" in str(excinfo.value)
    assert str(SCHEMA_VERSION) in str(excinfo.value)


def test_db_13_hours_stored_as_minutes(db: Path, conn: sqlite3.Connection):
    repo = SqliteRequestRepo(db)

    repo.add(make_request(minutes=hours_to_minutes(1.5)))

    stored = conn.execute(
        "SELECT computed_minutes, typeof(computed_minutes) FROM leave_requests"
    ).fetchone()
    assert tuple(stored) == (90, "integer")
    assert minutes_to_hours(repo.get("R1").computed_minutes) == 1.5


@pytest.mark.skipif(sys.platform == "win32", reason="DB-14：POSIX 才檢查檔案權限（spec 預先定義）")
def test_db_14_db_file_mode_0600(db: Path):
    assert db.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "sql",
    ["UPDATE audit_log SET actor = 'M001'", "DELETE FROM audit_log"],
    ids=["update", "delete"],
)
def test_db_15_audit_log_update_delete_aborted(db: Path, conn: sqlite3.Connection, sql: str):
    SqliteAuditLog(db).record(
        AuditEvent(
            at=datetime(2026, 11, 24, 9, tzinfo=TAIPEI),
            actor=SYSTEM,
            action=Status.APPROVED,
            request_id="R1",
        )
    )

    with pytest.raises(sqlite3.IntegrityError, match="audit_log is append-only"):
        conn.execute(sql)

    assert [tuple(r) for r in conn.execute("SELECT actor FROM audit_log")] == [(SYSTEM,)]


def test_db_17_reason_messages_must_be_json(conn: sqlite3.Connection):
    # 沒有 json_valid 約束 → 壞資料寫得進去，讀取時才炸
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO leave_requests"
            " (id, employee_id, submitted_at, text, status, reasons_json, reason_messages_json,"
            " decided_by)"
            " VALUES ('R1', 'E001', '2026-11-24T09:00:00+08:00', '明天特休', 'PENDING_REVIEW',"
            " '[]', 'not json', 'SYSTEM')"
        )


def test_db_17_reason_messages_round_trip(db: Path):
    # 存取漏掉這個欄位 → 事後查看只剩預設說明，決策當下的差額不見
    repo = SqliteRequestRepo(db)
    messages = {ReasonCode.INSUFFICIENT_BALANCE: "可用餘額不足，差 4 小時"}
    request = replace(
        make_request(), reasons=(ReasonCode.INSUFFICIENT_BALANCE,), reason_messages=messages
    )

    repo.add(request)

    assert repo.get("R1").reason_messages == messages
    assert SCHEMA_VERSION == 3
