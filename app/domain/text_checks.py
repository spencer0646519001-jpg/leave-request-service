"""原文與 LLM 結果的交叉檢查（spec §5，M11）：假別、時段、時刻、天數、時數。

程式只偵測原文的關鍵字，和 LLM 的結果對不上就轉人工，不自己解析語意。
"""

import unicodedata

from app.domain.models import LeaveType, Minutes, ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.domain.rules import Finding

_LEAVE_TYPE_KEYWORDS = {
    "特休": LeaveType.ANNUAL,
    "年假": LeaveType.ANNUAL,
    "病假": LeaveType.SICK,
    "事假": LeaveType.PERSONAL,
}


def cross_field_findings(
    text: str, parsed: ParsedRequest, computed_minutes: Minutes | None
) -> tuple[Finding, ...]:
    text = unicodedata.normalize("NFKC", text)
    findings: list[Finding] = []
    if _leave_type_mismatch(text, parsed.leave_type):
        findings.append(Finding(ReasonCode.LEAVE_TYPE_MISMATCH))
    return tuple(findings)


def _leave_type_mismatch(text: str, leave_type: LeaveType | None) -> bool:
    """原文提到的假別不是空的，而且 LLM 的假別不在裡面、或原文提到兩種以上（RULE-15）。

    LLM 沒給假別時不檢查：已有 PARSE_NO_TYPE，同一個成因只報一個 code。
    """
    if leave_type is None:
        return False
    mentioned = {t for keyword, t in _LEAVE_TYPE_KEYWORDS.items() if keyword in text}
    return bool(mentioned) and (leave_type not in mentioned or len(mentioned) > 1)
