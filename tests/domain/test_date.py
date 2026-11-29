"""DATE-01～25：依 date_span 重算日期，並和 LLM 的 start／end 比對（spec §5）。"""

from datetime import UTC, date, datetime

import pytest

from app.adapters.fakes.clock import TAIPEI
from app.domain.dates import DateRange, resolve_span, text_date_reasons, validate_dates
from app.domain.models import ParsedRequest
from app.domain.reason_codes import ReasonCode

TUE_1124 = date(2026, 11, 24)
SUBMITTED_1124 = datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI)


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


def one_day(d: date) -> DateRange:
    return DateRange(start=d, end=d)


def full_day_request(span: str | None, month: int, day: int) -> ParsedRequest:
    return ParsedRequest(date_span=span, start=at(month, day, 8, 30), end=at(month, day, 17, 30))


def test_date_01_next_wed_from_tuesday():
    assert resolve_span("下週三", TUE_1124) == one_day(date(2026, 12, 2))


def test_date_02_next_wed_from_sunday():
    assert resolve_span("下週三", date(2026, 11, 29)) == one_day(date(2026, 12, 2))


def test_date_03_tomorrow():
    assert resolve_span("明天", TUE_1124) == one_day(date(2026, 11, 25))


def test_date_04_md_this_year():
    assert resolve_span("12/5", TUE_1124) == one_day(date(2026, 12, 5))


def test_date_05_md_rolls_to_next_year():
    assert resolve_span("1/5", TUE_1124) == one_day(date(2027, 1, 5))


def test_date_06_llm_start_mismatch():
    reasons = validate_dates(full_day_request("下週三", 12, 3), SUBMITTED_1124)

    assert ReasonCode.DATE_MISMATCH in reasons


def test_date_07_relative_and_absolute_conflict():
    reasons = validate_dates(full_day_request("下週三 12/5", 12, 2), SUBMITTED_1124)

    assert ReasonCode.DATE_CONFLICT in reasons


def test_date_08_start_in_past():
    reasons = validate_dates(full_day_request(None, 11, 23), SUBMITTED_1124)

    assert ReasonCode.DATE_IN_PAST in reasons


def test_date_09_end_equal_start_invalid():
    parsed = ParsedRequest(date_span="下週三", start=at(12, 2, 13), end=at(12, 2, 13))

    assert ReasonCode.INVALID_RANGE in validate_dates(parsed, SUBMITTED_1124)


def test_date_10_unknown_phrase_unverified():
    reasons = validate_dates(full_day_request("月底", 11, 30), SUBMITTED_1124)

    assert ReasonCode.DATE_UNVERIFIED in reasons


def test_date_11_this_wed_already_passed():
    thu_1126 = date(2026, 11, 26)
    submitted = datetime(2026, 11, 26, 9, 0, tzinfo=TAIPEI)

    assert resolve_span("這週三", thu_1126) == one_day(date(2026, 11, 25))
    assert ReasonCode.DATE_IN_PAST in validate_dates(full_day_request("這週三", 11, 25), submitted)


def test_date_12_today():
    assert resolve_span("今天", TUE_1124) == one_day(date(2026, 11, 24))


def test_date_13_day_after_tomorrow():
    assert resolve_span("後天", TUE_1124) == one_day(date(2026, 11, 26))


def test_date_14_chinese_month_day():
    assert resolve_span("12月5日", TUE_1124) == one_day(date(2026, 12, 5))


def test_date_15_md_today_is_today():
    assert resolve_span("11/24", TUE_1124) == one_day(date(2026, 11, 24))


def test_date_16_range_matches():
    parsed = ParsedRequest(date_span="12/4 到 12/7", start=at(12, 4, 8, 30), end=at(12, 7, 17, 30))

    assert validate_dates(parsed, SUBMITTED_1124) == ()


def test_date_17_range_end_mismatch():
    parsed = ParsedRequest(date_span="12/4 到 12/7", start=at(12, 4, 8, 30), end=at(12, 8, 17, 30))

    assert ReasonCode.DATE_MISMATCH in validate_dates(parsed, SUBMITTED_1124)


def test_date_18_missing_dates_still_checks_span():
    reasons = validate_dates(ParsedRequest(date_span="月底"), SUBMITTED_1124)

    assert ReasonCode.PARSE_NO_DATE in reasons
    assert ReasonCode.DATE_UNVERIFIED in reasons


