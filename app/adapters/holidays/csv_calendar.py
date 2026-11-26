"""政府行政機關辦公日曆表（data.gov.tw dataset 14718）的 CSV adapter。

只讀本地檔；下載由 scripts/fetch_holidays.py 負責。
"""

import csv
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from pathlib import Path

from app.domain.errors import CalendarUnavailableError

DATE_COLUMN = "西元日期"
FLAG_COLUMN = "是否放假"
IS_WORKDAY_BY_FLAG = {"0": True, "2": False}


class HolidayDataError(ValueError):
    """CSV 欄位缺失或格式錯誤（HOL-04）。載入時就失敗，不帶著壞資料啟動。"""


class CsvHolidayCalendar:
    def __init__(self, workdays: Mapping[date, bool]) -> None:
        self._workdays = dict(workdays)

    @classmethod
    def from_files(cls, paths: Iterable[Path]) -> "CsvHolidayCalendar":
        workdays: dict[date, bool] = {}
        for path in paths:
            workdays.update(_load(path))
        return cls(workdays)

    def is_workday(self, day: date) -> bool:
        try:
            return self._workdays[day]
        except KeyError:
            raise CalendarUnavailableError(day) from None


def _load(path: Path) -> dict[date, bool]:
    # 政府檔以 UTF-8 BOM 開頭；utf-8-sig 有無 BOM 都能讀
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in (DATE_COLUMN, FLAG_COLUMN) if c not in (reader.fieldnames or [])]
        if missing:
            raise HolidayDataError(f"{path.name}：缺少欄位 {', '.join(missing)}")

        workdays = {}
        for line, row in enumerate(reader, start=2):
            raw_date = (row[DATE_COLUMN] or "").strip()
            raw_flag = (row[FLAG_COLUMN] or "").strip()
            try:
                day = datetime.strptime(raw_date, "%Y%m%d").date()
            except ValueError:
                raise HolidayDataError(
                    f"{path.name} 第 {line} 行：{DATE_COLUMN} {raw_date!r} 不是 YYYYMMDD"
                ) from None
            if raw_flag not in IS_WORKDAY_BY_FLAG:
                raise HolidayDataError(
                    f"{path.name} 第 {line} 行：{FLAG_COLUMN} {raw_flag!r} 不是 0 或 2"
                )
            workdays[day] = IS_WORKDAY_BY_FLAG[raw_flag]
        return workdays
