"""評估案例：載入 eval/cases/*.yaml。"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.domain.decision import Outcome
from app.domain.models import ParsedRequest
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


def load_cases(path: Path) -> tuple[EvalCase, ...]:
    raise NotImplementedError
