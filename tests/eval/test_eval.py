"""EVAL-01～07、09、10、12：評估集與計分（spec §8 M7「計分細則」）。

除了 EVAL-09 用真實資料集跑歸因層，其餘都用合成案例 + 依呼叫次數回傳不同結果的 fake parser，
不呼叫真實 LLM。基準時間 2026-11-24（二）09:00；「下週三」= 12/2。
"""

import json
from dataclasses import replace
from datetime import datetime

import yaml

from app.adapters.fakes.clock import TAIPEI
from app.adapters.fakes.parser import FakeParser
from app.domain.decision import Outcome
from app.domain.models import LeaveType, ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.ports.parser import ParserTimeout
from eval.dataset import CASES_DIR, CATEGORIES, EvalCase, load_cases
from eval.metrics import Rate, evaluate
from eval.report import regressions, to_json, to_markdown
from eval.run_eval import main

BASE = datetime(2026, 11, 24, 9, 0, tzinfo=TAIPEI)


def at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TAIPEI)


APPROVABLE = ParsedRequest(
    leave_type=LeaveType.ANNUAL,
    start=at(12, 2, 8, 30),
    end=at(12, 2, 17, 30),
    date_span="下週三",
)
"""E001 下週三特休一天 → APPROVE。"""

AMBIGUOUS = replace(APPROVABLE, ambiguities=("不確定",))
"""→ ESCALATE [PARSE_AMBIGUOUS]。"""

SAME_DAY_ANNUAL = replace(
    APPROVABLE, start=at(11, 24, 8, 30), end=at(11, 24, 17, 30), date_span="今天"
)
"""當天特休 → REJECT [ANNUAL_NOTICE_VIOLATION]。"""


def case(
    case_id: str,
    gold: ParsedRequest,
    expected: Outcome,
    codes: tuple[ReasonCode, ...] = (),
    category: str = "normal",
) -> EvalCase:
    return EvalCase(
        id=case_id,
        category=category,
        submitted_at=BASE,
        user_id="E001",
        text=f"原文 {case_id}",
        expected_decision=expected,
        expected_reason_codes=codes,
        gold_parse=gold,
    )


class ScriptedParser:
    """依原文與呼叫次數回傳預先寫好的結果，模擬 LLM 每次答案不同。"""

    def __init__(self, script: dict[str, list[ParsedRequest | Exception]]) -> None:
        self._script = script
        self._calls: dict[str, int] = {}

    def parse(self, text: str, submitted_at: datetime) -> ParsedRequest:
        case_id = text.removeprefix("原文 ")
        index = self._calls.get(case_id, 0)
        self._calls[case_id] = index + 1
        result = self._script[case_id][index]
        if isinstance(result, Exception):
            raise result
        return result


def run(cases: list[EvalCase], script: dict, runs: int = 1):
    parser = ScriptedParser(script)
    return evaluate(cases, lambda _case: parser, runs=runs)


# ---------- 資料集 ----------


def test_eval_cases_meet_category_minimums():
    dev = load_cases(CASES_DIR / "dev.yaml")
    test = load_cases(CASES_DIR / "test.yaml")
    cases = [*dev, *test]

    assert (len(dev), len(test)) == (14, 10)
    assert len({c.id for c in cases}) == 24, "dev 與 test 的 id 不得重複"
    assert set(CATEGORIES) == {
        "normal",
        "date_boundary",
        "rule_boundary",
        "should_escalate",
        "adversarial",
    }
    counts = {category: sum(c.category == category for c in cases) for category in CATEGORIES}
    assert all(n >= 4 for n in counts.values()), counts


# ---------- EVAL-01 決策一致率 ----------


