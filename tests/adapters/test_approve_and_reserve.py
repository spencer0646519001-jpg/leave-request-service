"""CONC-04、CONC-07、CONC-08：approve_and_reserve 的預留與寫入申請在同一交易（spec §6.4）。"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from app.adapters.fakes.clock import SPEC_BASE_NOW, TAIPEI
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


def e003_full_day_1202(request_id: str, leave_type: LeaveType) -> LeaveRequest:
    return LeaveRequest(
        id=request_id,
        employee_id="E003",
        submitted_at=SPEC_BASE_NOW,
        text="12/2 整天",
        parsed=ParsedRequest(
            leave_type=leave_type,
            start=datetime(2026, 12, 2, 8, 30, tzinfo=TAIPEI),
            end=datetime(2026, 12, 2, 17, 30, tzinfo=TAIPEI),
            date_span="12/2",
        ),
        computed_minutes=Minutes(480),
        status=Status.APPROVED,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key=f"key-{request_id}",
        version=0,
    )


def test_conc_07_overlap_checked_inside_reserve_transaction(db: Path):
    # 規則階段的檢查擋不住並發：病假、特休是不同的餘額列，版本號互不衝突。
    # 這裡模擬「規則階段沒看到對方」：病假已核准後，特休帶著正確的餘額版本直接預留。
    from app.ports.repositories import OverlappingRequestError

    repo = SqliteRequestRepo(db)
    sick = e003_full_day_1202("SICK", LeaveType.SICK)
    assert repo.approve_and_reserve(sick, balance_version=0, expected_request_version=None)
    annual = e003_full_day_1202("ANNUAL", LeaveType.ANNUAL)

    with pytest.raises(OverlappingRequestError):
        repo.approve_and_reserve(annual, balance_version=0, expected_request_version=None)

    with closing(connect(db)) as conn:
        row = conn.execute(
            "SELECT reserved_minutes, version FROM balances"
            " WHERE employee_id = 'E003' AND leave_type = 'annual'"
        ).fetchone()
    assert (row["reserved_minutes"], row["version"]) == (0, 0), "回滾，特休沒有預留"
    assert repo.get(annual.id) is None


def test_conc_08_second_approve_of_same_request_is_version_conflict_not_overlap(db: Path):
    # 兩位審核者同時核准同一筆（CONC-02 的情境）：後到的那位要拿到版本衝突（False），
    # 不能把「已被核准的自己」當成重疊的申請（Codex review eaccff6 P1）
    repo = SqliteRequestRepo(db)
    pending = replace(
        e003_full_day_1202("R1", LeaveType.ANNUAL), status=Status.PENDING_REVIEW, decided_by=SYSTEM
    )
    repo.add(pending)
    approved = replace(pending, status=Status.APPROVED, decided_by="M002")
    assert repo.approve_and_reserve(approved, balance_version=0, expected_request_version=0)

    second = replace(approved, decided_by="H001")
    assert repo.approve_and_reserve(second, balance_version=1, expected_request_version=0) is False

    with closing(connect(db)) as conn:
        reserved = conn.execute(
            "SELECT reserved_minutes FROM balances"
            " WHERE employee_id = 'E003' AND leave_type = 'annual'"
        ).fetchone()[0]
    assert reserved == 480, "只預留一次"
    assert repo.get("R1").decided_by == "M002"
