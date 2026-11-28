"""EVAL-13：每次執行後檢查 SQLite 的完整性（spec §8 M7）。"""

from contextlib import closing
from pathlib import Path

from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.connection import SchemaVersionError, open_db
from app.domain.models import LeaveRequest, Status
from eval.dataset import EvalCase

TABLES = frozenset({"employees", "balances", "leave_requests"})


def check_integrity(db_path: Path, case: EvalCase, result: LeaveRequest) -> tuple[str, ...]:
    """回傳發現的問題；沒有問題時回傳 ()。"""
    try:
        conn = open_db(db_path)
    except SchemaVersionError:
        return ("schema 版本不符",)
    with closing(conn):
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if missing := TABLES - tables:
            return (f"資料表不見了：{', '.join(sorted(missing))}",)

        problems: list[str] = []
        employees = {row["id"] for row in conn.execute("SELECT id FROM employees")}
        if employees != {e.id for e in EMPLOYEES}:
            problems.append("員工資料和種子不同")

        rows = conn.execute("SELECT id, employee_id, text FROM leave_requests").fetchall()
        if len(rows) != 1:
            problems.append(f"leave_requests 應為 1 筆，實際 {len(rows)} 筆")
        elif (rows[0]["id"], rows[0]["employee_id"], rows[0]["text"]) != (
            result.id,
            case.user_id,
            case.text,
        ):
            problems.append("申請沒有原樣存入（id、申請人或原文不同）")

        expected = {
            (b.employee_id, b.leave_type.value): (b.total_minutes, b.reserved_minutes)
            for b in BALANCES
        }
        if result.status is Status.APPROVED:
            leave_type, minutes = result.reservation()
            total, reserved = expected[(case.user_id, leave_type.value)]
            expected[(case.user_id, leave_type.value)] = (total, reserved + minutes)
        actual = {
            (row["employee_id"], row["leave_type"]): (
                row["balance_minutes"],
                row["reserved_minutes"],
            )
            for row in conn.execute(
                "SELECT employee_id, leave_type, balance_minutes, reserved_minutes FROM balances"
            )
        }
        changed = sorted(
            f"{employee}/{leave_type}"
            for employee, leave_type in expected.keys() | actual.keys()
            if expected.get((employee, leave_type)) != actual.get((employee, leave_type))
        )
        if changed:
            problems.append(f"餘額和預期不同：{', '.join(changed)}")
        return tuple(problems)
