import threading
from collections.abc import Iterable
from dataclasses import replace

from app.adapters.fakes.seed import BALANCES
from app.domain.models import Balance, LeaveRequest, LeaveType, Minutes, Status
from app.domain.rules import overlaps
from app.ports.repositories import DuplicateRequestError, OverlappingRequestError


class InMemoryBalanceRepo:
    """預留由 InMemoryRequestRepo.approve_and_reserve 做（同一把鎖內同時改兩邊）。"""

    def __init__(self, balances: Iterable[Balance] = BALANCES) -> None:
        self._rows = {(b.employee_id, b.leave_type): b for b in balances}
        self._lock = threading.Lock()

    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None:
        return self._rows.get((employee_id, leave_type))


class InMemoryRequestRepo:
    def __init__(self, balances: InMemoryBalanceRepo | None = None) -> None:
        self._balances = balances if balances is not None else InMemoryBalanceRepo()
        self._rows: dict[str, LeaveRequest] = {}
        self._lock = threading.Lock()

    def add(self, request: LeaveRequest) -> None:
        with self._lock:
            if request.id in self._rows:
                raise ValueError(f"request {request.id} already exists")
            self._reject_duplicate_key(request)
            self._rows[request.id] = request

    def _reject_duplicate_key(self, request: LeaveRequest) -> None:
        """對應 SQLite 的 UNIQUE(employee_id, idempotency_key)；呼叫端須持有 self._lock。"""
        if request.idempotency_key is None:
            return
        if any(
            r.employee_id == request.employee_id and r.idempotency_key == request.idempotency_key
            for r in self._rows.values()
        ):
            raise DuplicateRequestError(f"{request.employee_id} / {request.idempotency_key}")

    def get(self, request_id: str) -> LeaveRequest | None:
        return self._rows.get(request_id)

    def find_by_idempotency_key(self, employee_id: str, key: str) -> LeaveRequest | None:
        return next(
            (
                r
                for r in self._rows.values()
                if r.employee_id == employee_id and r.idempotency_key == key
            ),
            None,
        )

    def update(self, request: LeaveRequest, expected_version: int) -> bool:
        with self._lock:
            current = self._rows.get(request.id)
            if current is None or current.version != expected_version:
                return False
            self._rows[request.id] = replace(request, version=expected_version + 1)
            return True

    def approve_and_reserve(
        self, request: LeaveRequest, *, balance_version: int, expected_request_version: int | None
    ) -> bool:
        leave_type, minutes = request.reservation()
        key = (request.employee_id, leave_type)
        balances = self._balances
        with balances._lock, self._lock:
            balance = balances._rows.get(key)
            if balance is None or balance.version != balance_version:
                return False
            if expected_request_version is None:
                if request.id in self._rows:
                    raise ValueError(f"request {request.id} already exists")
                self._reject_duplicate_key(request)
                stored = request
            else:
                current = self._rows.get(request.id)
                if (
                    current is None
                    or current.version != expected_request_version
                    or current.status is not Status.PENDING_REVIEW
                ):
                    return False
                stored = replace(request, version=expected_request_version + 1)
            # 申請狀態確認之後才查重疊：已被別人核准的自己是版本衝突，不是重疊（CONC-08）
            parsed = request.parsed
            if overlaps(parsed.start, parsed.end, self.list_approved(request.employee_id)):
                raise OverlappingRequestError(request.id)
            # 檢查都通過才寫入，兩邊一起改，不會只改一半
            balances._rows[key] = replace(
                balance,
                reserved_minutes=Minutes(balance.reserved_minutes + minutes),
                version=balance.version + 1,
            )
            self._rows[request.id] = stored
            return True

    def list_approved(self, employee_id: str) -> list[LeaveRequest]:
        return [
            r
            for r in self._rows.values()
            if r.employee_id == employee_id and r.status is Status.APPROVED
        ]

    def list_pending(self) -> list[LeaveRequest]:
        pending = [r for r in self._rows.values() if r.status is Status.PENDING_REVIEW]
        return sorted(pending, key=lambda r: r.submitted_at)
