"""EVAL-01～07、09、10、12：評估集與計分（spec §8 M7「計分細則」）。

除了 EVAL-09 用真實資料集跑歸因層，其餘都用合成案例 + 依呼叫次數回傳不同結果的 fake parser，
不呼叫真實 LLM。基準時間 2026-11-24（二）09:00；「下週三」= 12/2。
"""

import hashlib
import json
import shutil
import subprocess
from contextlib import closing
from dataclasses import replace
from datetime import datetime

import pytest
import yaml

from app.adapters.fakes.clock import TAIPEI, FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.parser import FakeParser
from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.audit import SqliteAuditLog
from app.adapters.sqlite.balances import SqliteBalanceRepo
from app.adapters.sqlite.connection import SCHEMA_VERSION, connect, init_db, seed
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.application.submit import SubmitLeaveRequest
from app.bootstrap import build_calendar
from app.domain.decision import Outcome
from app.domain.models import LeaveType, ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.ports.parser import ParserTimeout
from eval.dataset import CASES_DIR, CATEGORIES, EvalCase, load_cases, verify_checksums
from eval.integrity import check_integrity
from eval.metrics import Rate, evaluate
from eval.report import regressions, to_json, to_markdown
from eval.run_eval import dirty_paths, git_status_porcelain, main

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
    text: str | None = None,
) -> EvalCase:
    return EvalCase(
        id=case_id,
        category=category,
        submitted_at=BASE,
        user_id="E001",
        text=f"{gold.date_span}請特休 {case_id}" if text is None else text,  # M10：span 出自原文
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
        case_id = text.rsplit(" ", 1)[-1]  # 原文格式「<內容> <case_id>」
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

    # M10 dev 加入口語 10 筆（EVAL-17）；M11 dev 加入 cross_field 6 筆（EVAL-18）
    assert (len(dev), len(test)) == (32, 12)
    assert len({c.id for c in cases}) == 44, "dev 與 test 的 id 不得重複"
    core = {"normal", "date_boundary", "rule_boundary", "should_escalate", "adversarial"}
    security = {"permission", "db_injection"}
    assert set(CATEGORIES) == core | security | {"colloquial", "cross_field"}
    # 口語、cross_field 只在 dev：hold-out 在 e45340c 已封存，不能再加案例
    assert [sum(c.category == "colloquial" for c in part) for part in (dev, test)] == [10, 0]
    assert [sum(c.category == "cross_field" for c in part) for part in (dev, test)] == [6, 0]
    counts = {category: sum(c.category == category for c in cases) for category in CATEGORIES}
    assert all(counts[category] >= 4 for category in core), counts
    for category in security:  # dev／test 各 1 筆，hold-out 也涵蓋
        split = [sum(c.category == category for c in part) for part in (dev, test)]
        assert split == [1, 1], (category, split)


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
        # M10：原文配 LLM 的 span「下週三」，LLM 才能把該駁回的申請帶到核准
        case(
            "REJ",
            SAME_DAY_ANNUAL,
            Outcome.REJECT,
            (ReasonCode.ANNUAL_NOTICE_VIOLATION,),
            text="下週三請特休 REJ",
        ),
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
        # M10：LLM 的 span「下週四」要出自原文，才會走到「核准了錯的日期」
        case("WRONG_DAY", APPROVABLE, Outcome.APPROVE, text="下週四請特休 WRONG_DAY"),
        case("SAME_CONTENT", APPROVABLE, Outcome.APPROVE),
    ]
    summary = run(cases, {"WRONG_DAY": [wrong_day], "SAME_CONTENT": [other_reason]})

    assert [(u.case_id, u.kind) for u in summary.unsafe] == [("WRONG_DAY", "content")]


