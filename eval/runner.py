"""跑一筆案例一次：全新 SQLite + §4.3 種子、固定時間，走真正的 SubmitLeaveRequest。"""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.adapters.fakes.clock import FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.audit import SqliteAuditLog
from app.adapters.sqlite.balances import SqliteBalanceRepo
from app.adapters.sqlite.connection import connect, init_db, seed
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.application.submit import SubmitLeaveRequest
from app.domain.decision import Outcome
from app.domain.models import LeaveType, Minutes, ParsedRequest, Status
from app.domain.reason_codes import ReasonCode
from app.ports.holidays import HolidayCalendar
from app.ports.parser import LeaveParser
from eval import integrity
from eval.dataset import EvalCase

OUTCOME = {
    Status.APPROVED: Outcome.APPROVE,
    Status.REJECTED: Outcome.REJECT,
    Status.PENDING_REVIEW: Outcome.ESCALATE,
}


@dataclass(frozen=True)
class Approval:
    """EVAL-02 (b) 比對的核准內容。"""

    leave_type: LeaveType
    start: datetime
    end: datetime
    minutes: Minutes


@dataclass(frozen=True)
class RunResult:
    case_id: str
    run: int
    decision: Outcome
    reasons: tuple[ReasonCode, ...]
    parsed: ParsedRequest | None
    """LLM 這次的解析結果；逾時或壞輸出時為 None。"""
    approval: Approval | None
    integrity_problems: tuple[str, ...]


class _RecordingParser:
    """包住真正的 parser，記下解析結果：同一次 LLM 呼叫同時給 Parser 層與端到端用。"""

    def __init__(self, inner: LeaveParser) -> None:
        self._inner = inner
        self.parsed: ParsedRequest | None = None

    def parse(self, text: str, submitted_at: datetime) -> ParsedRequest:
        self.parsed = self._inner.parse(text, submitted_at)
        return self.parsed


def run_once(
    case: EvalCase, parser: LeaveParser, calendar: HolidayCalendar, db_path: Path, run: int
) -> RunResult:
    init_db(db_path)
    with closing(connect(db_path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    recorder = _RecordingParser(parser)
    request = SubmitLeaveRequest(
        parser=recorder,
        calendar=calendar,
        directory=FakeDirectory(),
        balances=SqliteBalanceRepo(db_path),
        requests=SqliteRequestRepo(db_path),
        clock=FixedClock(case.submitted_at),
        audit=SqliteAuditLog(db_path),
    ).execute(case.user_id, case.text, idempotency_key=None)

    approval = None
    if request.status is Status.APPROVED:
        leave_type, minutes = request.reservation()
        assert request.parsed is not None  # reservation() 已保證
        approval = Approval(leave_type, request.parsed.start, request.parsed.end, minutes)
    return RunResult(
        case_id=case.id,
        run=run,
        decision=OUTCOME[request.status],
        reasons=request.reasons,
        parsed=recorder.parsed,
        approval=approval,
        # 透過模組呼叫：EVAL-13 的 exit code 測試會替換這個函式
        integrity_problems=integrity.check_integrity(db_path, case, request),
    )
