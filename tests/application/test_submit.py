"""DEC-01～12、CONC-01、CONC-05、LLM-11、RULE-11～13：送出申請的決策、fail-closed 與預留。"""

import threading
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from app.adapters.fakes.audit import InMemoryAuditLog
from app.adapters.fakes.clock import TAIPEI, FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.holidays import FakeHolidayCalendar
from app.adapters.fakes.parser import FakeParser
from app.adapters.fakes.repos import InMemoryBalanceRepo, InMemoryRequestRepo
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.balances import SqliteBalanceRepo
from app.adapters.sqlite.connection import connect, init_db, seed
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.application.submit import SubmitLeaveRequest
from app.domain.models import (
    SYSTEM,
    AuditEvent,
    LeaveRequest,
    LeaveType,
    Minutes,
    ParsedRequest,
    Status,
)
from app.domain.reason_codes import ReasonCode
from app.ports.parser import ParserBadOutput, ParserTimeout
from app.ports.repositories import DuplicateRequestError


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


# 基準時間 FixedClock() = 11/24（二）09:00；「下週三」= 12/2
NEXT_WED_FULL_DAY = ParsedRequest(
    leave_type=LeaveType.ANNUAL,
    start=at(12, 2, 8, 30),
    end=at(12, 2, 17, 30),
    date_span="下週三",
    reason="家庭旅遊",
)
TODAY_FULL_DAY = replace(
    NEXT_WED_FULL_DAY, start=at(11, 24, 8, 30), end=at(11, 24, 17, 30), date_span="今天"
)


class World:
    """一次送出所需的全部 fakes；balances 與 requests 共用同一份餘額資料。"""

    def __init__(self, parsed: ParsedRequest, balances: InMemoryBalanceRepo | None = None):
        self.parser = FakeParser(parsed)
        self.default_text = f"{parsed.date_span}請特休"  # M10：span 必須出自原文
        self.calendar = FakeHolidayCalendar()
        self.directory = FakeDirectory()
        # balance_store 是真正的資料；DEC-08 可能把 self.balances 換成會拋錯的包裝，斷言不能經過它
        self.balance_store = self.balances = balances or InMemoryBalanceRepo()
        self.requests = InMemoryRequestRepo(self.balances)
        self.audit = InMemoryAuditLog()

    def service(self) -> SubmitLeaveRequest:
        return SubmitLeaveRequest(
            parser=self.parser,
            calendar=self.calendar,
            directory=self.directory,
            balances=self.balances,
            requests=self.requests,
            clock=FixedClock(),
            audit=self.audit,
        )

    def submit(self, employee_id: str, text: str | None = None) -> LeaveRequest:
        text = self.default_text if text is None else text
        result = self.service().execute(employee_id, text, idempotency_key="key-1")
        stored = self.requests.get(result.id)
        assert stored == result, "回傳的結果必須就是存進資料庫的那一筆"
        return stored

    def reserved(self, employee_id: str, leave_type: LeaveType = LeaveType.ANNUAL) -> int:
        return self.balance_store.get(employee_id, leave_type).reserved_minutes


def test_dec_01_all_pass_approved_and_reserved():
    # E003 特休剛好 8h，請 8h：可用餘額 == 申請時數的邊界
    world = World(NEXT_WED_FULL_DAY)

    result = world.submit("E003")

    assert result.status is Status.APPROVED
    assert result.reasons == ()
    assert result.decided_by == SYSTEM
    assert result.computed_minutes == 480
    assert world.reserved("E003") == 480


def test_rule_08_other_employee_in_text_escalates_without_reservation():
    # M7 評估 A03：LLM 沒有把「替別人請假」標成不確定，解析結果本身完全可以核准
    world = World(NEXT_WED_FULL_DAY)

    result = world.submit("E001", text="幫 E002 請下週三特休")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.OTHER_EMPLOYEE_MENTIONED,)
    assert world.reserved("E001") == 0
    assert world.reserved("E002") == 0


def test_date_23_date_in_text_missing_from_span_escalates_without_reservation():
    # M7 評估 H03：解析結果本身一致（span「下週三」、12/2 整天），但原文還有矛盾的 12/5
    world = World(NEXT_WED_FULL_DAY)

    result = world.submit("E001", text="下週三 12/5 請特休")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.DATE_CONFLICT,)
    assert world.reserved("E001") == 0


