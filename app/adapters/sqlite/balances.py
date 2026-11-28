from contextlib import closing
from pathlib import Path

from app.adapters.sqlite.connection import connect, transaction
from app.domain.models import Balance, LeaveType, Minutes


class SqliteBalanceRepo:
    """每次操作開自己的連線，執行緒之間不共用連線。"""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None:
        with closing(connect(self._path)) as conn:
            row = conn.execute(
                "SELECT balance_minutes, reserved_minutes, version FROM balances"
                " WHERE employee_id = ? AND leave_type = ?",
                (employee_id, leave_type.value),
            ).fetchone()
        if row is None:
            return None
        return Balance(
            employee_id=employee_id,
            leave_type=leave_type,
            total_minutes=Minutes(row["balance_minutes"]),
            reserved_minutes=Minutes(row["reserved_minutes"]),
            version=row["version"],
        )

    def reserve(
        self, employee_id: str, leave_type: LeaveType, minutes: Minutes, expected_version: int
    ) -> bool:
        with closing(connect(self._path)) as conn, transaction(conn):
            cursor = conn.execute(
                "UPDATE balances"
                " SET reserved_minutes = reserved_minutes + ?, version = version + 1"
                " WHERE employee_id = ? AND leave_type = ? AND version = ?",
                (minutes, employee_id, leave_type.value, expected_version),
            )
            return cursor.rowcount == 1
