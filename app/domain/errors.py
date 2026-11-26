"""Domain 例外。每個例外帶一個 reason code，由決策層轉成轉人工的理由。"""

from datetime import date

from app.domain.reason_codes import ReasonCode


class CalendarUnavailableError(Exception):
    """查詢的日期不在已載入的辦公日曆資料內（HOL-03）。"""

    reason = ReasonCode.CALENDAR_UNAVAILABLE

    def __init__(self, day: date) -> None:
        super().__init__(f"{day.isoformat()} 不在已載入的辦公日曆範圍內")
        self.day = day
