from datetime import datetime
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """回傳含 Asia/Taipei 時區的現在時間。"""
        ...
