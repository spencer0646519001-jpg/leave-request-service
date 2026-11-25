from datetime import date

from app.config import LLMConfig
from app.domain.models import ParsedRequest


class OpenAICompatParser:
    """M5 才實作。M0 只負責讓 bootstrap 可以依設定組裝出這個類別。"""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def parse(self, text: str, today: date) -> ParsedRequest:
        raise NotImplementedError("OpenAICompatParser 在 M5 實作")
