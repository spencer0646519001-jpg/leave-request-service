"""從環境變數讀設定。設定錯誤一律在啟動時報錯（ARCH-04，fail-closed）。"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class ConfigError(Exception):
    pass


class DecisionMode(StrEnum):
    AUTO = "auto"
    """系統直接核准／駁回。"""
    RECOMMEND = "recommend"
    """系統只給建議，全部進 PENDING_REVIEW 由當班主管確認。"""


class LLMProvider(StrEnum):
    FAKE = "fake"
    OPENAI_COMPAT = "openai_compat"


@dataclass(frozen=True)
class LLMConfig:
    provider: LLMProvider


@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig
    decision_mode: DecisionMode = DecisionMode.AUTO
    leave_unit_minutes: int = 1


def load_config(env: Mapping[str, str] | None = None) -> AppConfig:
    env = os.environ if env is None else env
    raw = env.get("LLM_PROVIDER")
    try:
        provider = LLMProvider(raw)
    except ValueError:
        allowed = ", ".join(p.value for p in LLMProvider)
        raise ConfigError(f"LLM_PROVIDER 必須是 {allowed} 其中之一，目前是 {raw!r}") from None
    return AppConfig(
        llm=LLMConfig(provider=provider),
        decision_mode=_decision_mode(env.get("DECISION_MODE")),
        leave_unit_minutes=_leave_unit_minutes(env.get("LEAVE_UNIT_MINUTES")),
    )


def _decision_mode(raw: str | None) -> DecisionMode:
    if raw is None:
        return DecisionMode.AUTO
    try:
        return DecisionMode(raw)
    except ValueError:
        allowed = ", ".join(m.value for m in DecisionMode)
        raise ConfigError(f"DECISION_MODE 必須是 {allowed} 其中之一，目前是 {raw!r}") from None


def _leave_unit_minutes(raw: str | None) -> int:
    if raw is None:
        return 1
    try:
        minutes = int(raw)
    except ValueError:
        minutes = 0
    if minutes <= 0:
        raise ConfigError(f"LEAVE_UNIT_MINUTES 必須是正整數，目前是 {raw!r}")
    return minutes
