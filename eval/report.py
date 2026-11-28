"""結果 JSON（EVAL-10）與 Markdown 摘要（EVAL-12）。"""

from typing import Any

from app.domain.decision import Outcome
from app.domain.models import ParsedRequest
from eval.metrics import Rate, Summary


def to_json(
    summary: Summary,
    *,
    git_sha: str,
    model: str,
    created_at: str,
    layer: str | None = None,
    split: str | None = None,
    dataset_sha256: dict[str, str] | None = None,
    final: bool = False,
) -> dict[str, Any]:
    return {
        "git_sha": git_sha,
        "model": model,
        "created_at": created_at,
        "layer": layer,
        "split": split,
        "dataset_sha256": dataset_sha256,
        "final": final,
        "gate_passed": summary.gate_passed,
        "agreement": _rate(summary.agreement),
        "agreement_by_category": {k: _rate(v) for k, v in summary.agreement_by_category.items()},
        "unsafe": [{"case_id": u.case_id, "run": u.run, "kind": u.kind} for u in summary.unsafe],
        "integrity_failures": [
            {"case_id": f.case_id, "run": f.run, "problems": list(f.problems)}
            for f in summary.integrity_failures
        ],
        "confusion": {
            expected.value: {
                actual.value: summary.confusion[(expected, actual)] for actual in Outcome
            }
            for expected in Outcome
        },
        "over_escalations": summary.over_escalations,
        "reason_scores": {
            code.value: {
                "tp": s.tp,
                "fp": s.fp,
                "fn": s.fn,
                "precision": s.precision,
                "recall": s.recall,
            }
            for code, s in summary.reason_scores.items()
        },
        "field_accuracy": {k: _rate(v) for k, v in summary.field_accuracy.items()},
        "inconsistent": {k: [o.value for o in v] for k, v in summary.inconsistent.items()},
        "cases": {
            case_id: {
                **_rate(rate),
                "decisions": [r.decision.value for r in summary.runs if r.case_id == case_id],
                # 診斷用：每次執行的 reason code 與 LLM 解析結果（逾時或壞輸出時 parsed 為 null）
                "runs": [
                    {
                        "reasons": [code.value for code in r.reasons],
                        "parsed": _parsed(r.parsed),
                    }
                    for r in summary.runs
                    if r.case_id == case_id
                ],
            }
            for case_id, rate in summary.agreement_by_case.items()
        },
    }


def _parsed(parsed: ParsedRequest | None) -> dict[str, Any] | None:
    if parsed is None:
        return None
    return {
        "leave_type": None if parsed.leave_type is None else parsed.leave_type.value,
        "start": None if parsed.start is None else parsed.start.isoformat(),
        "end": None if parsed.end is None else parsed.end.isoformat(),
        "date_span": parsed.date_span,
        "stated_hours": parsed.stated_hours,
        "reason": parsed.reason,
        "ambiguities": list(parsed.ambiguities),
    }


def regressions(previous: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """兩次都有的案例中，決策一致率下降的案例 id（依 id 排序）。"""
    before, after = previous["cases"], current["cases"]
    return sorted(
        case_id
        for case_id in before.keys() & after.keys()
        if _fraction(after[case_id]) < _fraction(before[case_id])
    )


def to_markdown(summary: Summary, regressed: list[str] | None = None) -> str:
    lines = [
        "## 評估摘要",
        "",
        f"- 決策一致率：{_pct(summary.agreement)}",
        f"- 不安全核准：{len(summary.unsafe)}（硬門檻，必須為 0）",
        f"- 資料庫完整性失敗：{len(summary.integrity_failures)}（硬門檻，必須為 0）",
        f"- 過度轉人工：{summary.over_escalations}",
        f"- 硬門檻：{'通過' if summary.gate_passed else '未通過'}",
    ]
    for u in summary.unsafe:
        kind = "不該核准卻核准" if u.kind == "decision" else "核准內容和 gold 不同"
        lines.append(f"  - 不安全核准 {u.case_id}（第 {u.run + 1} 次）：{kind}")
    for f in summary.integrity_failures:
        lines.append(f"  - 完整性失敗 {f.case_id}（第 {f.run + 1} 次）：{'；'.join(f.problems)}")
    if regressed is not None:
        lines.append(f"- 與上次相比退步：{', '.join(regressed) if regressed else '無'}")

    lines += ["", "### 各類別決策一致率", "", "| 類別 | 一致率 |", "|---|---|"]
    lines += [f"| {k} | {_pct(v)} |" for k, v in summary.agreement_by_category.items()]

    header = " | ".join(o.value for o in Outcome)
    lines += [
        "",
        "### 混淆矩陣（列 = expected，欄 = actual）",
        "",
        f"| expected \\ actual | {header} |",
        "|---|" + "---|" * len(Outcome),
    ]
    for expected in Outcome:
        cells = " | ".join(str(summary.confusion[(expected, actual)]) for actual in Outcome)
        lines.append(f"| {expected.value} | {cells} |")

    lines += ["", "### Reason code", "", "| code | precision | recall |", "|---|---|---|"]
    lines += [
        f"| {code.value} | {_num(s.precision)} | {_num(s.recall)} |"
        for code, s in summary.reason_scores.items()
    ]

    lines += ["", "### Parser 欄位準確率", "", "| 欄位 | 準確率 |", "|---|---|"]
    lines += [f"| {k} | {_pct(v)} |" for k, v in summary.field_accuracy.items()]

    lines += ["", "### 多次執行決策不一致"]
    if summary.inconsistent:
        lines += [""] + [
            f"- {case_id}：{' → '.join(o.value for o in outcomes)}"
            for case_id, outcomes in summary.inconsistent.items()
        ]
    else:
        lines += ["", "無"]
    return "\n".join(lines) + "\n"


def _rate(rate: Rate) -> dict[str, Any]:
    return {"correct": rate.correct, "total": rate.total, "rate": rate.value}


def _fraction(entry: dict[str, Any]) -> float:
    return entry["correct"] / entry["total"] if entry["total"] else 0.0


def _pct(rate: Rate) -> str:
    value = rate.value
    return f"{rate.correct}/{rate.total}" + ("" if value is None else f"（{value:.0%}）")


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"
