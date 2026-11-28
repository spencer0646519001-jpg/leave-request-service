from datetime import datetime
from typing import Protocol, runtime_checkable

from app.domain.models import ParsedRequest


class ParserTimeout(Exception):
    """LLM 逾時 → LLM_TIMEOUT。"""


class ParserBadOutput(Exception):
    """LLM 回傳不符 schema → LLM_BAD_OUTPUT。"""


@runtime_checkable
class LeaveParser(Protocol):
    def parse(self, text: str, submitted_at: datetime) -> ParsedRequest:
        """submitted_at 必須帶時區。失敗時丟出 ParserTimeout 或 ParserBadOutput。"""
        ...
