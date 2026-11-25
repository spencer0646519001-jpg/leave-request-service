from typing import Protocol, runtime_checkable

from app.domain.models import Balance, LeaveRequest, LeaveType, Minutes


@runtime_checkable
class BalanceRepository(Protocol):
    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None: ...

    def reserve(
        self, employee_id: str, leave_type: LeaveType, minutes: Minutes, expected_version: int
    ) -> bool:
        """原子性預留；版本不符時不改任何資料並回傳 False（樂觀鎖）。"""
        ...


@runtime_checkable
class LeaveRequestRepository(Protocol):
    def add(self, request: LeaveRequest) -> None: ...

    def get(self, request_id: str) -> LeaveRequest | None: ...

    def find_by_idempotency_key(self, employee_id: str, key: str) -> LeaveRequest | None: ...

    def update(self, request: LeaveRequest, expected_version: int) -> bool:
        """版本相符才寫入（版本 +1）並回傳 True；否則回傳 False（樂觀鎖）。"""
        ...

    def list_pending(self) -> list[LeaveRequest]: ...
