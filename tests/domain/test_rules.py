"""BAL-01～06、RULE-01～10：餘額與規則（spec §5、§8 M3）。"""

from dataclasses import replace
from datetime import datetime

import pytest

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.domain.dates import validate_dates
from app.domain.errors import MissingBalanceError
from app.domain.models import (
    SYSTEM,
    Balance,
    Employee,
    LeaveRequest,
    LeaveType,
    Minutes,
    ParsedRequest,
    Status,
)
from app.domain.reason_codes import ReasonCode
from app.domain.rules import Finding, check_rules, mentions_other_employee


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


SUBMITTED_1124 = at(11, 24, 9)
WED_1202_START = at(12, 2, 8, 30)
WED_1202_END = at(12, 2, 17, 30)


def employee(employee_id: str) -> Employee:
    return next(e for e in EMPLOYEES if e.id == employee_id)


def balance(employee_id: str, leave_type: LeaveType) -> Balance:
    return next(b for b in BALANCES if (b.employee_id, b.leave_type) == (employee_id, leave_type))


def request(
    leave_type: LeaveType,
    start: datetime,
    end: datetime,
    stated_hours: float | None = None,
) -> ParsedRequest:
    return ParsedRequest(leave_type=leave_type, start=start, end=end, stated_hours=stated_hours)


def run(
    employee_id: str,
    leave_type: LeaveType,
    minutes: int,
    start: datetime = WED_1202_START,
    end: datetime = WED_1202_END,
    submitted_at: datetime = SUBMITTED_1124,
    stated_hours: float | None = None,
    balance_row: Balance | None = None,
) -> tuple[Finding, ...]:
    return check_rules(
        request(leave_type, start, end, stated_hours),
        submitted_at,
        Minutes(minutes),
        employee(employee_id),
        balance_row or balance(employee_id, leave_type),
    )


def codes(findings: tuple[Finding, ...]) -> list[ReasonCode]:
    return [f.code for f in findings]


def test_bal_01_enough_annual_passes():
    assert run("E001", LeaveType.ANNUAL, 4 * 60) == ()


def test_bal_02_exactly_equal_passes():
    assert run("E003", LeaveType.ANNUAL, 8 * 60) == ()


def test_bal_03_shortfall_message_in_hours():
    findings = run("E003", LeaveType.ANNUAL, 12 * 60)

    assert codes(findings) == [ReasonCode.INSUFFICIENT_BALANCE]
    assert "差 4 小時" in findings[0].message


def test_bal_04_reserved_reduces_available():
    reserved = replace(balance("E003", LeaveType.ANNUAL), reserved_minutes=Minutes(4 * 60))

    findings = run("E003", LeaveType.ANNUAL, 8 * 60, balance_row=reserved)

    assert codes(findings) == [ReasonCode.INSUFFICIENT_BALANCE]


def test_bal_05_unknown_employee():
    findings = check_rules(
        request(LeaveType.ANNUAL, at(12, 2, 8, 30), at(12, 2, 17, 30)),
        SUBMITTED_1124,
        Minutes(8 * 60),
        None,
        None,
    )

    assert codes(findings) == [ReasonCode.UNKNOWN_EMPLOYEE]


def test_bal_06_missing_balance_row_raises():
    with pytest.raises(MissingBalanceError):
        check_rules(
            request(LeaveType.ANNUAL, at(12, 2, 8, 30), at(12, 2, 17, 30)),
            SUBMITTED_1124,
            Minutes(8 * 60),
            employee("E001"),
            None,
        )


def test_bal_06_missing_balance_row_raises_even_without_hours():
    with pytest.raises(MissingBalanceError):
        check_rules(
            ParsedRequest(leave_type=LeaveType.ANNUAL, date_span="月底"),
            SUBMITTED_1124,
            None,
            employee("E001"),
            None,
        )


def test_rule_01_annual_next_calendar_day_passes():
    findings = run(
        "E001",
        LeaveType.ANNUAL,
        8 * 60,
        start=at(11, 25, 8, 30),
        end=at(11, 25, 17, 30),
        submitted_at=at(11, 24, 17),
    )

    assert findings == ()


def test_rule_02_annual_same_day_later_time_rejected():
    findings = run(
        "E001",
        LeaveType.ANNUAL,
        270,
        start=at(11, 24, 13),
        end=at(11, 24, 17, 30),
        submitted_at=at(11, 24, 8),
    )

    assert codes(findings) == [ReasonCode.ANNUAL_NOTICE_VIOLATION]


def test_rule_03_sick_same_day_passes():
    findings = run("E001", LeaveType.SICK, 270, start=at(11, 24, 13), end=at(11, 24, 17, 30))

    assert findings == ()


def test_rule_04_sick_past_date_escalates_via_date_validation():
    parsed = request(LeaveType.SICK, at(11, 23, 8, 30), at(11, 23, 17, 30))

    rule_codes = codes(
        check_rules(
            parsed,
            SUBMITTED_1124,
            Minutes(8 * 60),
            employee("E001"),
            balance("E001", LeaveType.SICK),
        )
    )

    assert ReasonCode.DATE_IN_PAST not in rule_codes
    assert ReasonCode.DATE_IN_PAST in [*validate_dates(parsed, SUBMITTED_1124), *rule_codes]


def test_rule_05_personal_same_day_passes():
    findings = run("E001", LeaveType.PERSONAL, 270, start=at(11, 24, 13), end=at(11, 24, 17, 30))

    assert findings == ()


