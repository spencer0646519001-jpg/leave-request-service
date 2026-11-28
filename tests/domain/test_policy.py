"""AUTH-11：policy deny by default（spec §6.2）。

其餘權限矩陣由 tests/http/test_api.py 從端點驗證。
"""

from app.domain.models import Employee, Principal, Role
from app.domain.policy import Action, can

HR = Principal("H001", Role.HR)
E001 = Employee("E001", Role.EMPLOYEE, "M001")


def test_auth_11_undefined_action_denied():
    # HR 對已定義的動作幾乎都允許：若 can() 對 HR 一律回 True，這裡就會放行
    assert can(HR, Action.VIEW_REQUEST, E001) is True, "對照組：已定義的動作照常允許"

    assert can(HR, "DELETE_REQUEST", E001) is False
