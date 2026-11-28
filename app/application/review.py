"""ReviewLeaveRequest（spec §6.4 審核、§8 M6）：主管／HR 核准或駁回轉人工的申請。

人工核准只重查餘額，不重跑其他規則（REV-01 的決定）；預留與寫入走 approve_and_reserve，
和送出時的自動核准同一個方法、同一交易。
"""

from dataclasses import replace
from enum import StrEnum

from app.application.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.domain.errors import MissingBalanceError
from app.domain.models import AuditEvent, LeaveRequest, Principal, Status
from app.domain.policy import Action, can
from app.domain.reason_codes import ReasonCode
from app.ports.audit import AuditLog
from app.ports.clock import Clock
from app.ports.directory import Directory
from app.ports.repositories import (
    BalanceRepository,
    LeaveRequestRepository,
    OverlappingRequestError,
)

_RESERVE_ATTEMPTS = 2
"""餘額版本被別人改過（同時有人送出申請）時重試 1 次，與送出時相同（§6.4）。"""


class ReviewAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ReviewLeaveRequest:
    def __init__(
        self,
        *,
        directory: Directory,
        balances: BalanceRepository,
        requests: LeaveRequestRepository,
        clock: Clock,
        audit: AuditLog,
    ) -> None:
        self._directory = directory
        self._balances = balances
        self._requests = requests
        self._clock = clock
        self._audit = audit

    def execute(
        self, principal: Principal, request_id: str, action: ReviewAction, version: int
    ) -> LeaveRequest:
        request = self._requests.get(request_id)
        owner = None if request is None else self._directory.get_employee(request.employee_id)
        if request is None or not can(principal, Action.VIEW_REQUEST, owner):
            raise NotFound(request_id)
        if not can(principal, Action.REVIEW, owner):
            raise Forbidden("無權審核這筆申請")
        _require_reviewable(request, version)

        match action:
            case ReviewAction.REJECT:
                return self._reject(principal, request, version)
            case ReviewAction.APPROVE:
                return self._approve(principal, request, version)

    def _reject(self, principal: Principal, request: LeaveRequest, version: int) -> LeaveRequest:
        rejected = replace(request, status=Status.REJECTED, decided_by=principal.employee_id)
        # 版本相符 = 和剛才讀到的是同一份，而那份是 PENDING_REVIEW
        if not self._requests.update(rejected, expected_version=version):
            raise Conflict("申請已被其他人更新")
        return self._audited(replace(rejected, version=version + 1))

    def _approve(self, principal: Principal, request: LeaveRequest, version: int) -> LeaveRequest:
        parsed = request.parsed
        if parsed is None or parsed.leave_type is None or request.computed_minutes is None:
            raise Unprocessable("這筆申請沒有假別或時數，無法預留，只能駁回")
        approved = replace(request, status=Status.APPROVED, decided_by=principal.employee_id)

        for _ in range(_RESERVE_ATTEMPTS):
            balance = self._balances.get(request.employee_id, parsed.leave_type)
            if balance is None:
                raise MissingBalanceError(request.employee_id, parsed.leave_type)
            if balance.available_minutes < request.computed_minutes:
                raise Conflict("可用餘額不足", ReasonCode.INSUFFICIENT_BALANCE)
            try:
                reserved = self._requests.approve_and_reserve(
                    approved, balance_version=balance.version, expected_request_version=version
                )
            except OverlappingRequestError:
                raise Conflict("與已核准的申請時段重疊", ReasonCode.OVERLAPPING_REQUEST) from None
            if reserved:
                return self._audited(replace(approved, version=version + 1))
            # 失敗可能是申請被別人審了，也可能只是餘額版本變了；前者直接 409，後者重試
            current = self._requests.get(request.id)
            if current is None:
                raise Conflict("申請已被其他人更新")
            _require_reviewable(current, version)
        raise Conflict("餘額持續被同時更新", ReasonCode.CONCURRENT_UPDATE)

    def _audited(self, request: LeaveRequest) -> LeaveRequest:
        """審核已寫入成功才記稽核（DEC-09）；409 的路徑不會走到這裡。"""
        self._audit.record(
            AuditEvent(
                at=self._clock.now(),
                actor=request.decided_by,
                action=request.status,
                request_id=request.id,
            )
        )
        return request


def _require_reviewable(request: LeaveRequest, version: int) -> None:
    if request.status is not Status.PENDING_REVIEW:
        raise Conflict("申請已不是待審狀態")
    if request.version != version:
        raise Conflict("version 不是目前版本")
