"""依設定組裝 adapters。換 LLM 只改設定，不改程式碼（ARCH-03）。"""

from typing import assert_never

from app.adapters.fakes.parser import FakeParser
from app.adapters.llm.openai_compat import OpenAICompatParser
from app.config import AppConfig, LLMProvider
from app.ports.parser import LeaveParser


def build_parser(config: AppConfig) -> LeaveParser:
    match config.llm.provider:
        case LLMProvider.FAKE:
            return FakeParser()
        case LLMProvider.OPENAI_COMPAT:
            return OpenAICompatParser(config.llm)
        case unreachable:
            assert_never(unreachable)
