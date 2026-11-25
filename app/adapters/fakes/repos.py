import threading
from collections.abc import Iterable
from dataclasses import replace

from app.adapters.fakes.seed import BALANCES
from app.domain.models import Balance, LeaveRequest, LeaveType, Minutes, Status


class InMemoryBalanceRepo:
    def __init__(self, balances: Iterable[Balance] = BALANCES) -> None:
        self._rows = {(b.employee_id, b.leave_type): b for b in balances}
        self._lock = threading.Lock()

    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None:
        return self._rows.get((employee_id, leave_type))

    def reserve(
        self, employee_id: str, leave_type: LeaveType, minutes: Minutes, expected_version: int
    ) -> bool:
        with self._lock:
            current = self._rows.get((employee_id, leave_type))
            if current is None or current.version != expected_version:
                return False
            self._rows[(employee_id, leave_type)] = replace(
                current,
                reserved_minutes=Minutes(current.reserved_minutes + minutes),
                version=current.version + 1,
            )
            return True


class InMemoryRequestRepo:
    def __init__(self) -> None:
        self._rows: dict[str, LeaveRequest] = {}
        self._lock = threading.Lock()

    def add(self, request: LeaveRequest) -> None:
        with self._lock:
            if request.id in self._rows:
                raise ValueError(f"request {request.id} already exists")
            self._rows[request.id] = request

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

    def list_pending(self) -> list[LeaveRequest]:
        pending = [r for r in self._rows.values() if r.status is Status.PENDING_REVIEW]
        return sorted(pending, key=lambda r: r.submitted_at)
