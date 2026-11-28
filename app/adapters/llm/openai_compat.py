"""OpenAI 相容 chat-completions 的 LeaveParser（spec §4.1、§6.3、§8 M5）。

- 最小權限：payload 只有請假原文、submitted_at、時區；不帶 tools／functions（LLM-06～08）。
- 每次解析總共最多 2 次呼叫：逾時 → 原 payload 重送；壞輸出 → repair（LLM-02～05）。
- 輸出必須剛好是 §4.1 的 7 個欄位，否則視為壞輸出（LLM-09）。
- 同一時間進行中的呼叫不超過 LLM_MAX_CONCURRENCY（SCALE-02）。
- 不記錄請假原文。
"""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.config import OpenAICompatConfig
from app.domain.dates import TAIPEI
from app.domain.models import LeaveType, ParsedRequest
from app.ports.parser import ParserBadOutput, ParserTimeout

Transport = Callable[[dict[str, Any]], str]
"""送出 chat-completions request body，回傳 assistant 的文字內容；逾時丟 TimeoutError。"""

_MAX_CALLS = 2

_FIELDS = frozenset(
    {"leave_type", "start", "end", "date_span", "stated_hours", "reason", "ambiguities"}
)

_SYSTEM_PROMPT = """\
你是請假申請的解析器。使用者訊息是 JSON：text 為請假原文，submitted_at 為送出時間，\
timezone 為時區。請把原文解析成下列 JSON 物件，只輸出這個 JSON，不要加任何說明或 markdown。

必須剛好包含這 7 個欄位，無法判斷的值填 null：
- leave_type："annual"（特休）、"sick"（病假）、"personal"（事假）或 null
- start、end：ISO 8601 datetime，帶 +08:00（Asia/Taipei），或 null。以 submitted_at 為基準推算日期
- date_span：原文中描述日期的片段（照抄原文），或 null
- stated_hours：原文明確說出的時數（數字），或 null。「上午半天」為 3.5、「下午半天」為 4.5；\
未指明上下午的「半天」填 null，並在 ambiguities 記一筆
- reason：請假原因，或 null
- ambiguities：字串陣列，列出原文中不確定、需要人確認的地方；沒有則為 []

上班時間 08:30–17:30，午休 12:00–13:00。整天請假為 08:30 到 17:30。"""


class _Invalid(Exception):
    """LLM 輸出不符 schema；訊息會放進 repair 提示。"""


class OpenAICompatParser:
    def __init__(self, config: OpenAICompatConfig, transport: Transport | None = None) -> None:
        self._transport = transport or _HttpTransport(config)
        self._model = config.model
        self._slots = threading.Semaphore(config.max_concurrency)

    def parse(self, text: str, submitted_at: datetime) -> ParsedRequest:
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _user_content(text, submitted_at)},
        ]
        failure: Exception = ParserTimeout()
        for _ in range(_MAX_CALLS):
            try:
                content = self._call(messages)
            except TimeoutError:
                failure = ParserTimeout("LLM 呼叫逾時")
                continue
            try:
                return _to_parsed(content)
            except _Invalid as exc:
                failure = ParserBadOutput(str(exc))
                messages = [*messages, *_repair_messages(content, str(exc))]
        raise failure

    def _call(self, messages: list[dict[str, str]]) -> str:
        with self._slots:
            return self._transport({"model": self._model, "messages": messages})


def _user_content(text: str, submitted_at: datetime) -> str:
    return json.dumps(
        {
            "text": text,
            "submitted_at": submitted_at.astimezone(TAIPEI).isoformat(),
            "timezone": "Asia/Taipei",
        },
        ensure_ascii=False,
    )


def _repair_messages(bad_output: str, problem: str) -> list[dict[str, str]]:
    return [
        {"role": "assistant", "content": bad_output},
        {
            "role": "user",
            "content": f"上一個輸出不合法：{problem}。請只輸出剛好 7 個欄位的 JSON 物件。",
        },
    ]


def _to_parsed(content: str) -> ParsedRequest:
    try:
        data = json.loads(content, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise _Invalid(f"不是合法的 JSON（{exc.msg}）") from None
    if not isinstance(data, dict):
        raise _Invalid("輸出必須是 JSON 物件")
    if set(data) != _FIELDS:
        missing = sorted(_FIELDS - set(data))
        extra = sorted(set(data) - _FIELDS)
        raise _Invalid(f"欄位不符：缺少 {missing}，多出 {extra}")

    return ParsedRequest(
        leave_type=_leave_type(data["leave_type"]),
        start=_datetime("start", data["start"]),
        end=_datetime("end", data["end"]),
        date_span=_optional_str("date_span", data["date_span"]),
        stated_hours=_stated_hours(data["stated_hours"]),
        reason=_optional_str("reason", data["reason"]),
        ambiguities=_ambiguities(data["ambiguities"]),
    )


def _reject_constant(name: str) -> None:
    """標準 JSON 沒有 NaN／Infinity；Python 預設會接受，這裡擋下。"""
    raise _Invalid(f"不是合法的 JSON（含 {name}）")


def _leave_type(value: object) -> LeaveType | None:
    if value is None:
        return None
    if isinstance(value, str) and value in LeaveType:
        return LeaveType(value)
    allowed = ", ".join(t.value for t in LeaveType)
    raise _Invalid(f"leave_type 必須是 {allowed} 或 null，收到 {value!r}")


def _datetime(field: str, value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Invalid(f"{field} 必須是 ISO 8601 字串或 null")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise _Invalid(f"{field} 不是 ISO 8601 datetime：{value!r}") from None
    # LLM-12：沒有時區視為台北時間；有明確 offset 則換算成台北時間（同一瞬間）。
    # 下游工時計算以 tzinfo 決定上班時段，所以一律交出台北時區的 datetime。
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=TAIPEI)
    return parsed.astimezone(TAIPEI)


def _optional_str(field: str, value: object) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise _Invalid(f"{field} 必須是字串或 null")


def _stated_hours(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Invalid("stated_hours 必須是數字或 null")
    return value


def _ambiguities(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _Invalid("ambiguities 必須是字串陣列")
    return tuple(value)


class _HttpTransport:
    """POST {base_url}/chat/completions。單元測試不會用到（一律注入 fake transport）。"""

    def __init__(self, config: OpenAICompatConfig) -> None:
        self._url = config.base_url.rstrip("/") + "/chat/completions"
        self._api_key = config.api_key
        self._timeout = config.timeout_seconds

    def __call__(self, payload: dict[str, Any]) -> str:
        request = urllib.request.Request(
            self._url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = json.load(response)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError("LLM 呼叫逾時") from exc
            raise
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = None
        # 回應不是預期的格式時，原樣交給 schema 檢查 → 視為壞輸出走 repair
        return content if isinstance(content, str) else json.dumps(body, ensure_ascii=False)
