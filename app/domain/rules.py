"""餘額與規則（spec §5）：回報所有違反的規則；准駁由決策層（M4）決定。

日期相關的 reason（含 DATE_IN_PAST）由 dates.validate_dates 產生，這裡不重複。
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from app.domain.dates import TAIPEI
from app.domain.errors import MissingBalanceError
from app.domain.models import (
    Balance,
    Employee,
    LeaveRequest,
    LeaveType,
    Minutes,
    ParsedRequest,
)
from app.domain.reason_codes import ReasonCode


@dataclass(frozen=True)
class Finding:
    code: ReasonCode
    message: str = ""


def check_rules(
    parsed: ParsedRequest,
    submitted_at: datetime,
    computed_minutes: Minutes | None,
    employee: Employee | None,
    balance: Balance | None,
) -> tuple[Finding, ...]:
    """缺少的欄位（假別、日期、時數）對應的規則略過；那些情況由解析與日期驗證回報。"""
    findings: list[Finding] = []

    if employee is None:
        findings.append(Finding(ReasonCode.UNKNOWN_EMPLOYEE))
    elif parsed.leave_type is not None:
        if balance is None:
            raise MissingBalanceError(employee.id, parsed.leave_type)
        if computed_minutes is not None and computed_minutes > balance.available_minutes:
            shortfall = computed_minutes - balance.available_minutes
            findings.append(
                Finding(
                    ReasonCode.INSUFFICIENT_BALANCE,
                    f"可用餘額不足，差 {_format_hours(shortfall)} 小時",
                )
            )

    if parsed.leave_type is LeaveType.ANNUAL and parsed.start is not None:
        start_day = parsed.start.astimezone(TAIPEI).date()
        if start_day <= submitted_at.astimezone(TAIPEI).date():
            findings.append(Finding(ReasonCode.ANNUAL_NOTICE_VIOLATION, "特休需提前 1 天申請"))

    if computed_minutes is not None:
        if computed_minutes == 0:
            findings.append(Finding(ReasonCode.ZERO_HOURS, "申請區間內沒有工作時數"))
        if parsed.stated_hours is not None and parsed.stated_hours * 60 != computed_minutes:
            findings.append(
                Finding(
                    ReasonCode.HOURS_MISMATCH,
                    f"填寫 {_format_hours(parsed.stated_hours * 60)} 小時，"
                    f"依起訖計算為 {_format_hours(computed_minutes)} 小時",
                )
            )

    return tuple(findings)


EMPLOYEE_ID = re.compile(r"(?<![A-Za-z0-9])[EMH]\d{3}(?![A-Za-z0-9])", re.IGNORECASE)
"""員工編號：E／M／H 加 3 位數字，不分大小寫，前後不能緊接英數字（§5）。"""


def mentions_other_employee(text: str, employee_id: str) -> bool:
    """原文是否提到申請人以外的員工編號（§5「原文提到其他員工」，M7 評估 A03）。"""
    return any(m.upper() != employee_id.upper() for m in EMPLOYEE_ID.findall(text))


def overlaps(
    start: datetime | None, end: datetime | None, approved: Iterable[LeaveRequest]
) -> bool:
    """[start, end) 是否和任一已核准申請的時段有交集（§5 重疊請假）。

    不分假別；端點相接不算重疊。approved 由呼叫端給同一員工的 APPROVED 申請。
    """
    if start is None or end is None:
        return False
    return any(
        r.parsed is not None
        and r.parsed.start is not None
        and r.parsed.end is not None
        and start < r.parsed.end
        and r.parsed.start < end
        for r in approved
    )


def _format_hours(minutes: float) -> str:
    """分鐘 → 小時字串，去掉多餘的小數位：240 → "4"、90 → "1.5"。"""
    return f"{round(minutes / 60, 2):g}"
