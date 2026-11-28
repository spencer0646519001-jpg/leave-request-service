"""DATE-01～17：依 date_span 重算日期，並和 LLM 的 start／end 比對（spec §5）。"""

from datetime import date, datetime

from app.adapters.fakes.clock import TAIPEI
from app.domain.dates import DateRange, resolve_span, validate_dates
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
