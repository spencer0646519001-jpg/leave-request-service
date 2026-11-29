"""HTTP 的請求與回應格式。內部存分鐘，這一層才換成小時。"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.application.review import ReviewAction
from app.domain.models import Balance, LeaveRequest, LeaveType, Role, Status, minutes_to_hours
from app.domain.reason_codes import ReasonCode
from app.domain.reason_messages import reason_details

MAX_TEXT_LENGTH = 500
"""原文上限（API-06，M11）：先擋掉才呼叫 LLM。"""


class SubmitBody(BaseModel):
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TEXT_LENGTH)
    ] = Field(description="請假原文（自然語言）；去掉頭尾空白後 1～500 字")


class ReviewBody(BaseModel):
    action: ReviewAction
    version: int = Field(description="GET 拿到的 version；不是目前版本 → 409")


class ReasonDetailOut(BaseModel):
    code: ReasonCode
    message: str = Field(description="繁中理由；數字是決策當下的值")


class LeaveRequestOut(BaseModel):
    id: str
    employee_id: str
    submitted_at: datetime
    text: str
    status: Status
    reasons: list[ReasonCode]
    reason_details: list[ReasonDetailOut] = Field(description="與 reasons 同順序的理由文字（M10）")
    decided_by: str
    version: int
    leave_type: LeaveType | None
    start: datetime | None
    end: datetime | None
    hours: float | None = Field(description="由起訖時間計算的請假時數")
    reason: str | None = Field(description="請假原因（LLM 從原文擷取）")

    @classmethod
    def of(cls, request: LeaveRequest) -> "LeaveRequestOut":
        parsed = request.parsed
        return cls(
            id=request.id,
            employee_id=request.employee_id,
            submitted_at=request.submitted_at,
            text=request.text,
            status=request.status,
            reasons=list(request.reasons),
            reason_details=[
                ReasonDetailOut(code=d.code, message=d.message)
                for d in reason_details(request.reasons, request.reason_messages)
            ],
            decided_by=request.decided_by,
            version=request.version,
            leave_type=parsed.leave_type if parsed else None,
            start=parsed.start if parsed else None,
            end=parsed.end if parsed else None,
            hours=None
            if request.computed_minutes is None
            else minutes_to_hours(request.computed_minutes),
            reason=parsed.reason if parsed else None,
        )


class BalanceHours(BaseModel):
    total_hours: float
    reserved_hours: float
    available_hours: float


class BalancesOut(BaseModel):
    employee_id: str
    balances: dict[LeaveType, BalanceHours]

    @classmethod
    def of(cls, employee_id: str, balances: list[Balance]) -> "BalancesOut":
        return cls(
            employee_id=employee_id,
            balances={
                b.leave_type: BalanceHours(
                    total_hours=minutes_to_hours(b.total_minutes),
                    reserved_hours=minutes_to_hours(b.reserved_minutes),
                    available_hours=minutes_to_hours(b.available_minutes),
                )
                for b in balances
            },
        )


class MeOut(BaseModel):
    employee_id: str
    role: Role


class ErrorOut(BaseModel):
    error: str
    message: str
