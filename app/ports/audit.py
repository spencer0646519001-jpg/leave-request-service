from typing import Protocol, runtime_checkable

from app.domain.models import AuditEvent


@runtime_checkable
class AuditLog(Protocol):
    def record(self, event: AuditEvent) -> None: ...
