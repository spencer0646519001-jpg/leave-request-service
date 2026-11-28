from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.domain.models import Balance, LeaveRequest, LeaveType


class DuplicateRequestError(Exception):
    """同一員工、同一 idempotency key 已有申請（兩個請求同時送出時，後寫入的那筆）。"""


class OverlappingRequestError(Exception):
    """預留交易內發現同一員工已核准的申請時段重疊（§5 重疊請假、§6.4）。"""


@runtime_checkable
class BalanceRepository(Protocol):
    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None: ...


@runtime_checkable
class LeaveRequestRepository(Protocol):
    def add(self, request: LeaveRequest) -> None:
        """同員工同 idempotency key 已存在 → DuplicateRequestError。"""
        ...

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
        同一交易內發現和同一員工已核准的申請時段重疊 → 回滾後拋 OverlappingRequestError。
        """
        ...

    def list_pending(self) -> list[LeaveRequest]: ...

    def list_approved(self, employee_id: str) -> list[LeaveRequest]:
        """該員工所有 APPROVED 的申請（§5 重疊請假）。"""
        ...


@dataclass(frozen=True)
class Repositories:
    """寫入（POST）用的 repo 與查詢（GET）用的唯讀 repo（§6.5、DB-16）。"""

    requests: LeaveRequestRepository
    balances: BalanceRepository
    read_requests: LeaveRequestRepository
    read_balances: BalanceRepository
