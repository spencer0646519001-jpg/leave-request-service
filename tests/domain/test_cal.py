"""CAL-01～09：工作時數計算。

工作時間 08:30–17:30，午休 12:00–13:00（spec §5）。時數以分鐘（整數）表示。
"""

from datetime import date, datetime

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.holidays import FakeHolidayCalendar
from app.domain.work_calendar import working_minutes


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


def hours(h: float) -> int:
    return int(h * 60)


def test_cal_01_afternoon_half_day_is_4_5h():
    assert working_minutes(at(12, 2, 13), at(12, 2, 17, 30), FakeHolidayCalendar()) == hours(4.5)


def test_cal_02_morning_half_day_is_3_5h():
    assert working_minutes(at(12, 2, 8, 30), at(12, 2, 12), FakeHolidayCalendar()) == hours(3.5)


def test_cal_03_full_day_is_8h():
    assert working_minutes(at(12, 2, 8, 30), at(12, 2, 17, 30), FakeHolidayCalendar()) == hours(8)


def test_cal_04_weekend_skipped():
    assert working_minutes(at(12, 4, 8, 30), at(12, 7, 17, 30), FakeHolidayCalendar()) == hours(16)


def test_cal_05_weekend_only_is_zero():
    assert working_minutes(at(12, 5, 8, 30), at(12, 6, 17, 30), FakeHolidayCalendar()) == 0


def test_cal_06_holiday_is_zero():
    calendar = FakeHolidayCalendar(holidays=[date(2026, 12, 2)])
    assert working_minutes(at(12, 2, 8, 30), at(12, 2, 17, 30), calendar) == 0


def test_cal_07_makeup_workday_counted():
    calendar = FakeHolidayCalendar(makeup_workdays=[date(2026, 12, 5)])
    assert working_minutes(at(12, 5, 8, 30), at(12, 5, 17, 30), calendar) == hours(8)


def test_cal_08_span_across_lunch_excludes_lunch():
    assert working_minutes(at(12, 2, 11), at(12, 2, 14), FakeHolidayCalendar()) == hours(2)


def test_cal_09_before_work_hours_is_zero():
    assert working_minutes(at(12, 2, 7), at(12, 2, 8, 30), FakeHolidayCalendar()) == 0
