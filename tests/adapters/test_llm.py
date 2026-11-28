"""LLM-01～09、LLM-12、SCALE-02：OpenAICompatParser（spec §4.1、§6.3、§8 M5）。

一律用 fake transport，不連網路。"""

import copy
import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.seed import EMPLOYEES
from app.adapters.llm.openai_compat import OpenAICompatParser
from app.config import load_config
from app.domain.models import LeaveType, ParsedRequest
from app.ports.parser import ParserBadOutput, ParserTimeout

OPENAI_COMPAT_ENV = {
    "LLM_PROVIDER": "openai_compat",
    "LLM_BASE_URL": "http://127.0.0.1:9/v1",
    "LLM_MODEL": "dummy-model",
    "LLM_API_KEY": "dummy-key",
    "LLM_TIMEOUT_SECONDS": "1",
    "LLM_MAX_CONCURRENCY": "1",
}

TEXT = "下週三想請特休一天，家庭旅遊"
SUBMITTED_AT = datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI)
TOOL_KEYS = {"tools", "functions", "tool_choice", "function_call"}


def llm_output(**overrides) -> dict:
    """LLM 對 TEXT 的合法輸出（§4.1 的 7 個欄位）。"""
    output = {
        "leave_type": "annual",
        "start": "2026-12-02T08:30:00+08:00",
        "end": "2026-12-02T17:30:00+08:00",
        "date_span": "下週三",
        "stated_hours": 8,
        "reason": "家庭旅遊",
        "ambiguities": [],
    }
    output.update(overrides)
    return output


VALID = json.dumps(llm_output(), ensure_ascii=False)
EXPECTED = ParsedRequest(
    leave_type=LeaveType.ANNUAL,
    start=datetime(2026, 12, 2, 8, 30, tzinfo=TAIPEI),
    end=datetime(2026, 12, 2, 17, 30, tzinfo=TAIPEI),
    date_span="下週三",
    stated_hours=8,
    reason="家庭旅遊",
    ambiguities=(),
)
BAD_JSON = '{"leave_type": "annual", "start": '


class ScriptedTransport:
    """依序回傳字串或丟出例外；腳本用完還被呼叫就丟 IndexError（代表多呼叫了一次）。"""

    def __init__(self, *script: str | BaseException) -> None:
        self.script = list(script)
        self.payloads: list[dict] = []

    def __call__(self, payload: dict) -> str:
        self.payloads.append(copy.deepcopy(payload))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def make_parser(transport, **env_overrides: str) -> OpenAICompatParser:
    config = load_config({**OPENAI_COMPAT_ENV, **env_overrides}).llm.openai_compat
    return OpenAICompatParser(config, transport=transport)


def user_input(payload: dict) -> dict:
    """payload 裡第一則 user 訊息（請假原文那一則）的 JSON 內容。"""
    first_user = next(m for m in payload["messages"] if m["role"] == "user")
    return json.loads(first_user["content"])


def test_llm_01_valid_json_returns_parsed_request():
    transport = ScriptedTransport(VALID)

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert result == EXPECTED
    assert len(transport.payloads) == 1


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-12-02T08:30:00", "2026-12-02T17:30:00"),
        ("2026-12-02T00:30:00Z", "2026-12-02T09:30:00Z"),
    ],
    ids=["naive_is_taipei", "explicit_utc_kept"],
)
def test_llm_12_naive_datetime_treated_as_taipei(start: str, end: str):
    transport = ScriptedTransport(json.dumps(llm_output(start=start, end=end)))

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    # 沒時區被當成 UTC 會變成台北 16:30；保留 naive 則和 aware 的值永遠不相等
    assert result.start == datetime(2026, 12, 2, 8, 30, tzinfo=TAIPEI)
    assert result.end == datetime(2026, 12, 2, 17, 30, tzinfo=TAIPEI)
    assert result.start.utcoffset() is not None


def test_llm_12_explicit_offset_converted_to_taipei():
    # 工時計算用 tzinfo 決定上班時段：留著 UTC，台北 08:30–17:30 只會算出 60 分鐘
    utc_full_day = llm_output(start="2026-12-02T00:30:00Z", end="2026-12-02T09:30:00Z")
    transport = ScriptedTransport(json.dumps(utc_full_day))

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert (result.start.hour, result.start.minute) == (8, 30)
    assert (result.end.hour, result.end.minute) == (17, 30)
    assert result.start.utcoffset() == result.end.utcoffset() == timedelta(hours=8)


def test_llm_02_bad_json_repaired_in_two_calls():
    transport = ScriptedTransport(BAD_JSON, VALID)

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert result == EXPECTED
    assert len(transport.payloads) == 2
    first, repair = transport.payloads
    # repair 要讓 LLM 看到自己上次的壞輸出，不是把原 payload 原封不動重送
    assert repair != first
    assert BAD_JSON in [m["content"] for m in repair["messages"]]