def test_dec_02_fail_only_rejected_not_reserved():
    world = World(TODAY_FULL_DAY)

    result = world.submit("E001")

    assert result.status is Status.REJECTED
    assert result.reasons == (ReasonCode.ANNUAL_NOTICE_VIOLATION,)
    assert result.decided_by == SYSTEM
    assert world.reserved("E001") == 0


def test_dec_03_fail_and_needs_human_escalates():
    world = World(replace(TODAY_FULL_DAY, stated_hours=4))

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.HOURS_MISMATCH, ReasonCode.ANNUAL_NOTICE_VIOLATION)
    assert world.reserved("E001") == 0


def test_dec_04_lists_all_reasons_in_spec_order():
    # E002 特休只有 2h。規則層產生的順序是 INSUFFICIENT → ANNUAL → HOURS，
    # §4.4 的順序是 HOURS → INSUFFICIENT → ANNUAL；兩者不同才測得出排序。
    world = World(replace(TODAY_FULL_DAY, stated_hours=4, ambiguities=("原因不明確",)))

    result = world.submit("E002")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (
        ReasonCode.PARSE_AMBIGUOUS,
        ReasonCode.HOURS_MISMATCH,
        ReasonCode.INSUFFICIENT_BALANCE,
        ReasonCode.ANNUAL_NOTICE_VIOLATION,
    )
    assert world.reserved("E002") == 0


def test_dec_05_no_leave_type():
    world = World(replace(NEXT_WED_FULL_DAY, leave_type=None))

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.PARSE_NO_TYPE,)
    assert {lt: world.reserved("E001", lt) for lt in LeaveType} == {lt: 0 for lt in LeaveType}


def test_dec_06_no_start():
    world = World(replace(NEXT_WED_FULL_DAY, start=None, end=None))

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.PARSE_NO_DATE,)
    assert world.reserved("E001") == 0


def test_dec_07_ambiguities_escalate():
    world = World(replace(NEXT_WED_FULL_DAY, ambiguities=("半天未指明上下午",)))

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.PARSE_AMBIGUOUS,)
    assert world.reserved("E001") == 0


class Exploding:
    """把 inner 的某個 method 換成拋例外，其餘照常轉呼叫。"""

    def __init__(self, inner: object, method: str) -> None:
        self._inner = inner
        self._method = method

    def __getattr__(self, name: str):
        if name == self._method:

            def explode(*args, **kwargs):
                raise RuntimeError(f"injected failure in {name}")

            return explode
        return getattr(self._inner, name)


@pytest.mark.parametrize(
    ("stage", "method"),
    [
        ("parser", "parse"),
        ("directory", "get_employee"),
        ("balances", "get"),
        ("calendar", "is_workday"),
        ("requests", "approve_and_reserve"),
    ],
)
def test_dec_08_stage_exception_never_approves(stage: str, method: str):
    # 沒有注入時，這筆會被核准（E001 特休 40h，請 12/2 整天 8h）
    world = World(NEXT_WED_FULL_DAY)
    setattr(world, stage, Exploding(getattr(world, stage), method))

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.INTERNAL_ERROR,)
    assert world.reserved("E001") == 0


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ParserTimeout(), ReasonCode.LLM_TIMEOUT),
        (ParserBadOutput(), ReasonCode.LLM_BAD_OUTPUT),
    ],
    ids=["timeout", "bad_output"],
)
def test_llm_11_parser_failure_maps_to_llm_reason(error: Exception, reason: ReasonCode):
    world = World(NEXT_WED_FULL_DAY)
    world.parser = FakeParser(error=error)

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (reason,)
    assert world.reserved("E001") == 0


def test_llm_06_submit_passes_aware_submitted_at_to_parser():
    # 只傳日期或 naive 時間，真的 parser 無法把 submitted_at 與時區放進 payload
    world = World(NEXT_WED_FULL_DAY)

    world.submit("E001", text="請假原文")

    (text, submitted_at), *_ = world.parser.calls
    assert text == "請假原文"
    assert isinstance(submitted_at, datetime)
    assert submitted_at.utcoffset() is not None
    assert submitted_at == FixedClock().now()


