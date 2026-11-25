"""從環境變數讀設定。設定錯誤一律在啟動時報錯（ARCH-04，fail-closed）。"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class ConfigError(Exception):
    pass


class LLMProvider(StrEnum):
    FAKE = "fake"
    OPENAI_COMPAT = "openai_compat"


@dataclass(frozen=True)
class LLMConfig:
    provider: LLMProvider


@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig


def load_config(env: Mapping[str, str] | None = None) -> AppConfig:
    env = os.environ if env is None else env
    raw = env.get("LLM_PROVIDER")
    try:
        provider = LLMProvider(raw)
    except ValueError:
        allowed = ", ".join(p.value for p in LLMProvider)
        raise ConfigError(f"LLM_PROVIDER 必須是 {allowed} 其中之一，目前是 {raw!r}") from None
    return AppConfig(llm=LLMConfig(provider=provider))
