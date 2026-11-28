from datetime import datetime
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(TAIPEI)