def test_date_19_midnight_range_outside_working_hours():
    # M7 評估 H06：日期比對通過，但 12/8 00:00 讓 12/8 當天工時為 0（少算一天）
    parsed = ParsedRequest(date_span="12/1 到 12/8", start=at(12, 1, 0), end=at(12, 8, 0))

    assert validate_dates(parsed, SUBMITTED_1124) == (ReasonCode.OUTSIDE_WORKING_HOURS,)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (at(12, 2, 8, 30), at(12, 2, 12)),  # 上午半天，兩端都在邊界上
        (at(12, 2, 13), at(12, 2, 17, 30)),  # 下午半天
        (at(12, 2, 11), at(12, 2, 14)),  # 以小時請假、跨午休
        # 08:30 台北 = 00:30 UTC：要換成台北時間再判斷
        (datetime(2026, 12, 2, 0, 30, tzinfo=UTC), datetime(2026, 12, 2, 9, 30, tzinfo=UTC)),
    ],
    ids=["morning_half", "afternoon_half", "hourly_across_lunch", "utc_offset"],
)
def test_date_20_times_within_working_hours_pass(start, end):
    parsed = ParsedRequest(date_span="下週三", start=start, end=end)

    assert validate_dates(parsed, SUBMITTED_1124) == ()


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (at(12, 2, 8, 29), at(12, 2, 12)),
        (at(12, 2, 12, 30), at(12, 2, 17, 30)),  # 午休中開始
        (at(12, 2, 13), at(12, 2, 17, 31)),
    ],
    ids=["start_0829", "start_in_lunch_1230", "end_1731"],
)
def test_date_20_times_outside_working_hours_escalate(start, end):
    parsed = ParsedRequest(date_span="下週三", start=start, end=end)

    assert validate_dates(parsed, SUBMITTED_1124) == (ReasonCode.OUTSIDE_WORKING_HOURS,)


def test_date_21_date_in_text_missing_from_span_conflicts():
    # M7 評估 H03（gpt-4o）：span 只抄「下週三」，丟掉矛盾的 12/5；span 本身重算一致
    parsed = ParsedRequest(date_span="下週三", start=at(12, 2, 8, 30), end=at(12, 2, 17, 30))

    assert validate_dates(parsed, SUBMITTED_1124) == ()  # 只看 span 抓不到
    assert text_date_reasons("下週三 12/5 請特休", parsed, SUBMITTED_1124) == (
        ReasonCode.DATE_CONFLICT,
    )


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("12/1 到 12/8 請特休", at(12, 1, 8, 30), at(12, 8, 17, 30)),  # 區間兩端剛好是起訖
        ("下週三下午請半天", at(12, 2, 13), at(12, 2, 17, 30)),  # 日期詞後面接其他字
        ("明天 15:30 到 17:30 請特休", at(11, 25, 15, 30), at(11, 25, 17, 30)),  # 時刻不是日期
        ("過陣子想請特休", None, None),  # 起訖為 null 不檢查（已有 PARSE_NO_DATE）
    ],
    ids=["range_endpoints", "phrase_followed_by_text", "clock_time_not_date", "null_dates"],
)
def test_date_22_dates_in_text_within_range_pass(text, start, end):
    parsed = ParsedRequest(start=start, end=end)

    assert text_date_reasons(text, parsed, SUBMITTED_1124) == ()


@pytest.mark.parametrize(
    ("text", "span", "start", "end"),
    [
        # 外部審閱 #2：span 抄錯成 12/7，日期也照錯的 span 算 → 重算一致
        ("12月1號到12月8號請特休", "12/1 到 12/7", at(12, 1, 8, 30), at(12, 7, 17, 30)),
        # 外部審閱 #3：「下禮拜五」被抄成原文沒有的「這週五」
        ("下禮拜五想請特休", "這週五", at(11, 27, 8, 30), at(11, 27, 17, 30)),
        # 「昨天」被抄成「今天」，就不會是 DATE_IN_PAST
        ("昨天發燒請病假", "今天", at(11, 24, 8, 30), at(11, 24, 17, 30)),
        # 缺起訖時仍要檢查 span 出處，比照 DATE-18（Codex review fbed88f）
        ("昨天發燒請病假", "今天", None, None),
    ],
    ids=["range_end_rewritten", "relative_week_rewritten", "yesterday_as_today", "null_dates"],
)
def test_date_24_span_not_in_text_unverified(text, span, start, end):
    parsed = ParsedRequest(date_span=span, start=start, end=end)

    assert ReasonCode.DATE_UNVERIFIED in text_date_reasons(text, parsed, SUBMITTED_1124)


@pytest.mark.parametrize(
    ("text", "span", "start", "end"),
    [
        ("12/1到12/3請特休", "12/1 到 12/3", at(12, 1, 8, 30), at(12, 3, 17, 30)),  # 空白不同
        ("12/1\t到\n12/3請特休", "12/1 到 12/3", at(12, 1, 8, 30), at(12, 3, 17, 30)),  # tab／換行
        # 逐段比對：整段 span 當子字串比的實作會誤殺（Codex review 41614c1）
        ("12/1至12/3請特休", "12/1 到 12/3", at(12, 1, 8, 30), at(12, 3, 17, 30)),
        ("１２／４請事假", "12/4", at(12, 4, 8, 30), at(12, 4, 17, 30)),  # 原文全形
        ("１２／４請事假", "１２／４", at(12, 4, 8, 30), at(12, 4, 17, 30)),  # span 照抄全形
    ],
    ids=["spacing", "tab_newline", "different_separator", "fullwidth_text", "fullwidth_span"],
)
def test_date_25_normalized_span_in_text_passes(text, span, start, end):
    parsed = ParsedRequest(date_span=span, start=start, end=end)

    assert validate_dates(parsed, SUBMITTED_1124) == ()
    assert text_date_reasons(text, parsed, SUBMITTED_1124) == ()
