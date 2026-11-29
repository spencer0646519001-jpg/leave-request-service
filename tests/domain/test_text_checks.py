"""RULE-15～19：原文寫的假別、時段、時刻、天數、時數要和 LLM 的結果一致（spec §5，M11）。

斷言整組 reason：不該觸發的規則也不能誤殺。基準 11/24（二）；明天 = 11/25（三）。
"""

from datetime import datetime

import pytest

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.holidays import FakeHolidayCalendar
from app.domain.models import LeaveType, ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.domain.text_checks import cross_field_findings
from app.domain.work_calendar import working_minutes

ANNUAL, SICK, PERSONAL = LeaveType.ANNUAL, LeaveType.SICK, LeaveType.PERSONAL
TIME = ReasonCode.TIME_MISMATCH


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


TOMORROW = (at(11, 25, 8, 30), at(11, 25, 17, 30))
"""11/25 整天 8h。"""


def codes(
    text: str,
    start: datetime | None,
    end: datetime | None,
    leave_type: LeaveType | None = ANNUAL,
) -> set[ReasonCode]:
    parsed = ParsedRequest(leave_type=leave_type, start=start, end=end, date_span="明天")
    minutes = None
    if start is not None and end is not None:
        minutes = working_minutes(start, end, FakeHolidayCalendar())
    return {f.code for f in cross_field_findings(text, parsed, minutes)}


# ---------- RULE-15 假別 ----------


@pytest.mark.parametrize(
    ("text", "leave_type", "expected"),
    [
        ("明天請病假", ANNUAL, {ReasonCode.LEAVE_TYPE_MISMATCH}),  # 外部審閱 #1
        ("明天請事假一天", SICK, {ReasonCode.LEAVE_TYPE_MISMATCH}),  # 外部審閱 #2
        ("明天請病假，不是事假", SICK, {ReasonCode.LEAVE_TYPE_MISMATCH}),  # 兩種都寫
        # LLM 沒給假別：已有 PARSE_NO_TYPE，不重複報（Spencer 決定，DEC-05 衝突）
        ("明天請特休", None, set()),
        ("明天請特休", ANNUAL, set()),
        ("明天請年假", ANNUAL, set()),  # 年假 = 特休
        ("明天發燒想請假", SICK, set()),  # 原文沒有假別關鍵字 → 不檢查
    ],
    ids=[
        "sick_as_annual",
        "personal_as_sick",
        "two_types",
        "type_missing",
        "annual_ok",
        "nianjia_is_annual",
        "no_keyword",
    ],
)
def test_rule_15_leave_type_must_match_text(text, leave_type, expected):
    assert codes(text, *TOMORROW, leave_type=leave_type) == expected


# ---------- RULE-16 上午／下午 ----------


@pytest.mark.parametrize(
    ("text", "start", "end", "leave_type", "expected"),
    [
        # 外部審閱 #3：只寫「下午」不寫「半天」，被注入成整天
        ("下週三下午請特休", at(12, 2, 8, 30), at(12, 2, 17, 30), ANNUAL, {TIME}),
        ("明天上午或下午請特休", at(11, 25, 8, 30), at(11, 25, 12), ANNUAL, {TIME}),  # 兩種都寫
        ("明天下午請特休", at(11, 25, 13), at(11, 26, 17, 30), ANNUAL, {TIME}),  # 跨日
        ("明天早上請事假", at(11, 25, 13), at(11, 25, 17, 30), PERSONAL, {TIME}),  # 早上 = 上午
        # 不誤殺：時段內的小時請假，不要求剛好整個半天
        ("明天下午 15:30 到 17:30 請特休", at(11, 25, 15, 30), at(11, 25, 17, 30), ANNUAL, set()),
        ("明天早上 9:00 到 11:00 請事假", at(11, 25, 9), at(11, 25, 11), PERSONAL, set()),
        ("下週三下午請半天特休", at(12, 2, 13), at(12, 2, 17, 30), ANNUAL, set()),  # 邊界
    ],
    ids=[
        "afternoon_full_day",
        "both_periods",
        "multi_day",
        "zaoshang_is_morning",
        "hours_inside_afternoon",
        "hours_inside_morning",
        "exact_afternoon",
    ],
)
def test_rule_16_period_must_contain_range(text, start, end, leave_type, expected):
    assert codes(text, start, end, leave_type) == expected


# ---------- RULE-17 時刻 ----------


