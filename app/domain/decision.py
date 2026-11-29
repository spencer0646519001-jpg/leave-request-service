"""決策（spec §4.4、§8 M4）：合併各階段的 reason，決定核准、駁回或轉人工。"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.models import ParsedRequest
from app.domain.reason_codes import ReasonCode


class Outcome(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    ESCALATE = "ESCALATE"


REJECT_CODES = frozenset({ReasonCode.ANNUAL_NOTICE_VIOLATION})
"""§4.4 結果為 REJECT 的 code；其餘全部 ESCALATE。"""

_SPEC_ORDER = {code: index for index, code in enumerate(ReasonCode)}
"""ReasonCode 的宣告順序就是 §4.4 表格順序。"""


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reasons: tuple[ReasonCode, ...]
    messages: Mapping[ReasonCode, str] = field(default_factory=dict)
    """規則階段的動態訊息，只保留 reasons 裡有的 code（§4.4 理由文字）。"""


def parse_reasons(parsed: ParsedRequest) -> tuple[ReasonCode, ...]:
    """解析結果本身的問題。缺日期（PARSE_NO_DATE）由 validate_dates 回報。"""
    reasons: list[ReasonCode] = []
    if parsed.leave_type is None:
        reasons.append(ReasonCode.PARSE_NO_TYPE)
    if parsed.ambiguities:
        reasons.append(ReasonCode.PARSE_AMBIGUOUS)
    return tuple(reasons)


def decide(
    reasons: Iterable[ReasonCode], messages: Mapping[ReasonCode, str] | None = None
) -> Decision:
    """沒有 reason → APPROVE；只有 REJECT 類 → REJECT；有任何轉人工的 reason → ESCALATE。"""
    ordered = tuple(sorted(set(reasons), key=_SPEC_ORDER.__getitem__))
    kept = {code: text for code, text in (messages or {}).items() if code in ordered}
    if not ordered:
        return Decision(Outcome.APPROVE, ordered)
    if all(code in REJECT_CODES for code in ordered):
        return Decision(Outcome.REJECT, ordered, kept)
    return Decision(Outcome.ESCALATE, ordered, kept)
