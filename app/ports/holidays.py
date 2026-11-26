from datetime import date
from typing import Protocol, runtime_checkable


@runtime_checkable
class HolidayCalendar(Protocol):
    def is_workday(self, day: date) -> bool:
        """day 是否為上班日（含補班日）。

        day 不在資料範圍內時拋 app.domain.errors.CalendarUnavailableError，不得自行猜測。
        """
        ...
