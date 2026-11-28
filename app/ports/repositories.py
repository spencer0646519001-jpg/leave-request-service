from typing import Protocol, runtime_checkable

from app.domain.models import Balance, LeaveRequest, LeaveType


@runtime_checkable
class BalanceRepository(Protocol):
    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None: ...


@runtime_checkable
class LeaveRequestRepository(Protocol):
    def add(self, request: LeaveRequest) -> None: ...

    def get(self, request_id: str) -> LeaveRequest | None: ...

    def find_by_idempotency_key(self, employee_id: str, key: str) -> LeaveRequest | None: ...

    def update(self, request: LeaveRequest, expected_version: int) -> bool:
        """版本相符才寫入（版本 +1）並回傳 True；否則回傳 False（樂觀鎖）。"""
        ...

    def approve_and_reserve(
        self, request: LeaveRequest, *, balance_version: int, expected_request_version: int | None
    ) -> bool:
        """在同一交易內預留餘額並寫入 APPROVED 申請（§6.4）。

        expected_request_version 為 None：送出時新增；
        為 int：審核時把 PENDING_REVIEW 改成 APPROVED。
        餘額或申請的版本不符 → 什麼都不寫、回傳 False；中途拋例外 → 回滾後往外拋。
        """
        ...

    def list_pending(self) -> list[LeaveRequest]: ...
