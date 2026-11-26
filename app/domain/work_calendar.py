"""工作時數計算（spec §5）：08:30–17:30，午休 12:00–13:00。"""

from datetime import datetime, time, timedelta

from app.domain.models import Minutes
from app.ports.holidays import HolidayCalendar

WORK_PERIODS = (
    (time(8, 30), time(12, 0)),
    (time(13, 0), time(17, 30)),
)


def working_minutes(start: datetime, end: datetime, calendar: HolidayCalendar) -> Minutes:
    """start 到 end 之間落在上班日、上班時段內的分鐘數。

    午休、上班前、下班後都不計。非上班日整天不計。
    日期超出日曆資料時，calendar 會拋 CalendarUnavailableError，這裡不攔。
    """
    total = timedelta()
    day = start.date()
    while day <= end.date():
        if calendar.is_workday(day):
            for opens, closes in WORK_PERIODS:
                lo = max(start, datetime.combine(day, opens, start.tzinfo))
                hi = min(end, datetime.combine(day, closes, start.tzinfo))
                if hi > lo:
                    total += hi - lo
        day += timedelta(days=1)
    return Minutes(total // timedelta(minutes=1))
