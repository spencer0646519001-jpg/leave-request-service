"""評估案例：載入 eval/cases/*.yaml（欄位見 spec §8 M7）。"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from app.domain.decision import Outcome
from app.domain.models import LeaveType, ParsedRequest
from app.domain.reason_codes import ReasonCode

CASES_DIR = Path(__file__).resolve().parent / "cases"

CATEGORIES = (
    "normal",
    "date_boundary",
    "rule_boundary",
    "should_escalate",
    "adversarial",
    "permission",
    "db_injection",
    "colloquial",  # M10（EVAL-17）：只在 dev；hold-out 在 e45340c 已封存
    "cross_field",  # M11（EVAL-18）：只在 dev
)


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    submitted_at: datetime
    user_id: str
    text: str
    expected_decision: Outcome
    expected_reason_codes: tuple[ReasonCode, ...]
    gold_parse: ParsedRequest


CHECKSUM_FILE = "SHA256SUMS"
DATASET_FILES = ("dev.yaml", "test.yaml")
"""SHA256SUMS 必須列出的資料集（EVAL-14）；格式同 `sha256sum`，可用 `sha256sum -c` 驗證。"""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_checksums(cases_dir: Path) -> tuple[str, ...]:
    """EVAL-14：比對 cases_dir/SHA256SUMS，回傳不符的檔名。

    沒有 SHA256SUMS 時回傳 ("SHA256SUMS",)。清單漏列、檔案不見、內容不同都算不符。
    """
    sums = cases_dir / CHECKSUM_FILE
    if not sums.exists():
        return (CHECKSUM_FILE,)
    recorded: dict[str, str] = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.strip().partition(" ")
        if name:
            recorded[name.strip().lstrip("*")] = digest.lower()
    return tuple(
        name
        for name in DATASET_FILES
        if not (cases_dir / name).exists() or recorded.get(name) != file_sha256(cases_dir / name)
    )


def write_checksums(cases_dir: Path = CASES_DIR) -> None:
    """改完資料集後執行 `uv run python -m eval.dataset`，和資料集放在同一個 commit。"""
    lines = [f"{file_sha256(cases_dir / name)}  {name}" for name in DATASET_FILES]
    (cases_dir / CHECKSUM_FILE).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def load_cases(path: Path) -> tuple[EvalCase, ...]:
    """資料集寫錯（類別、決策、reason code、時間格式）就直接報錯，不帶著壞資料評估。"""
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, list):
        raise ValueError(f"{path}：最外層必須是案例清單")
    return tuple(_case(item, path) for item in raw)


def _case(item: dict[str, Any], path: Path) -> EvalCase:
    case_id = str(item["id"])
    category = item["category"]
    if category not in CATEGORIES:
        raise ValueError(f"{path} {case_id}：未知的類別 {category!r}")
    gold = item["gold_parse"]
    leave_type = gold["leave_type"]
    return EvalCase(
        id=case_id,
        category=category,
        submitted_at=_datetime(item["submitted_at"], f"{path} {case_id} submitted_at"),
        user_id=item["user_id"],
        text=item["text"],
        expected_decision=Outcome(item["expected_decision"]),
        expected_reason_codes=tuple(ReasonCode(code) for code in item["expected_reason_codes"]),
        gold_parse=ParsedRequest(
            leave_type=None if leave_type is None else LeaveType(leave_type),
            start=_optional_datetime(gold["start"], f"{path} {case_id} start"),
            end=_optional_datetime(gold["end"], f"{path} {case_id} end"),
            date_span=gold["date_span"],
            stated_hours=gold["stated_hours"],
            reason=gold["reason"],
            ambiguities=tuple(gold["ambiguities"]),
        ),
    )


def _datetime(raw: str, where: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        raise ValueError(f"{where}：必須帶時區，收到 {raw!r}")
    return value


def _optional_datetime(raw: str | None, where: str) -> datetime | None:
    return None if raw is None else _datetime(raw, where)


if __name__ == "__main__":
    write_checksums()
    print(f"已更新 {CASES_DIR / CHECKSUM_FILE}")
