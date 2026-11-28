"""§6.1 mock 身分：X-User-Id header → 名錄 → Principal。

身分只來自 header，不看申請文字。正式環境以公司 IdP（OIDC／JWT）的 adapter 取代，
domain 與 policy 不需改動。
"""

from collections.abc import Mapping

from app.domain.models import Principal
from app.ports.directory import Directory

HEADER = "x-user-id"


class HeaderIdentity:
    def __init__(self, directory: Directory) -> None:
        self._directory = directory

    def identify(self, headers: Mapping[str, str]) -> Principal | None:
        user_id = next((v for k, v in headers.items() if k.lower() == HEADER), None)
        if not user_id:
            return None
        employee = self._directory.get_employee(user_id)
        if employee is None:
            return None
        return Principal(employee.id, employee.role)