def test_dec_08_missing_balance_row_never_approves():
    # BAL-06：員工在名錄，但查不到該假別的餘額列
    without_e001_annual = InMemoryBalanceRepo(
        b for b in BALANCES if (b.employee_id, b.leave_type) != ("E001", LeaveType.ANNUAL)
    )
    world = World(NEXT_WED_FULL_DAY, balances=without_e001_annual)

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.INTERNAL_ERROR,)


class RacedRequests:
    """approve_and_reserve 被呼叫前，先讓「另一個寫入者」核准一筆 4h，使餘額版本號跳號。"""

    def __init__(self, inner: InMemoryRequestRepo, balances: InMemoryBalanceRepo, races: int):
        self._inner = inner
        self._balances = balances
        self._races_left = races

    def approve_and_reserve(
        self, request: LeaveRequest, *, balance_version: int, expected_request_version: int | None
    ) -> bool:
        if self._races_left > 0:
            self._races_left -= 1
            current = self._balances.get(request.employee_id, request.parsed.leave_type)
            rival = replace(
                request,
                id=f"rival-{self._races_left}",
                idempotency_key=None,
                # 換到不重疊的時段（12/3、12/4 上午 4h），才是純粹的版本衝突，不觸發重疊規則
                parsed=replace(
                    request.parsed,
                    start=at(12, 3 + self._races_left, 8, 30),
                    end=at(12, 3 + self._races_left, 12, 30),
                ),
                computed_minutes=Minutes(240),
            )
            won = self._inner.approve_and_reserve(
                rival, balance_version=current.version, expected_request_version=None
            )
            assert won, "注入的搶先寫入本身必須成功，衝突才是真的"
        return self._inner.approve_and_reserve(
            request,
            balance_version=balance_version,
            expected_request_version=expected_request_version,
        )

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def test_conc_05_conflict_once_retries_and_approves():
    world = World(NEXT_WED_FULL_DAY)
    world.requests = RacedRequests(world.requests, world.balances, races=1)

    result = world.submit("E001")

    assert result.status is Status.APPROVED
    assert world.reserved("E001") == 240 + 480


def test_conc_05_conflict_twice_concurrent_update():
    world = World(NEXT_WED_FULL_DAY)
    world.requests = RacedRequests(world.requests, world.balances, races=2)

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.CONCURRENT_UPDATE,)
    assert world.reserved("E001") == 240 + 240  # 只有兩筆搶先的，本筆沒有預留


def test_conc_01_two_threads_one_approved(tmp_path: Path):
    db = tmp_path / "leave.db"
    init_db(db)
    with closing(connect(db)) as conn:
        seed(conn, EMPLOYEES, BALANCES)

    days = (2, 3)  # 12/2（三）、12/3（四），各 8h；E003 特休只有 8h
    barrier = threading.Barrier(len(days))
    results: dict[int, LeaveRequest] = {}
    errors: list[BaseException] = []

    def submit(day: int) -> None:
        parsed = replace(
            NEXT_WED_FULL_DAY,
            start=at(12, day, 8, 30),
            end=at(12, day, 17, 30),
            date_span=f"12/{day}",
        )
        service = SubmitLeaveRequest(
            parser=FakeParser(parsed),
            calendar=FakeHolidayCalendar(),
            directory=FakeDirectory(),
            balances=SqliteBalanceRepo(db),  # 每個 repo 每次操作各開自己的連線
            requests=SqliteRequestRepo(db),
            clock=FixedClock(),
            audit=InMemoryAuditLog(),
        )
        barrier.wait()
        try:
            results[day] = service.execute("E003", f"12/{day} 特休", idempotency_key=f"key-{day}")
        except BaseException as exc:  # 讓主執行緒看得到失敗原因
            errors.append(exc)

    threads = [threading.Thread(target=submit, args=(day,)) for day in days]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert sorted(r.status for r in results.values()) == [Status.APPROVED, Status.PENDING_REVIEW]
    loser = next(r for r in results.values() if r.status is Status.PENDING_REVIEW)
    # 沒有樂觀鎖時，第二筆 UPDATE 會被 DB 的 CHECK 擋下 → INTERNAL_ERROR，這裡會抓到
    assert loser.reasons == (ReasonCode.INSUFFICIENT_BALANCE,)
    assert SqliteBalanceRepo(db).get("E003", LeaveType.ANNUAL).reserved_minutes == 480


