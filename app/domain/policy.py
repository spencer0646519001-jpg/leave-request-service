"""§6.2 權限 Policy：純函式，deny by default。

owner 是資源所屬的員工（申請人、餘額的主人）；查不到時為 None，一律拒絕。
"""

from enum import StrEnum

from app.domain.models import Employee, Principal, Role


class Action(StrEnum):
    SUBMIT = "SUBMIT"
    VIEW_REQUEST = "VIEW_REQUEST"
    """含 reason 與原文；主管看直屬部屬的不遮罩（§6.2）。"""
    VIEW_BALANCE = "VIEW_BALANCE"
    REVIEW = "REVIEW"
    LIST_PENDING = "LIST_PENDING"


def can(principal: Principal, action: Action, owner: Employee | None) -> bool:
    is_self = owner is not None and owner.id == principal.employee_id
    is_hr = principal.role is Role.HR
    manages = (
        owner is not None
        and principal.role is Role.MANAGER
        and owner.manager_id == principal.employee_id
    )
    match action:
        case Action.SUBMIT:
            return is_self
        case Action.VIEW_REQUEST | Action.VIEW_BALANCE:
            return owner is not None and (is_self or is_hr or manages)
        case Action.REVIEW:
            return owner is not None and not is_self and (is_hr or manages)
        case Action.LIST_PENDING:
            return principal.role in (Role.MANAGER, Role.HR)
        case _:
            return False