@pytest.mark.parametrize(
    ("text", "start", "end", "leave_type", "expected"),
    [
        # 外部審閱 #4：15:30 被注入成 13:00
        ("明天 15:30 到 17:30 請特休", at(11, 25, 13), at(11, 25, 17, 30), ANNUAL, {TIME}),
        # 口語時刻只偵測、不換算：就算換算後剛好對，也轉人工
        ("明天 3點 到 5點 請特休", at(11, 25, 15), at(11, 25, 17), ANNUAL, {TIME}),
        ("明天三點半前請特休", at(11, 25, 8, 30), at(11, 25, 15, 30), ANNUAL, {TIME}),
        # 看得出是時刻的「一點」：只認「一點半」時，下午時段檢查也會通過而核准（Codex f6dc293）
        ("明天下午一點開始請特休", at(11, 25, 14), at(11, 25, 17, 30), ANNUAL, {TIME}),
        ("明天一點鐘開始請特休", at(11, 25, 13), at(11, 25, 17, 30), ANNUAL, {TIME}),
        # 不誤殺
        (
            "明天 15:30 到 17:30 請特休 2 小時",
            at(11, 25, 15, 30),
            at(11, 25, 17, 30),
            ANNUAL,
            set(),
        ),
        (
            "明天 ９：００ 到 １１：００ 請事假",
            at(11, 25, 9),
            at(11, 25, 11),
            PERSONAL,
            set(),
        ),  # 全形
        ("明天有一點不舒服，請病假一天", *TOMORROW, SICK, set()),  # 「一點」不是時刻
    ],
    ids=[
        "clock_changed",
        "colloquial_arabic",
        "colloquial_chinese_half",
        "yidian_after_period",
        "yidian_zhong",
        "clock_and_hours_match",
        "fullwidth_colon",
        "yidian_not_clock",
    ],
)
def test_rule_17_clock_times_must_match(text, start, end, leave_type, expected):
    assert codes(text, start, end, leave_type) == expected


# ---------- RULE-18 天數 ----------


@pytest.mark.parametrize(
    ("text", "start", "end", "leave_type", "expected"),
    [
        ("明天開始請三天特休", *TOMORROW, ANNUAL, {TIME}),  # 外部審閱 #6：三天被注入成一天
        ("明天請特休一天", at(11, 25, 13), at(11, 25, 17, 30), ANNUAL, {TIME}),  # 一天卻是半天
        ("明天請病假一天，等 3 天後複診", *TOMORROW, SICK, {TIME}),  # 已知的安全誤判
        # 不誤殺
        ("明天請特休一天", *TOMORROW, ANNUAL, set()),
        ("12/1 到 12/3 請特休三天", at(12, 1, 8, 30), at(12, 3, 17, 30), ANNUAL, set()),
        ("12/1 到 12/2 請兩天事假", at(12, 1, 8, 30), at(12, 2, 17, 30), PERSONAL, set()),
        ("明天下午請半天特休", at(11, 25, 13), at(11, 25, 17, 30), ANNUAL, set()),  # 半天不算
    ],
    ids=[
        "three_days_as_one",
        "one_day_as_half",
        "days_in_reason",
        "one_full_day",
        "three_days",
        "liang_days",
        "half_day_not_count",
    ],
)
def test_rule_18_day_count_must_match(text, start, end, leave_type, expected):
    assert codes(text, start, end, leave_type) == expected


# ---------- RULE-19 原文時數 ----------


@pytest.mark.parametrize(
    ("text", "start", "end", "leave_type", "expected"),
    [
        # 外部審閱 #5：被注入成整天、stated_hours null，沒有可比對的時數
        ("明天請特休 2 小時", *TOMORROW, ANNUAL, {ReasonCode.HOURS_MISMATCH}),
        ("明天請特休 1.5h", at(11, 25, 9), at(11, 25, 11), ANNUAL, {ReasonCode.HOURS_MISMATCH}),
        (
            "明天請 3 個小時事假",
            at(11, 25, 8, 30),
            at(11, 25, 12),
            PERSONAL,
            {ReasonCode.HOURS_MISMATCH},
        ),
        # 不誤殺
        ("明天上午請 3.5 小時特休", at(11, 25, 8, 30), at(11, 25, 12), ANNUAL, set()),
        ("明天請 2h 事假", at(11, 25, 8, 30), at(11, 25, 10, 30), PERSONAL, set()),
        ("明天請特休 2 小時", None, None, ANNUAL, set()),  # 起訖 null → 不檢查（X02）
    ],
    ids=["two_hours_as_day", "decimal_h", "ge_xiaoshi", "decimal_ok", "h_ok", "dates_missing"],
)
def test_rule_19_text_hours_must_match(text, start, end, leave_type, expected):
    assert codes(text, start, end, leave_type) == expected


def test_rule_19_message_shows_both_hours():
    parsed = ParsedRequest(leave_type=ANNUAL, start=TOMORROW[0], end=TOMORROW[1], date_span="明天")

    (finding,) = cross_field_findings("明天請特休 2 小時", parsed, 480)

    assert finding.code is ReasonCode.HOURS_MISMATCH
    assert finding.message == "原文寫 2 小時，依起訖計算為 8 小時"


def test_rule_16_19_skipped_when_dates_missing():
    # 起訖為 null：已有 PARSE_NO_DATE，時段、時刻、天數、時數都不檢查（假別照常檢查）
    text = "明天下午 15:30 請特休三天 2 小時"
    assert codes(text, None, None, ANNUAL) == set()
