"""HOL-01～04：政府行政機關辦公日曆表 CSV adapter。只讀 repo 內樣本，不連網。

sample_2026.csv 刻意保留 UTF-8 BOM，與 data/holidays/ 的真實檔相同。
"""

from datetime import date
from pathlib import Path

import pytest

from app.adapters.holidays.csv_calendar import CsvHolidayCalendar, HolidayDataError
from app.domain.errors import CalendarUnavailableError
from app.domain.reason_codes import ReasonCode
from app.ports.holidays import HolidayCalendar

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "holidays"


@pytest.fixture
def calendar() -> CsvHolidayCalendar:
    return CsvHolidayCalendar.from_files([FIXTURES / "sample_2026.csv"])


def test_hol_01_flag_2_is_not_workday(calendar):
    assert isinstance(calendar, HolidayCalendar)
    assert calendar.is_workday(date(2026, 1, 1)) is False  # 週四，開國紀念日


def test_hol_02_saturday_flag_0_is_workday(calendar):
    assert calendar.is_workday(date(2026, 1, 3)) is True  # 週六補班


def test_hol_03_unloaded_year_is_calendar_unavailable(calendar):
    with pytest.raises(CalendarUnavailableError) as exc:
        calendar.is_workday(date(2028, 1, 3))
    assert exc.value.reason is ReasonCode.CALENDAR_UNAVAILABLE


def test_hol_04_missing_column_fails_loudly():
    with pytest.raises(HolidayDataError, match="是否放假"):
        CsvHolidayCalendar.from_files([FIXTURES / "missing_flag_column.csv"])


def test_hol_04_bad_date_fails_loudly():
    with pytest.raises(HolidayDataError, match="2026/01/01"):
        CsvHolidayCalendar.from_files([FIXTURES / "bad_date.csv"])


def test_hol_04_unknown_flag_fails_loudly():
    with pytest.raises(HolidayDataError, match="'5'"):
        CsvHolidayCalendar.from_files([FIXTURES / "bad_flag.csv"])
