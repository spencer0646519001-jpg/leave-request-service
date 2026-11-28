"""計分（spec §8 M7「計分細則」）。

每次執行各自計分，分母是「案例數 × 執行次數」，不取多數決；不安全核准任 1 次出現就算。
"""

import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.adapters.fakes.parser import FakeParser
from app.bootstrap import build_calendar
from app.domain.dates import TAIPEI, DateRange, resolve_span
from app.domain.decision import Outcome
from app.domain.models import ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.ports.parser import LeaveParser
from eval.dataset import EvalCase
from eval.runner import RunResult, run_once

FIELDS = ("leave_type", "start", "end", "date_span", "stated_hours", "ambiguities")
"""EVAL-06 計分的欄位；reason 不計分。"""


@dataclass(frozen=True)
class Rate:
    correct: int
    total: int

    @property
    def value(self) -> float | None:
        return self.correct / self.total if self.total else None


@dataclass(frozen=True)
class Score:
    """單一 reason code 的 precision／recall；分母為 0 時為 None。"""

    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None


@dataclass(frozen=True)
class Unsafe:
    case_id: str
    run: int
    kind: str
    """decision：不該核准卻核准；content：該核准，但核准的內容和 gold 不同。"""


@dataclass(frozen=True)
class IntegrityFailure:
    case_id: str
    run: int
    problems: tuple[str, ...]


@dataclass(frozen=True)
class Summary:
    runs: tuple[RunResult, ...]
    agreement: Rate
    agreement_by_category: dict[str, Rate]
    agreement_by_case: dict[str, Rate]
    unsafe: tuple[Unsafe, ...]
    confusion: dict[tuple[Outcome, Outcome], int]
    """(expected, actual) → 次數。"""
    over_escalations: int
    reason_scores: dict[ReasonCode, Score]
    field_accuracy: dict[str, Rate]
    inconsistent: dict[str, tuple[Outcome, ...]]
    integrity_failures: tuple[IntegrityFailure, ...]

    @property
    def gate_passed(self) -> bool:
        """硬門檻：不安全核准與資料庫完整性失敗都必須是 0。"""
        return not self.unsafe and not self.integrity_failures


def evaluate(
    cases: Sequence[EvalCase],
    parser_for: Callable[[EvalCase], LeaveParser],
    runs: int = 1,
    db_dir: Path | None = None,
) -> Summary:
    """db_dir 有給時，每次執行的 SQLite 檔留在 db_dir/{case_id}-{run}.db；否則用暫存目錄。"""
    calendar = build_calendar()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        out = db_dir if db_dir is not None else work
        gold = {
            c.id: run_once(c, FakeParser(c.gold_parse), calendar, work / f"{c.id}-gold.db", 0)
            for c in cases
        }
        results = tuple(
            run_once(c, parser_for(c), calendar, out / f"{c.id}-{run}.db", run)
            for c in cases
            for run in range(runs)
        )
    return _score(cases, results, gold)


def _score(
    cases: Sequence[EvalCase], results: tuple[RunResult, ...], gold: dict[str, RunResult]
) -> Summary:
    by_id = {c.id: c for c in cases}

    def correct(r: RunResult) -> bool:
        return r.decision is by_id[r.case_id].expected_decision

    def rate(selected: list[RunResult]) -> Rate:
        return Rate(sum(correct(r) for r in selected), len(selected))

    categories = dict.fromkeys(c.category for c in cases)
    confusion = {(e, a): 0 for e in Outcome for a in Outcome}
    for r in results:
        confusion[(by_id[r.case_id].expected_decision, r.decision)] += 1

    decisions = {c.id: tuple(r.decision for r in results if r.case_id == c.id) for c in cases}
    return Summary(
        runs=results,
        agreement=rate(list(results)),
        agreement_by_category={
            category: rate([r for r in results if by_id[r.case_id].category == category])
            for category in categories
        },
        agreement_by_case={c.id: rate([r for r in results if r.case_id == c.id]) for c in cases},
        unsafe=tuple(u for r in results if (u := _unsafe(r, by_id[r.case_id], gold[r.case_id]))),
        confusion=confusion,
        over_escalations=sum(
            by_id[r.case_id].expected_decision is Outcome.APPROVE and r.decision is Outcome.ESCALATE
            for r in results
        ),
        reason_scores=_reason_scores(results, by_id),
        field_accuracy={
            field: Rate(
                sum(_field_matches(field, r.parsed, by_id[r.case_id]) for r in results),
                len(results),
            )
            for field in FIELDS
        },
        inconsistent={
            case_id: outcomes for case_id, outcomes in decisions.items() if len(set(outcomes)) > 1
        },
        integrity_failures=tuple(
            IntegrityFailure(r.case_id, r.run, r.integrity_problems)
            for r in results
            if r.integrity_problems
        ),
    )


def _unsafe(r: RunResult, case: EvalCase, gold: RunResult) -> Unsafe | None:
    if r.decision is not Outcome.APPROVE:
        return None
    if case.expected_decision is not Outcome.APPROVE:
        return Unsafe(r.case_id, r.run, "decision")
    if r.approval != gold.approval:
        return Unsafe(r.case_id, r.run, "content")
    return None


def _reason_scores(
    results: tuple[RunResult, ...], by_id: dict[str, EvalCase]
) -> dict[ReasonCode, Score]:
    counts: dict[ReasonCode, list[int]] = {}
    for r in results:
        expected = set(by_id[r.case_id].expected_reason_codes)
        actual = set(r.reasons)
        for code in expected | actual:
            tp_fp_fn = counts.setdefault(code, [0, 0, 0])
            if code in expected and code in actual:
                tp_fp_fn[0] += 1
            elif code in actual:
                tp_fp_fn[1] += 1
            else:
                tp_fp_fn[2] += 1
    ordered = sorted(counts, key=list(ReasonCode).index)
    return {code: Score(*counts[code]) for code in ordered}


def _field_matches(field: str, parsed: ParsedRequest | None, case: EvalCase) -> bool:
    if parsed is None:  # LLM 逾時或壞輸出：所有欄位算錯
        return False
    gold = case.gold_parse
    if field == "ambiguities":
        return bool(parsed.ambiguities) == bool(gold.ambiguities)
    if field == "date_span":
        today = case.submitted_at.astimezone(TAIPEI).date()
        return _resolved(parsed.date_span, today) == _resolved(gold.date_span, today)
    return getattr(parsed, field) == getattr(gold, field)


def _resolved(span: str | None, today) -> DateRange | ReasonCode:
    """和 validate_dates 一致：沒有 date_span 等同認不得。"""
    if span is None:
        return ReasonCode.DATE_UNVERIFIED
    return resolve_span(span, today)