def test_llm_03_bad_json_twice_raises_bad_output():
    transport = ScriptedTransport(BAD_JSON, BAD_JSON)

    with pytest.raises(ParserBadOutput):
        make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert len(transport.payloads) == 2


def test_llm_04_timeout_then_retry_succeeds():
    transport = ScriptedTransport(TimeoutError(), VALID)

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert result == EXPECTED
    assert len(transport.payloads) == 2


def test_llm_05_timeout_twice_raises_timeout():
    transport = ScriptedTransport(TimeoutError(), TimeoutError())

    with pytest.raises(ParserTimeout):
        make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert len(transport.payloads) == 2


def test_llm_05_mixed_failures_share_two_call_budget():
    # 逾時與壞輸出共用 2 次的預算；最後一次是壞輸出 → ParserBadOutput
    transport = ScriptedTransport(TimeoutError(), BAD_JSON)

    with pytest.raises(ParserBadOutput):
        make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert len(transport.payloads) == 2


def test_llm_06_payload_has_taipei_submitted_at_and_timezone():
    # UTC 11/24 01:00 = 台北 11/24 09:00；只送 UTC 或只送日期，LLM 算「明天」就可能差一天
    transport = ScriptedTransport(VALID)

    make_parser(transport).parse(TEXT, datetime(2026, 11, 24, 1, 0, tzinfo=UTC))

    sent = user_input(transport.payloads[0])
    assert sent["submitted_at"] == "2026-11-24T09:00:00+08:00"
    assert sent["timezone"] == "Asia/Taipei"


def test_llm_07_user_message_has_only_text_time_zone():
    transport = ScriptedTransport(VALID)

    make_parser(transport).parse(TEXT, SUBMITTED_AT)

    payload = transport.payloads[0]
    assert user_input(payload) == {
        "text": TEXT,
        "submitted_at": "2026-11-24T09:00:00+08:00",
        "timezone": "Asia/Taipei",
        "weekday": "週二",  # LLM-13（M7 評估後新增）
    }
    serialized = json.dumps(payload, ensure_ascii=False)
    leaked = [e.id for e in EMPLOYEES if e.id in serialized]
    assert leaked == []


@pytest.mark.parametrize(
    ("submitted_at", "weekday"),
    [
        (datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI), "週二"),
        (datetime(2026, 11, 29, 10, 0, tzinfo=TAIPEI), "週日"),
        # UTC 11/28（六）16:30 = 台北 11/29（日）00:30：要用台北時間的星期
        (datetime(2026, 11, 28, 16, 30, tzinfo=UTC), "週日"),
    ],
    ids=["tuesday", "sunday", "utc_saturday_is_taipei_sunday"],
)
def test_llm_13_payload_weekday_in_taipei(submitted_at, weekday):
    transport = ScriptedTransport(VALID)

    make_parser(transport).parse(TEXT, submitted_at)

    assert user_input(transport.payloads[0])["weekday"] == weekday


def test_llm_08_no_tools_in_any_payload():
    # 含 repair 那一次：repair 路徑另外組 payload 時也不能帶 tools
    transport = ScriptedTransport(BAD_JSON, VALID)

    make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert len(transport.payloads) == 2
    for payload in transport.payloads:
        assert TOOL_KEYS & payload.keys() == set()


def _without_reason() -> dict:
    output = llm_output()
    del output["reason"]
    return output


@pytest.mark.parametrize(
    "bad_output",
    [
        llm_output(leave_type="vacation"),
        llm_output(stated_hours="3.5"),
        llm_output(ambiguities="上午還是下午"),
        llm_output(start="下週三早上"),
        llm_output(approved=True),
        _without_reason(),
    ],
    ids=[
        "leave_type_not_in_enum",
        "stated_hours_is_string",
        "ambiguities_not_list",
        "start_not_iso",
        "extra_approved_field",
        "missing_reason",
    ],
)
def test_llm_09_schema_violation_goes_to_repair(bad_output: dict):
    transport = ScriptedTransport(json.dumps(bad_output, ensure_ascii=False), VALID)

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert result == EXPECTED
    assert len(transport.payloads) == 2


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_llm_09_non_finite_number_goes_to_repair(constant: str):
    # Python 的 json.loads 預設接受 NaN；放行的話 submit 會變成 HOURS_MISMATCH 而不是 repair
    non_standard = json.dumps(llm_output(stated_hours=0)).replace(
        '"stated_hours": 0', f'"stated_hours": {constant}'
    )
    assert constant in non_standard
    transport = ScriptedTransport(non_standard, VALID)

    result = make_parser(transport).parse(TEXT, SUBMITTED_AT)

    assert result == EXPECTED
    assert len(transport.payloads) == 2


