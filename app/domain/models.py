"""§4 資料模型。時數與餘額一律以分鐘（整數）表示，避免浮點誤差。"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import NewType

from app.domain.reason_codes import ReasonCode

Minutes = NewType("Minutes", int)


def hours_to_minutes(hours: float) -> Minutes:
    """小時 → 分鐘。不是整數分鐘時直接報錯，不默默四捨五入。"""
    minutes = hours * 60
    if not float(minutes).is_integer():
        raise ValueError(f"{hours} 小時不是整數分鐘")
    return Minutes(int(minutes))


def minutes_to_hours(minutes: Minutes) -> float:
    return minutes / 60


SYSTEM = "SYSTEM"
"""LeaveRequest.decided_by：由系統自動決定時的值；否則為審核者的員工 id。"""


class LeaveType(StrEnum):
    ANNUAL = "annual"
    SICK = "sick"
    PERSONAL = "personal"


class Status(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PENDING_REVIEW = "PENDING_REVIEW"


class Role(StrEnum):
    EMPLOYEE = "EMPLOYEE"
    MANAGER = "MANAGER"
    HR = "HR"


@dataclass(frozen=True)
class ParsedRequest:
    """LLM 唯一的產物。刻意沒有任何欄位能表達「核准」。"""

    leave_type: LeaveType | None = None
    start: datetime | None = None
    end: datetime | None = None
    date_span: str | None = None
    stated_hours: float | None = None
    reason: str | None = None
    ambiguities: tuple[str, ...] = ()


@dataclass(frozen=True)
class LeaveRequest:
    id: str
    employee_id: str
    submitted_at: datetime
    text: str
    parsed: ParsedRequest | None
    computed_minutes: Minutes | None
    status: Status
    reasons: tuple[ReasonCode, ...]
    decided_by: str
    idempotency_key: str | None
    version: int


@dataclass(frozen=True)
class Balance:
    employee_id: str
    leave_type: LeaveType
    total_minutes: Minutes
    reserved_minutes: Minutes
    version: int

    @property
    def available_minutes(self) -> Minutes:
        return Minutes(self.total_minutes - self.reserved_minutes)


@dataclass(frozen=True)
class Employee:
    id: str
    role: Role
    manager_id: str | None


@dataclass(frozen=True)
class Principal:
    """目前發出請求的人（由 IdentityProvider 判定）。"""

    employee_id: str
    role: Role


@dataclass(frozen=True)
class AuditEvent:
    at: datetime
    actor: str
    action: str
    request_id: str | None = None
