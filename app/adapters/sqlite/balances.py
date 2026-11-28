from contextlib import closing
from pathlib import Path

from app.adapters.sqlite.connection import connect, connect_readonly
from app.domain.models import Balance, LeaveType, Minutes


class SqliteBalanceRepo:
    """每次操作開自己的連線，執行緒之間不共用連線。

    預留由 SqliteRequestRepo.approve_and_reserve 做。readonly=True 時用唯讀連線（GET 端點，DB-16）。
    """

    def __init__(self, path: Path | str, *, readonly: bool = False) -> None:
        self._path = Path(path)
        self._connect = connect_readonly if readonly else connect

    def get(self, employee_id: str, leave_type: LeaveType) -> Balance | None:
        with closing(self._connect(self._path)) as conn:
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