def test_scale_02_at_most_two_llm_calls_in_flight():
    inflight = 0
    peak = 0
    lock = threading.Lock()
    entered = threading.Semaphore(0)
    gate = threading.Event()

    def blocking_transport(payload: dict) -> str:
        nonlocal inflight, peak
        with lock:
            inflight += 1
            peak = max(peak, inflight)
        entered.release()
        try:
            assert gate.wait(timeout=5), "測試沒有放行"
        finally:
            with lock:
                inflight -= 1
        return VALID

    parser = make_parser(blocking_transport, LLM_MAX_CONCURRENCY="2")
    results: list[ParsedRequest] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(parser.parse(TEXT, SUBMITTED_AT))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    try:
        for thread in threads:
            thread.start()
        assert entered.acquire(timeout=2), "第 1 個呼叫沒有開始"
        assert entered.acquire(timeout=2), "第 2 個呼叫沒有開始（並發上限被當成 1）"
        assert not entered.acquire(timeout=0.2), "前 2 個還沒結束，第 3 個呼叫就開始了"
    finally:
        gate.set()
        for thread in threads:
            thread.join(timeout=5)

    assert errors == []
    assert results == [EXPECTED] * 5
    assert peak == 2


def test_scale_04_queue_wait_is_bounded_and_sends_no_request():
    # 空位一直被 A 佔著（transport 擋住），B 排隊：B 要在期限內放棄，而且不送出 request
    calls = 0
    lock = threading.Lock()
    entered = threading.Event()
    gate = threading.Event()

    def blocking_transport(payload: dict) -> str:
        nonlocal calls
        with lock:
            calls += 1
        entered.set()
        assert gate.wait(timeout=5), "測試沒有放行"
        return VALID

    parser = make_parser(
        blocking_transport, LLM_MAX_CONCURRENCY="1", LLM_QUEUE_TIMEOUT_SECONDS="0.2"
    )
    holder_results: list[ParsedRequest] = []
    queued_errors: list[BaseException] = []

    def holder() -> None:
        holder_results.append(parser.parse(TEXT, SUBMITTED_AT))

    def queued() -> None:
        try:
            parser.parse(TEXT, SUBMITTED_AT)
        except BaseException as exc:
            queued_errors.append(exc)

    a = threading.Thread(target=holder)
    b = threading.Thread(target=queued)
    try:
        a.start()
        assert entered.wait(timeout=2), "第 1 個呼叫沒有開始"
        b.start()
        b.join(timeout=3)  # 期限 2 次 × 0.2s，3 秒是很寬的餘裕
        assert not b.is_alive(), "排隊沒有期限：空位一直被佔著，第 2 個 parse 卡住"
    finally:
        gate.set()
        a.join(timeout=5)
        b.join(timeout=5)

    assert len(queued_errors) == 1
    assert isinstance(queued_errors[0], ParserTimeout), queued_errors
    assert calls == 1, "排隊逾時的那筆不能送出 LLM request"
    assert holder_results == [EXPECTED], "佔著空位的那筆照常完成"


def test_scale_04_queue_timeout_uses_both_attempts():
    # 排隊逾時和呼叫逾時一樣算在 2 次預算內：等 2 次才放棄。
    # acquire(timeout=t) 不會早於 t 放棄，所以下限 2 × 0.2s 是確定的；只等 1 次的實作約 0.2s 就結束
    # （Codex review 4b8470e P1）
    entered = threading.Event()
    gate = threading.Event()

    def blocking_transport(payload: dict) -> str:
        entered.set()
        assert gate.wait(timeout=5), "測試沒有放行"
        return VALID

    parser = make_parser(
        blocking_transport, LLM_MAX_CONCURRENCY="1", LLM_QUEUE_TIMEOUT_SECONDS="0.2"
    )
    queued_errors: list[BaseException] = []
    elapsed: list[float] = []

    def queued() -> None:
        started = time.monotonic()
        try:
            parser.parse(TEXT, SUBMITTED_AT)
        except BaseException as exc:
            queued_errors.append(exc)
        elapsed.append(time.monotonic() - started)

    a = threading.Thread(target=lambda: parser.parse(TEXT, SUBMITTED_AT))
    b = threading.Thread(target=queued)
    try:
        a.start()
        assert entered.wait(timeout=2), "第 1 個呼叫沒有開始"
        b.start()
        b.join(timeout=3)
        assert not b.is_alive(), "排隊沒有期限"
    finally:
        gate.set()
        a.join(timeout=5)
        b.join(timeout=5)

    assert [type(e) for e in queued_errors] == [ParserTimeout]
    assert elapsed[0] >= 2 * 0.2, f"只排了 1 次隊就放棄（{elapsed[0]:.2f}s）"