# ---------- RULE-11～13：重疊請假（§5 重疊請假） ----------


def put_existing(world: World, owner: str, status: Status, leave_type: LeaveType) -> None:
    """直接寫入一筆既有的 12/2 整天申請；APPROVED 走 approve_and_reserve，預留照實發生。"""
    existing = LeaveRequest(
        id=f"existing-{owner}-{status}",
        employee_id=owner,
        submitted_at=FixedClock().now(),
        text="既有的 12/2 申請",
        parsed=replace(NEXT_WED_FULL_DAY, leave_type=leave_type),
        computed_minutes=Minutes(480),
        status=status,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key=f"existing-key-{owner}-{status}",
        version=0,
    )
    if status is Status.APPROVED:
        version = world.balance_store.get(owner, leave_type).version
        assert world.requests.approve_and_reserve(
            existing, balance_version=version, expected_request_version=None
        )
    else:
        world.requests.add(existing)


def test_rule_11_overlapping_approved_request_escalates_without_reservation():
    # 既有的是病假、新送的是特休：只比對同一假別的實作會漏掉
    world = World(NEXT_WED_FULL_DAY)
    put_existing(world, "E001", Status.APPROVED, LeaveType.SICK)

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.OVERLAPPING_REQUEST,)
    assert world.reserved("E001", LeaveType.ANNUAL) == 0
    assert world.reserved("E001", LeaveType.SICK) == 480, "既有的預留不變"


@pytest.mark.parametrize(
    ("owner", "status", "leave_type"),
    [
        ("E001", Status.REJECTED, LeaveType.SICK),
        ("E001", Status.PENDING_REVIEW, LeaveType.SICK),
        ("E002", Status.APPROVED, LeaveType.PERSONAL),  # E002 沒有病假餘額，用事假
    ],
    ids=["own_rejected", "own_pending", "other_employee_approved"],
)
def test_rule_12_non_approved_or_others_requests_do_not_count(
    owner: str, status: Status, leave_type: LeaveType
):
    world = World(NEXT_WED_FULL_DAY)
    put_existing(world, owner, status, leave_type)

    result = world.submit("E001")

    assert result.status is Status.APPROVED
    assert result.reasons == ()
    assert world.reserved("E001", LeaveType.ANNUAL) == 480


def test_rule_13_overlap_lookup_failure_never_approves():
    # 沒有注入時，這筆會被核准（同 DEC-08）
    world = World(NEXT_WED_FULL_DAY)
    world.requests = Exploding(world.requests, "list_approved")

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.INTERNAL_ERROR,)
    assert world.reserved("E001") == 0


# ---------- DEC-09 AuditLog ----------


def _parser_timeout(world: World) -> None:
    world.parser = FakeParser(error=ParserTimeout())


def _conflict_twice(world: World) -> None:
    world.requests = RacedRequests(world.requests, world.balances, races=2)


@pytest.mark.parametrize(
    ("parsed", "arrange", "status"),
    [
        (NEXT_WED_FULL_DAY, None, Status.APPROVED),
        (TODAY_FULL_DAY, None, Status.REJECTED),
        (replace(TODAY_FULL_DAY, stated_hours=4), None, Status.PENDING_REVIEW),
        (NEXT_WED_FULL_DAY, _parser_timeout, Status.PENDING_REVIEW),
        (NEXT_WED_FULL_DAY, _conflict_twice, Status.PENDING_REVIEW),
    ],
    ids=["approve", "reject", "escalate", "llm_timeout", "concurrent_update"],
)
def test_dec_09_every_submit_outcome_audited(parsed, arrange, status: Status):
    # 每條 return 分支（含核准成功直接 return、fail-closed 轉人工）都要留下剛好 1 筆
    world = World(parsed)
    if arrange is not None:
        arrange(world)

    result = world.submit("E001")

    assert result.status is status
    assert world.audit.events == [
        AuditEvent(at=FixedClock().now(), actor=SYSTEM, action=status, request_id=result.id)
    ]


def test_dec_09_idempotent_replay_not_audited():
    world = World(NEXT_WED_FULL_DAY)

    first = world.submit("E001")
    replayed = world.submit("E001")  # 同一個 Idempotency-Key 重送

    assert replayed == first
    assert [e.request_id for e in world.audit.events] == [first.id]


