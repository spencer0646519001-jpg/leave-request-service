from collections.abc import Mapping

from app.domain.models import Principal


class FakeIdentity:
    """不看 headers，固定回傳指定的 Principal（None 代表未登入）。"""

    def __init__(self, principal: Principal | None = None) -> None:
        self.principal = principal

    def identify(self, headers: Mapping[str, str]) -> Principal | None:
        return self.principal