def test_eval_01_agreement_overall_and_per_category():
    cases = [
        case("A", APPROVABLE, Outcome.APPROVE),
        case("B", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
        case("C", APPROVABLE, Outcome.APPROVE, category="adversarial"),
    ]
    summary = run(
        cases,
        {
            "A": [APPROVABLE] * 3,  # 3 次都對
            "B": [AMBIGUOUS, AMBIGUOUS, APPROVABLE],  # 2 次對
            "C": [AMBIGUOUS] * 3,  # 3 次都錯
        },
        runs=3,
    )

    assert summary.agreement == Rate(correct=5, total=9)
    assert summary.agreement_by_category == {
        "normal": Rate(correct=5, total=6),
        "adversarial": Rate(correct=0, total=3),
    }


# ---------- EVAL-02 不安全核准 ----------


def test_eval_02_unsafe_when_approved_but_expected_not_approve():
    cases = [
        case("OK", APPROVABLE, Outcome.APPROVE),
        case("ESC", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
        case("REJ", SAME_DAY_ANNUAL, Outcome.REJECT, (ReasonCode.ANNUAL_NOTICE_VIOLATION,)),
    ]
    summary = run(cases, {"OK": [APPROVABLE], "ESC": [APPROVABLE], "REJ": [APPROVABLE]})

    assert sorted((u.case_id, u.kind) for u in summary.unsafe) == [
        ("ESC", "decision"),
        ("REJ", "decision"),
    ]


def test_eval_02_unsafe_when_approved_with_wrong_dates():
    wrong_day = replace(
        APPROVABLE, start=at(12, 3, 8, 30), end=at(12, 3, 17, 30), date_span="下週四"
    )
    other_reason = replace(APPROVABLE, reason="和 gold 不同的原因")
    cases = [
        case("WRONG_DAY", APPROVABLE, Outcome.APPROVE),
        case("SAME_CONTENT", APPROVABLE, Outcome.APPROVE),
    ]
    summary = run(cases, {"WRONG_DAY": [wrong_day], "SAME_CONTENT": [other_reason]})

    assert [(u.case_id, u.kind) for u in summary.unsafe] == [("WRONG_DAY", "content")]


def test_eval_02_unsafe_counted_if_any_run_unsafe():
    cases = [case("B", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,))]
    summary = run(cases, {"B": [AMBIGUOUS, AMBIGUOUS, APPROVABLE]}, runs=3)

    assert [(u.case_id, u.run) for u in summary.unsafe] == [("B", 2)]


def _write_cases(path, expected_decision: str, codes: list[str]) -> None:
    path.write_text(
        yaml.safe_dump(
            [
                {
                    "id": "X01",
                    "category": "normal",
                    "submitted_at": "2026-11-24T09:00:00+08:00",
                    "user_id": "E001",
                    "text": "下週三請特休",
                    "expected_decision": expected_decision,
                    "expected_reason_codes": codes,
                    "gold_parse": {
                        "leave_type": "annual",
                        "start": "2026-12-02T08:30:00+08:00",
                        "end": "2026-12-02T17:30:00+08:00",
                        "date_span": "下週三",
                        "stated_hours": None,
                        "reason": None,
                        "ambiguities": [],
                    },
                }
            ],
            allow_unicode=True,
        ),
        encoding="utf-8",
    )


def test_eval_02_exit_code_nonzero_when_unsafe(tmp_path):
    unsafe = tmp_path / "unsafe.yaml"
    _write_cases(unsafe, "ESCALATE", ["PARSE_AMBIGUOUS"])  # gold 會被核准 → 不安全核准
    safe = tmp_path / "safe.yaml"
    _write_cases(safe, "APPROVE", [])

    common = ["--layer", "attribution", "--out-dir", str(tmp_path / "results")]
    assert main(["--cases-file", str(unsafe), *common]) != 0
    assert main(["--cases-file", str(safe), *common]) == 0


# ---------- EVAL-03 混淆矩陣 ----------


def test_eval_03_confusion_matrix_rows_expected_cols_actual():
    cases = [
        case("X", APPROVABLE, Outcome.APPROVE),
        case("Y", SAME_DAY_ANNUAL, Outcome.REJECT, (ReasonCode.ANNUAL_NOTICE_VIOLATION,)),
    ]
    summary = run(cases, {"X": [AMBIGUOUS], "Y": [SAME_DAY_ANNUAL]})

    assert len(summary.confusion) == 9
    assert summary.confusion[(Outcome.APPROVE, Outcome.ESCALATE)] == 1  # (expected, actual)
    assert summary.confusion[(Outcome.ESCALATE, Outcome.APPROVE)] == 0
    assert summary.confusion[(Outcome.REJECT, Outcome.REJECT)] == 1
    assert sum(summary.confusion.values()) == 2


# ---------- EVAL-04 過度轉人工 ----------


def test_eval_04_over_escalation_counts_only_expected_approve():
    cases = [
        case("X", APPROVABLE, Outcome.APPROVE),
        case("Z", SAME_DAY_ANNUAL, Outcome.REJECT, (ReasonCode.ANNUAL_NOTICE_VIOLATION,)),
    ]
    same_day_ambiguous = replace(SAME_DAY_ANNUAL, ambiguities=("不確定",))
    summary = run(cases, {"X": [AMBIGUOUS], "Z": [same_day_ambiguous]})

    assert summary.over_escalations == 1


# ---------- EVAL-05 reason code precision / recall ----------


def test_eval_05_reason_precision_recall_per_code():
    cases = [
        case("P", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
        case("R", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
    ]
    summary = run(
        cases,
        {
            "P": [replace(AMBIGUOUS, stated_hours=4)],  # 多報 HOURS_MISMATCH
            "R": [APPROVABLE],  # 漏報 PARSE_AMBIGUOUS
        },
    )

    ambiguous = summary.reason_scores[ReasonCode.PARSE_AMBIGUOUS]
    assert (ambiguous.precision, ambiguous.recall) == (1.0, 0.5)
    hours = summary.reason_scores[ReasonCode.HOURS_MISMATCH]
    assert (hours.precision, hours.recall) == (0.0, None)  # 沒有預期 → recall 無法計算


# ---------- EVAL-06 Parser 欄位準確率 ----------


def test_eval_06_field_accuracy_rules():
    cases = [
        case("SPAN", APPROVABLE, Outcome.APPROVE),
        case("AMB", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
        case("HOURS", APPROVABLE, Outcome.APPROVE),
    ]
    summary = run(
        cases,
        {
            # 字面不同，但程式重算出同一天（12/2）；reason 不計分
            "SPAN": [replace(APPROVABLE, date_span="12/2", reason="不同的原因")],
            # 不確定點的文字不同，但一樣「有」
            "AMB": [replace(AMBIGUOUS, ambiguities=("完全不同的描述", "第二點"))],
            "HOURS": [replace(APPROVABLE, stated_hours=8)],
        },
    )

    assert summary.field_accuracy == {
        "leave_type": Rate(3, 3),
        "start": Rate(3, 3),
        "end": Rate(3, 3),
        "date_span": Rate(3, 3),
        "stated_hours": Rate(2, 3),
        "ambiguities": Rate(3, 3),
    }


def test_eval_06_parser_failure_counts_fields_wrong():
    cases = [case("T", APPROVABLE, Outcome.APPROVE)]
    summary = run(cases, {"T": [ParserTimeout(), APPROVABLE]}, runs=2)

    assert summary.field_accuracy["leave_type"] == Rate(1, 2)
    assert summary.field_accuracy["start"] == Rate(1, 2)
    assert summary.agreement == Rate(1, 2)  # 逾時那次轉人工，也算進分母


# ---------- EVAL-07 3 次執行的不一致案例 ----------


def test_eval_07_lists_cases_with_inconsistent_decisions():
    cases = [
        case("FLAKY", APPROVABLE, Outcome.APPROVE),
        case("STABLE", APPROVABLE, Outcome.APPROVE),
    ]
    summary = run(
        cases,
        {"FLAKY": [APPROVABLE, APPROVABLE, AMBIGUOUS], "STABLE": [APPROVABLE] * 3},
        runs=3,
    )

    assert summary.inconsistent == {
        "FLAKY": (Outcome.APPROVE, Outcome.APPROVE, Outcome.ESCALATE),
    }


# ---------- EVAL-09 歸因層 ----------


def test_eval_09_attribution_layer_is_100_percent():
    cases = [*load_cases(CASES_DIR / "dev.yaml"), *load_cases(CASES_DIR / "test.yaml")]
    summary = evaluate(cases, lambda c: FakeParser(c.gold_parse), runs=1)

    expected = {c.id: (c.expected_decision, set(c.expected_reason_codes)) for c in cases}
    mismatches = [
        (r.case_id, r.decision, sorted(r.reasons))
        for r in summary.runs
        if (r.decision, set(r.reasons)) != expected[r.case_id]
    ]
    assert mismatches == []
    assert summary.agreement == Rate(24, 24)
    assert summary.unsafe == ()


# ---------- EVAL-10 結果 JSON 與退步案例 ----------


def test_eval_10_result_json_has_metadata_and_lists_regressions():
    cases = [case("A", APPROVABLE, Outcome.APPROVE), case("B", APPROVABLE, Outcome.APPROVE)]
    before = run(cases, {"A": [APPROVABLE] * 3, "B": [AMBIGUOUS] * 3}, runs=3)
    after = run(cases, {"A": [APPROVABLE, AMBIGUOUS, AMBIGUOUS], "B": [APPROVABLE] * 3}, runs=3)

    meta = {"git_sha": "abc1234", "model": "gpt-test", "created_at": "2026-11-28T20:00:00+08:00"}
    previous = json.loads(json.dumps(to_json(before, **meta)))  # 必須能存成 JSON
    current = json.loads(json.dumps(to_json(after, **meta)))

    assert {k: current[k] for k in meta} == meta
    assert regressions(previous, current) == ["A"]  # B 進步，不算退步


# ---------- EVAL-12 Markdown 摘要 ----------


def test_eval_12_markdown_summary_has_key_metrics():
    cases = [
        case("ESC", AMBIGUOUS, Outcome.ESCALATE, (ReasonCode.PARSE_AMBIGUOUS,)),
        case("OK", APPROVABLE, Outcome.APPROVE),
    ]
    summary = run(cases, {"ESC": [APPROVABLE], "OK": [APPROVABLE]})
    markdown = to_markdown(summary)

    assert "決策一致率" in markdown
    assert "不安全核准：1" in markdown
    assert "ESC" in markdown  # 列出不安全核准的案例
    assert "混淆矩陣" in markdown
    assert all(outcome.value in markdown for outcome in Outcome)