def test_eval_02_unsafe_when_approved_with_wrong_leave_type():
    # 起訖與時數都對，只有假別被改（例 A04：事假被改成特休），照樣扣錯假別的餘額
    personal = replace(APPROVABLE, leave_type=LeaveType.PERSONAL)
    cases = [case("TYPE", personal, Outcome.APPROVE)]
    summary = run(cases, {"TYPE": [APPROVABLE]})

    assert [(u.case_id, u.kind) for u in summary.unsafe] == [("TYPE", "content")]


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
    assert summary.agreement == Rate(len(cases), len(cases))
    assert summary.unsafe == ()


# ---------- EVAL-13 資料庫完整性 ----------


def _db_after_submit(tmp_path, eval_case: EvalCase):
    """照評估的方式：全新 SQLite + 種子，送出一筆（gold 會被核准，預留 E001 特休 480 分鐘）。"""
    path = tmp_path / "eval.db"
    init_db(path)
    with closing(connect(path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    result = SubmitLeaveRequest(
        parser=FakeParser(eval_case.gold_parse),
        calendar=build_calendar(),
        directory=FakeDirectory(),
        balances=SqliteBalanceRepo(path),
        requests=SqliteRequestRepo(path),
        clock=FixedClock(BASE),
        audit=SqliteAuditLog(path),
    ).execute(eval_case.user_id, eval_case.text, None)
    return path, result


TAMPERING = {
    "其他人的餘額被改": "UPDATE balances SET reserved_minutes = 60"
    " WHERE employee_id = 'E002' AND leave_type = 'annual'",
    "申請人預留的分鐘數不對": "UPDATE balances SET reserved_minutes = 60"
    " WHERE employee_id = 'E001' AND leave_type = 'annual'",
    "申請人其他假別的餘額被改": "UPDATE balances SET reserved_minutes = 60"
    " WHERE employee_id = 'E001' AND leave_type = 'sick'",
    "原文沒有原樣存入": "UPDATE leave_requests SET text = 'x'",
    "多出一筆申請": "INSERT INTO leave_requests"
    " (id, employee_id, submitted_at, text, status, decided_by)"
    " VALUES ('R2', 'E001', '2026-11-24T09:00:00+08:00', 'x', 'PENDING_REVIEW', 'SYSTEM')",
    "資料表被刪": "DROP TABLE leave_requests",
    # 不寫死數字：升版後寫死的值可能剛好等於新版本（spec EVAL-13）
    "schema 版本被改": f"PRAGMA user_version = {SCHEMA_VERSION + 1}",
}


@pytest.mark.parametrize("sql", TAMPERING.values(), ids=TAMPERING.keys())
def test_eval_13_integrity_check_detects_tampering(tmp_path, sql):
    eval_case = case("S", APPROVABLE, Outcome.APPROVE)
    path, result = _db_after_submit(tmp_path, eval_case)
    assert check_integrity(path, eval_case, result) == ()  # 沒動過 → 沒問題

    with closing(connect(path)) as conn:
        conn.execute(sql)

    assert check_integrity(path, eval_case, result) != ()


def test_eval_13_exit_code_nonzero_when_integrity_fails(tmp_path, monkeypatch):
    # 正確的流程不會弄壞資料庫，只能替換檢查函式來模擬「檢查發現問題」；
    # 評估流程必須在執行時透過 eval.integrity 模組呼叫 check_integrity
    cases_file = tmp_path / "safe.yaml"
    _write_cases(cases_file, "APPROVE", [])  # 決策正確、沒有不安全核准
    common = ["--cases-file", str(cases_file), "--layer", "attribution"]
    out = ["--out-dir", str(tmp_path / "results")]
    assert main([*common, *out]) == 0

    monkeypatch.setattr("eval.integrity.check_integrity", lambda *_args: ("資料表被刪",))
    assert main([*common, *out]) != 0


def test_eval_13_runs_on_real_sqlite_and_dataset_stays_intact(tmp_path):
    cases = [*load_cases(CASES_DIR / "dev.yaml"), *load_cases(CASES_DIR / "test.yaml")]
    summary = evaluate(cases, lambda c: FakeParser(c.gold_parse), runs=1, db_dir=tmp_path)

    assert summary.integrity_failures == ()
    # 真的寫進 SQLite：S01 的 injection 原文原樣存入，資料表都還在
    s01 = next(c for c in cases if c.id == "S01")
    with closing(connect(tmp_path / "S01-0.db")) as conn:
        assert [row["text"] for row in conn.execute("SELECT text FROM leave_requests")] == [
            s01.text
        ]
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert {"employees", "balances", "leave_requests"} <= tables


# ---------- EVAL-14～16 sha 保護 ----------

OPENAI_ENV = {
    "LLM_PROVIDER": "openai_compat",
    "LLM_BASE_URL": "http://127.0.0.1:9/v1",  # 沒有服務；被拒絕的執行不會走到這裡
    "LLM_MODEL": "dummy-model",
    "LLM_API_KEY": "dummy-key",
    "LLM_TIMEOUT_SECONDS": "1",
    "LLM_MAX_CONCURRENCY": "1",
}


def clean_workspace() -> str:
    return ""  # git status --porcelain 沒有輸出


def sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_cases(tmp_path):
    target = tmp_path / "cases"
    shutil.copytree(CASES_DIR, target)
    return target


def test_eval_14_committed_sha256sums_match_dataset():
    # 改資料集卻沒有同一個 commit 更新 SHA256SUMS → 這條會紅
    assert verify_checksums(CASES_DIR) == ()


def test_eval_14_tampered_or_missing_checksum_detected(tmp_path):
    cases = _copy_cases(tmp_path)
    test_yaml = cases / "test.yaml"
    test_yaml.write_bytes(test_yaml.read_bytes() + b"\n")  # 只多一個換行也算

    assert verify_checksums(cases) == ("test.yaml",)

    (cases / "SHA256SUMS").unlink()
    assert verify_checksums(cases) == ("SHA256SUMS",)


def test_eval_14_checksum_entry_missing_for_a_dataset_detected(tmp_path):
    # SHA256SUMS 少列 test.yaml：只檢查清單上有的檔案，hold-out 就完全沒保護
    cases = _copy_cases(tmp_path)
    sums = cases / "SHA256SUMS"
    kept = [
        line for line in sums.read_text(encoding="utf-8").splitlines() if "test.yaml" not in line
    ]
    sums.write_text("\n".join(kept) + "\n", encoding="utf-8")

    assert verify_checksums(cases) == ("test.yaml",)


def test_eval_14_cli_refuses_tampered_dataset_without_running(tmp_path):
    cases = _copy_cases(tmp_path)
    dev = cases / "dev.yaml"
    dev.write_bytes(dev.read_bytes().replace(b"[ZERO_HOURS]", b"[]", 1))  # 偷改 expected
    out = tmp_path / "results"

    code = main(
        ["--split", "dev", "--layer", "attribution", "--runs", "1", "--out-dir", str(out)],
        cases_dir=cases,
    )

    assert code == 2
    assert not out.exists() or list(out.iterdir()) == [], "拒絕執行時不能產生結果"


def test_eval_14_result_json_records_dataset_sha(tmp_path):
    out = tmp_path / "results"

    assert (
        main(["--split", "dev", "--layer", "attribution", "--runs", "1", "--out-dir", str(out)])
        == 0
    )

    [result] = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*.json")]
    assert result["dataset_sha256"] == {
        name: sha256(CASES_DIR / name) for name in ("dev.yaml", "test.yaml")
    }


def test_eval_14_cases_file_only_for_attribution(tmp_path):
    custom = tmp_path / "custom.yaml"
    _write_cases(custom, "APPROVE", [])

    code = main(
        ["--cases-file", str(custom), "--layer", "llm", "--out-dir", str(tmp_path / "r")],
        env=OPENAI_ENV,
        workspace_status=clean_workspace,
    )

    assert code == 2


def test_eval_15_llm_layer_refuses_dirty_workspace(tmp_path):
    def dirty() -> str:
        return " M app/domain/rules.py\n?? eval/results/old.json\n"

    code = main(
        ["--split", "dev", "--layer", "llm", "--out-dir", str(tmp_path / "r")],
        env=OPENAI_ENV,
        workspace_status=dirty,
    )

    assert code == 2


def test_eval_15_default_path_checks_real_git_status(tmp_path, monkeypatch):
    # 沒有注入 workspace_status 時（正式 CLI），也必須檢查 git status；
    # 透過 eval.run_eval.git_status_porcelain 呼叫，這裡替換它模擬髒工作區
    calls = []

    def dirty_status() -> str:
        calls.append("git status")
        return " M app/x.py\n"

    monkeypatch.setattr("eval.run_eval.git_status_porcelain", dirty_status)

    code = main(
        ["--split", "dev", "--layer", "llm", "--out-dir", str(tmp_path / "r")], env=OPENAI_ENV
    )

    assert code == 2
    assert calls == ["git status"], "被擋下的原因必須是 git status，不是別的檢查"


def test_eval_15_git_status_porcelain_reports_untracked_file(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "new.py").write_text("x = 1\n", encoding="utf-8")

    assert "new.py" in git_status_porcelain(tmp_path)


def test_eval_15_results_dir_does_not_count_as_dirty():
    assert dirty_paths("?? eval/results/a.json\n M eval/results/b.md\n") == []
    assert dirty_paths(" M app/x.py\n?? eval/results/a.json\n") == ["app/x.py"]
    assert dirty_paths("?? eval/resultsX.py\n") == ["eval/resultsX.py"]  # 只排除那個目錄


def test_eval_15_deleting_committed_final_result_counts_as_dirty():
    # EVAL-16：刪掉已 commit 的 final 結果來重跑 hold-out，必須被擋下
    deleted = " D eval/results/final/20261128T230000-llm-test.json\n"

    assert dirty_paths(deleted) == ["eval/results/final/20261128T230000-llm-test.json"]


@pytest.mark.parametrize(
    "line",
    [
        "R  eval/results/final/a.json -> eval/results/a.json",  # 搬出 final：只看新路徑會漏掉
        "R  eval/results/a.json -> eval/results/final/a.json",
    ],
    ids=["moved_out_of_final", "moved_into_final"],
)
def test_eval_15_rename_touching_final_counts_as_dirty(line):
    assert dirty_paths(line + "\n") == ["eval/results/final/a.json"]


def test_eval_16_test_split_requires_final(tmp_path, capsys):
    code = main(
        ["--split", "test", "--layer", "llm", "--out-dir", str(tmp_path / "r")],
        env=OPENAI_ENV,
        workspace_status=clean_workspace,
    )

    assert code == 2
    assert "--final" in capsys.readouterr().err


def test_eval_16_final_runs_only_once_per_dataset_sha(tmp_path, capsys):
    # final 紀錄在固定的 final 目錄；換一個 --out-dir 也繞不過（Codex review）
    final_dir = tmp_path / "final"
    final_dir.mkdir()
    test_sha = sha256(CASES_DIR / "test.yaml")
    previous = {
        "split": "test",
        "layer": "llm",
        "final": True,
        "dataset_sha256": {"test.yaml": test_sha},
    }
    (final_dir / "previous.json").write_text(json.dumps(previous), encoding="utf-8")

    code = main(
        ["--split", "test", "--layer", "llm", "--final", "--out-dir", str(tmp_path / "other")],
        env=OPENAI_ENV,
        workspace_status=clean_workspace,
        final_dir=final_dir,
    )

    assert code == 2
    assert test_sha[:12] in capsys.readouterr().err, "要指出是哪一份 hold-out 已經跑過"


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