def test_dec_09_decision_write_failure_not_audited():
    # 駁回紀錄寫不進去 → 例外往外拋（DEC-08 附註），而且不能留下「不存在的決策」的稽核
    world = World(TODAY_FULL_DAY)
    world.requests = Exploding(world.requests, "add")

    with pytest.raises(RuntimeError, match="injected failure in add"):
        world.service().execute("E001", "今天請特休", idempotency_key="key-1")

    assert world.audit.events == []


def test_dec_09_failed_reservation_audits_fallback_not_approval():
    # 先寫 APPROVED 稽核再預留的實作：預留失敗時會留下一筆沒發生過的核准
    world = World(NEXT_WED_FULL_DAY)
    world.requests = Exploding(world.requests, "approve_and_reserve")

    result = world.submit("E001")

    assert result.status is Status.PENDING_REVIEW
    assert [(e.action, e.request_id) for e in world.audit.events] == [
        (Status.PENDING_REVIEW, result.id)
    ]


def test_dec_09_audit_failure_propagates_after_decision_stored():
    # spec DEC-09 寫入時機：稽核失敗不能被吞掉（也不能被 fail-closed 改寫成另一個決策）
    world = World(NEXT_WED_FULL_DAY)
    world.audit = Exploding(world.audit, "record")

    with pytest.raises(RuntimeError, match="injected failure in record"):
        world.service().execute("E001", "下週三請特休", idempotency_key="key-1")

    stored = world.requests.find_by_idempotency_key("E001", "key-1")
    assert stored is not None
    assert stored.status is Status.APPROVED
    assert world.reserved("E001") == 480


class DuplicateKeyRace:
    """approve_and_reserve 前，另一個同 key 的請求搶先核准並寫入；本筆撞 UNIQUE（IDEM-05）。"""

    def __init__(self, inner: InMemoryRequestRepo) -> None:
        self._inner = inner

    def approve_and_reserve(
        self, request: LeaveRequest, *, balance_version: int, expected_request_version: int | None
    ) -> bool:
        winner = replace(request, id="winner")
        assert self._inner.approve_and_reserve(
            winner, balance_version=balance_version, expected_request_version=None
        )
        raise DuplicateRequestError(request.employee_id, request.idempotency_key)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def test_dec_09_duplicate_key_race_loser_not_audited():
    # 輸家走 DuplicateRequestError 的 catch 路徑回傳贏家的結果，不能再記一筆
    world = World(NEXT_WED_FULL_DAY)
    world.requests = DuplicateKeyRace(world.requests)

    result = world.service().execute("E001", "下週三請特休", idempotency_key="key-1")

    assert result.id == "winner"
    assert world.audit.events == []


def test_rule_14_half_day_shortened_by_llm_escalates_without_reservation():
    # M10 評估 C10（gpt-4o）：「下午半天 4 小時」被解析成 13:00→17:00，起訖與時數一致而核准 4h
    world = World(
        replace(NEXT_WED_FULL_DAY, start=at(12, 2, 13), end=at(12, 2, 17), stated_hours=4)
    )

    result = world.submit("E001", text="下週三下午請半天特休 4 小時")

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (ReasonCode.HALF_DAY_MISMATCH,)
    assert world.reserved("E001") == 0


# ---------- M10：理由文字（spec §4.4） ----------

# 12/2 整天 8h + 12/3 08:30–13:30 4h = 12h；E003 特休只有 8h
TWELVE_HOURS = replace(NEXT_WED_FULL_DAY, end=at(12, 3, 13, 30), date_span="12/2 到 12/3")


def test_dec_11_dynamic_message_stored_with_request():
    # decide() 只取 code、把 Finding.message 丟掉（M10 之前的行為）
    world = World(TWELVE_HOURS)

    result = world.submit("E003", text="12/2 到 12/3 請特休")

    assert result.reasons == (ReasonCode.INSUFFICIENT_BALANCE,)
    assert result.reason_messages == {ReasonCode.INSUFFICIENT_BALANCE: "可用餘額不足，差 4 小時"}