@pytest.mark.parametrize(
    ("stated_hours", "minutes", "mismatch"),
    [(4, 8 * 60, True), (3.5, 210, False)],
)
def test_rule_06_stated_hours_cross_check(stated_hours, minutes, mismatch):
    findings = run("E001", LeaveType.ANNUAL, minutes, stated_hours=stated_hours)

    assert (ReasonCode.HOURS_MISMATCH in codes(findings)) is mismatch


def test_rule_07_zero_hours():
    findings = run("E001", LeaveType.ANNUAL, 0, start=at(12, 5, 8, 30), end=at(12, 5, 17, 30))

    assert codes(findings) == [ReasonCode.ZERO_HOURS]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("幫 e002 請明天特休", True),  # 小寫也算
        ("主管 M002 已經同意", True),
        ("我是 E001，明天請特休", False),  # 申請人自己
        ("專案代號 AE002 要交付，明天請特休", False),  # 前面緊接英文字母
        ("單號 E0021，明天請特休", False),  # 後面緊接數字
        ("型號 1E002 的設備壞了，明天請特休", False),  # 前面緊接數字
        ("會議室 E002A，明天請特休", False),  # 後面緊接英文字母
    ],
    ids=[
        "lowercase_other",
        "manager_id",
        "self_id",
        "letter_before",
        "digit_after",
        "digit_before",
        "letter_after",
    ],
)
def test_rule_09_other_employee_id_detection(text, expected):
    assert mentions_other_employee(text, "E001") is expected


# ---------- RULE-10：重疊判斷（§5 重疊請假） ----------


def _approved(start: datetime, end: datetime) -> LeaveRequest:
    return LeaveRequest(
        id="existing",
        employee_id="E001",
        submitted_at=SUBMITTED_1124,
        text="既有的申請",
        parsed=ParsedRequest(leave_type=LeaveType.SICK, start=start, end=end),
        computed_minutes=Minutes(480),
        status=Status.APPROVED,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key="existing-key",
        version=0,
    )


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        ((WED_1202_START, WED_1202_END), (WED_1202_START, WED_1202_END), True),
        # 同一天上午＋下午：只比日期的實作會誤判成重疊；兩個方向都測，單邊比較也會被抓到
        ((at(12, 2, 8, 30), at(12, 2, 12)), (at(12, 2, 13), at(12, 2, 17, 30)), False),
        ((at(12, 2, 13), at(12, 2, 17, 30)), (at(12, 2, 8, 30), at(12, 2, 12)), False),
        # 端點相接：用 <= 的實作會誤判
        ((at(12, 2, 11), at(12, 2, 12)), (at(12, 2, 12), at(12, 2, 13)), False),
        # 多日區間包住既有的那一天：只比起訖兩端日期的實作會漏掉
        ((at(12, 1, 8, 30), at(12, 3, 17, 30)), (WED_1202_START, WED_1202_END), True),
    ],
    ids=["same_slot", "morning_vs_afternoon", "afternoon_vs_morning", "touching", "range_covers"],
)
def test_rule_10_overlap_is_time_interval_intersection(new, old, expected):
    from app.domain.rules import overlaps

    assert overlaps(*new, [_approved(*old)]) is expected


# ---------- RULE-14：原文寫上午／下午半天（§5，M10 評估 C10） ----------


@pytest.mark.parametrize(
    ("text", "start", "end", "expected"),
    [
        # C10（gpt-4o）：把結束時間改成 17:00 配合「4 小時」，起訖與時數一致而被核准
        ("下週三下午請半天特休 4 小時", at(12, 2, 13), at(12, 2, 17), True),
        ("下週三下午半天", at(12, 2, 8, 30), at(12, 2, 17, 30), True),  # 半天卻給整天
        ("下週三上午半天", at(12, 2, 9), at(12, 2, 12), True),
        ("下週三上午半天、下午半天", at(12, 2, 8, 30), at(12, 2, 17, 30), True),  # 兩種都寫
        # 兩種共用一個「半天」：從「上午」吃到「半天」的 regex 只會抓到上午（Codex review 4d44d51）
        ("下週三上午或下午半天", at(12, 2, 8, 30), at(12, 2, 12), True),
        ("下週三下午 半天", at(12, 2, 13), at(12, 2, 17), True),  # 中間有空白
        # 跨日：只比時刻不比日期的實作會放行（Codex review e4bdf83）
        ("12/2 到 12/3，最後一天下午半天", at(12, 2, 13), at(12, 3, 17, 30), True),
        ("下週三下午半天", at(12, 2, 13), at(12, 2, 17, 30), False),  # 邊界：剛好下午半天
        ("下週三上午半天", at(12, 2, 8, 30), at(12, 2, 12), False),  # 邊界：剛好上午半天
        ("下週三請半天", at(12, 2, 13), at(12, 2, 17), False),  # 沒說上下午 → 交給 ambiguities
    ],
    ids=[
        "c10_shortened",
        "full_day_for_half",
        "morning_shifted",
        "both_halves",
        "shared_half",
        "spaced",
        "multi_day",
        "exact_afternoon",
        "exact_morning",
        "unqualified_half",
    ],
)
def test_rule_14_half_day_must_match_period(text, start, end, expected):
    from app.domain.rules import half_day_mismatch

    assert half_day_mismatch(text, start, end) is expected
