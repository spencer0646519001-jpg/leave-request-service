from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from app.domain.models import Principal


@runtime_checkable
class IdentityProvider(Protocol):
    def identify(self, headers: Mapping[str, str]) -> Principal | None:
        """收 headers 而不是框架的 Request 物件，port 才不會依賴 FastAPI。"""
        ...
