from datetime import datetime
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
SPEC_BASE_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI)
"""§8 的基準日 2026-11-24（二）。"""


class FixedClock:
    def __init__(self, at: datetime = SPEC_BASE_NOW) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at
