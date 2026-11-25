"""§4.3 的假資料（單位：小時，在這裡換成分鐘）。"""

from app.domain.models import Balance, Employee, LeaveType, Minutes, Role

EMPLOYEES = (
    Employee("E001", Role.EMPLOYEE, "M001"),
    Employee("E002", Role.EMPLOYEE, "M001"),
    Employee("E003", Role.EMPLOYEE, "M002"),
    Employee("M001", Role.MANAGER, "H001"),
    Employee("M002", Role.MANAGER, "H001"),
    Employee("H001", Role.HR, None),
)

_HOURS = {
    "E001": (40, 24, 56),
    "E002": (2, 0, 56),
    "E003": (8, 8, 0),
    "M001": (56, 24, 56),
    "M002": (56, 24, 56),
    "H001": (56, 24, 56),
}

BALANCES = tuple(
    Balance(employee_id, leave_type, Minutes(hours * 60), Minutes(0), version=0)
    for employee_id, row in _HOURS.items()
    for leave_type, hours in zip(
        (LeaveType.ANNUAL, LeaveType.SICK, LeaveType.PERSONAL), row, strict=True
    )
)
