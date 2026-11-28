from datetime import datetime

from app.domain.models import ParsedRequest


class FakeParser:
    """回傳預先指定的結果，或丟出預先指定的例外。"""

    def __init__(self, result: ParsedRequest | None = None, error: Exception | None = None) -> None:
        self.result = result or ParsedRequest()
        self.error = error
        self.calls: list[tuple[str, datetime]] = []

    def parse(self, text: str, submitted_at: datetime) -> ParsedRequest:
        self.calls.append((text, submitted_at))
        if self.error is not None:
            raise self.error
        return self.result
