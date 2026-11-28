from contextlib import closing
from pathlib import Path

from app.adapters.sqlite.connection import connect, transaction
from app.domain.models import AuditEvent


class SqliteAuditLog:
    """寫進 audit_log；表本身只允許 INSERT（DB-15）。每次寫入開自己的連線。"""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    def record(self, event: AuditEvent) -> None:
        with closing(connect(self._path)) as conn, transaction(conn):
            conn.execute(
                "INSERT INTO audit_log (at, actor, action, request_id) VALUES (?, ?, ?, ?)",
                (event.at.isoformat(), event.actor, str(event.action), event.request_id),
            )
