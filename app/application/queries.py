"""GET 端點的查詢（spec §6.2）。repository 由組裝端傳入唯讀版本（DB-16）。"""

from app.application.errors import Forbidden, NotFound
from app.domain.errors import MissingBalanceError
from app.domain.models import Balance, LeaveRequest, LeaveType, Principal
from app.domain.policy import Action, can
from app.ports.directory import Directory
from app.ports.repositories import BalanceRepository, LeaveRequestRepository


class LeaveQueries:
    def __init__(
        self,
        *,
        directory: Directory,
        requests: LeaveRequestRepository,
        balances: BalanceRepository,
    ) -> None:
        self._directory = directory
        self._requests = requests
        self._balances = balances

    def get_request(self, principal: Principal, request_id: str) -> LeaveRequest:
        request = self._requests.get(request_id)
        owner = None if request is None else self._directory.get_employee(request.employee_id)
        if request is None or not can(principal, Action.VIEW_REQUEST, owner):
            raise NotFound(request_id)
        return request

    def list_pending(self, principal: Principal) -> list[LeaveRequest]:
        """只列呼叫者能審的（AUTH-12）：主管 = 直屬部屬的，HR = 全部，自己的都不列。"""
        if not can(principal, Action.LIST_PENDING, None):
            raise Forbidden("無權查看待審清單")
        return [
            r
            for r in self._requests.list_pending()
            if can(principal, Action.REVIEW, self._directory.get_employee(r.employee_id))
        ]

    def get_balances(self, principal: Principal, employee_id: str) -> list[Balance]:
        owner = self._directory.get_employee(employee_id)
        if not can(principal, Action.VIEW_BALANCE, owner):
            raise NotFound(employee_id)
        balances = []
        for leave_type in LeaveType:
            balance = self._balances.get(employee_id, leave_type)
            if balance is None:
                raise MissingBalanceError(employee_id, leave_type)
            balances.append(balance)
        return balances