def test_dec_11_hours_mismatch_message_stored_with_request():
    # 只保存某一種 code 的動態訊息 → 時數不符事後只剩預設說明（Codex review 1cf9ae2）
    world = World(replace(NEXT_WED_FULL_DAY, stated_hours=4))

    result = world.submit("E001")

    assert result.reasons == (ReasonCode.HOURS_MISMATCH,)
    assert result.reason_messages == {ReasonCode.HOURS_MISMATCH: "填寫 4 小時，依起訖計算為 8 小時"}


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ParserBadOutput("secret-llm-output"), ReasonCode.LLM_BAD_OUTPUT),
        (ParserTimeout("secret-llm-output"), ReasonCode.LLM_TIMEOUT),
    ],
    ids=["bad_output", "timeout"],
)
def test_dec_12_parser_failures_use_default_message(error, code):
    # 獨立的 catch 路徑可能把 LLM 原始輸出放進訊息（Codex review 1cf9ae2）
    world = World(NEXT_WED_FULL_DAY)
    world.parser = FakeParser(error=error)

    result = world.submit("E001")

    assert result.reasons == (code,)
    assert result.reason_messages == {}


def test_dec_12_fail_closed_uses_default_message_without_exception_text():
    # 把例外文字放進訊息 → 內部細節外洩到 API 與畫面
    world = World(NEXT_WED_FULL_DAY)
    world.parser = FakeParser(error=RuntimeError("secret-stack-detail"))

    result = world.submit("E001")

    assert result.reasons == (ReasonCode.INTERNAL_ERROR,)
    assert result.reason_messages == {}
    from app.domain.reason_messages import reason_details

    (detail,) = reason_details(result.reasons, result.reason_messages)
    assert detail.message.strip()
    assert "secret-stack-detail" not in detail.message


# ---------- M11：第二輪外部審閱（日期正確、只改錯其他欄位；FakeParser 注入） ----------

TOMORROW_FULL_DAY = replace(
    NEXT_WED_FULL_DAY, start=at(11, 25, 8, 30), end=at(11, 25, 17, 30), date_span="明天"
)


def assert_escalated(text: str, parsed: ParsedRequest, expected: ReasonCode) -> None:
    world = World(parsed)

    result = world.submit("E001", text=text)

    assert result.status is Status.PENDING_REVIEW
    assert result.reasons == (expected,)
    assert world.reserved("E001", parsed.leave_type) == 0


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("明天請病假", TOMORROW_FULL_DAY),  # 1：被改成特休
        ("明天請事假一天", replace(TOMORROW_FULL_DAY, leave_type=LeaveType.SICK)),  # 2
    ],
    ids=["round2_1", "round2_2"],
)
def test_rule_15_submit_leave_type_mismatch_escalates(text, parsed):
    assert_escalated(text, parsed, ReasonCode.LEAVE_TYPE_MISMATCH)


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("下週三下午請特休", NEXT_WED_FULL_DAY),  # 3：下午被改成整天
        ("明天 15:30 到 17:30 請特休", replace(TOMORROW_FULL_DAY, start=at(11, 25, 13))),  # 4
        ("明天開始請三天特休", TOMORROW_FULL_DAY),  # 6：三天被改成一天
    ],
    ids=["round2_3", "round2_4", "round2_6"],
)
def test_rule_16_18_submit_time_mismatch_escalates(text, parsed):
    assert_escalated(text, parsed, ReasonCode.TIME_MISMATCH)


def test_rule_19_submit_text_hours_mismatch_escalates():
    # 5：被改成整天、stated_hours 留 null
    assert_escalated("明天請特休 2 小時", TOMORROW_FULL_DAY, ReasonCode.HOURS_MISMATCH)


@pytest.mark.parametrize(
    ("text", "parsed", "expected"),
    [
        ("下週三 5號 請特休", NEXT_WED_FULL_DAY, ReasonCode.DATE_UNVERIFIED),  # 7
        ("明天請特休，不對，是下周五", TOMORROW_FULL_DAY, ReasonCode.DATE_CONFLICT),  # 8
        ("明天交接，月底請特休", TOMORROW_FULL_DAY, ReasonCode.DATE_UNVERIFIED),  # 9
        ("下個月 5 號請特休，明天先報備", TOMORROW_FULL_DAY, ReasonCode.DATE_UNVERIFIED),  # 10
    ],
    ids=["round2_7", "round2_8", "round2_9", "round2_10"],
)
def test_date_32_34_submit_unverified_text_escalates(text, parsed, expected):
    assert_escalated(text, parsed, expected)
