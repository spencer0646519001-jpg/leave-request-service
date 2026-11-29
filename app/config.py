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
class OpenAICompatConfig:
    base_url: str
    model: str
    api_key: str
    timeout_seconds: float
    max_concurrency: int
    queue_timeout_seconds: float
    """等並發空位的期限（LLM-14）；沒設定時等於 timeout_seconds。"""


@dataclass(frozen=True)
class LLMConfig:
    provider: LLMProvider
    openai_compat: OpenAICompatConfig | None = None
    """provider 為 openai_compat 時一定有值；fake 時為 None。"""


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
    openai_compat = _openai_compat(env) if provider is LLMProvider.OPENAI_COMPAT else None
    return AppConfig(
        llm=LLMConfig(provider=provider, openai_compat=openai_compat),
        decision_mode=_decision_mode(env.get("DECISION_MODE")),
        leave_unit_minutes=_leave_unit_minutes(env.get("LEAVE_UNIT_MINUTES")),
    )


def _openai_compat(env: Mapping[str, str]) -> OpenAICompatConfig:
    """LLM-10：全部必填，沒有預設值（包含金鑰）。"""

    def required(name: str) -> str:
        value = env.get(name)
        if not value:
            raise ConfigError(f"LLM_PROVIDER=openai_compat 時必須設定 {name}")
        return value

    timeout = _positive_seconds("LLM_TIMEOUT_SECONDS", required("LLM_TIMEOUT_SECONDS"))

    concurrency_raw = required("LLM_MAX_CONCURRENCY")
    try:
        concurrency = int(concurrency_raw)
    except ValueError:
        concurrency = 0
    if concurrency <= 0:
        raise ConfigError(f"LLM_MAX_CONCURRENCY 必須是正整數，目前是 {concurrency_raw!r}")

    # LLM-14：選填，沒設定時等於單次呼叫逾時；設了（含空字串）就必須是正數
    queue_raw = env.get("LLM_QUEUE_TIMEOUT_SECONDS")
    queue_timeout = (
        timeout if queue_raw is None else _positive_seconds("LLM_QUEUE_TIMEOUT_SECONDS", queue_raw)
    )

    return OpenAICompatConfig(
        base_url=required("LLM_BASE_URL"),
        model=required("LLM_MODEL"),
        api_key=required("LLM_API_KEY"),
        timeout_seconds=timeout,
        max_concurrency=concurrency,
        queue_timeout_seconds=queue_timeout,
    )


def _positive_seconds(name: str, raw: str) -> float:
    try:
        seconds = float(raw)
    except ValueError:
        seconds = 0.0
    if not seconds > 0:
        raise ConfigError(f"{name} 必須是正數，目前是 {raw!r}")
    return seconds


def _decision_mode(raw: str | None) -> DecisionMode:
    if raw is None:
        return DecisionMode.AUTO
    try:
        mode = DecisionMode(raw)
    except ValueError:
        allowed = ", ".join(m.value for m in DecisionMode)
        raise ConfigError(f"DECISION_MODE 必須是 {allowed} 其中之一，目前是 {raw!r}") from None
    if mode is DecisionMode.RECOMMEND:
        # CFG-04：接受設定卻照 auto 自動核准 = fail-open
        raise ConfigError("DECISION_MODE=recommend 尚未實作，請改用 auto")
    return mode


def _leave_unit_minutes(raw: str | None) -> int:
    if raw is None:
        return 1
    try:
        minutes = int(raw)
    except ValueError:
        minutes = 0
    if minutes <= 0:
        raise ConfigError(f"LEAVE_UNIT_MINUTES 必須是正整數，目前是 {raw!r}")
    if minutes != 1:
        # CFG-05：程式還沒用到這個值；接受設定卻照 1 分鐘扣 = 設定被默默忽略
        raise ConfigError(f"LEAVE_UNIT_MINUTES={minutes} 尚未實作，請設成 1 或不設定")
    return minutes
