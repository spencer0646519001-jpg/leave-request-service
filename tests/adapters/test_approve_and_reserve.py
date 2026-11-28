"""CONC-04：approve_and_reserve 的預留與寫入申請在同一交易（spec §6.4、§8 M4）。"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.adapters.fakes.clock import SPEC_BASE_NOW
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.connection import connect, init_db, seed
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.domain.models import SYSTEM, LeaveRequest, LeaveType, Minutes, ParsedRequest, Status


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "leave.db"
    init_db(path)
    with closing(connect(path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    return path


def approved_request() -> LeaveRequest:
    return LeaveRequest(
        id="R1",
        employee_id="E003",
        submitted_at=SPEC_BASE_NOW,
        text="下週三特休",
        parsed=ParsedRequest(leave_type=LeaveType.ANNUAL, date_span="下週三"),
        computed_minutes=Minutes(480),
        status=Status.APPROVED,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key="key-1",
        version=0,
    )


# 兩個寫入步驟各注入一次失敗：不管實作先寫哪一張表，只要兩步不在同一交易，
# 其中一種注入就會留下「已預留但沒有申請」或「已核准但沒有預留」。
@pytest.mark.parametrize(
    "trigger",
    [
        "CREATE TRIGGER inject_failure BEFORE INSERT ON leave_requests"
        " BEGIN SELECT RAISE(ABORT, 'injected failure'); END",
        "CREATE TRIGGER inject_failure AFTER UPDATE ON balances"
        " BEGIN SELECT RAISE(ABORT, 'injected failure'); END",
    ],
    ids=["request_write_fails", "balance_write_fails"],
)
def test_conc_04_failure_mid_transaction_rolls_back(db: Path, trigger: str):
    with closing(connect(db)) as conn:
        conn.execute(trigger)
    repo = SqliteRequestRepo(db)
    request = approved_request()

    with pytest.raises(sqlite3.DatabaseError, match="injected failure"):
        repo.approve_and_reserve(request, balance_version=0, expected_request_version=None)

    with closing(connect(db)) as conn:
        row = conn.execute(
            "SELECT reserved_minutes, version FROM balances"
            " WHERE employee_id = 'E003' AND leave_type = 'annual'"
        ).fetchone()
    assert (row["reserved_minutes"], row["version"]) == (0, 0)
    assert repo.get(request.id) is None
