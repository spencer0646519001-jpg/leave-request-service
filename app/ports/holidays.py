from datetime import date
from typing import Protocol, runtime_checkable


@runtime_checkable
class HolidayCalendar(Protocol):
    def is_workday(self, day: date) -> bool: ...
