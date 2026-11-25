from typing import Protocol, runtime_checkable

from app.domain.models import Employee


@runtime_checkable
class Directory(Protocol):
    def get_employee(self, employee_id: str) -> Employee | None: ...
