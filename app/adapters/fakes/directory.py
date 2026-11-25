from collections.abc import Iterable

from app.adapters.fakes.seed import EMPLOYEES
from app.domain.models import Employee


class FakeDirectory:
    def __init__(self, employees: Iterable[Employee] = EMPLOYEES) -> None:
        self._employees = {e.id: e for e in employees}

    def get_employee(self, employee_id: str) -> Employee | None:
        return self._employees.get(employee_id)
