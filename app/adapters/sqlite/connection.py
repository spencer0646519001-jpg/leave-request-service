"""SQLite 連線、交易與 schema（spec §6.5）。

整個 app/ 只有 adapters/sqlite/ 可以 import sqlite3（DB-10）。
SQL 一律寫成字串常數、值用 ? 參數帶入（DB-09）。
"""

import os
import sqlite3
import sys
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from app.domain.models import Balance, Employee

SCHEMA_VERSION = 3
"""2：加入 audit_log（DEC-09）。3：加入 leave_requests.reason_messages_json（M10）。"""
"""必須和 schema.sql 最後的 PRAGMA user_version 一致。"""

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class SchemaVersionError(Exception):
    pass


def connect(path: Path | str) -> sqlite3.Connection:
    """讀寫連線。isolation_level=None：交易由 transaction() 明確控制。"""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def connect_readonly(path: Path | str) -> sqlite3.Connection:
    """唯讀連線（GET 端點用）。journal_mode 是檔案層級的設定，沿用 WAL。"""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE：一開始就拿寫入鎖。成功 commit，任何例外 rollback。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def init_db(path: Path | str) -> None:
    """建立新的資料庫檔：POSIX 上權限 0600，再建 schema。"""
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"{path} 已存在，不覆寫既有資料庫")
    if sys.platform != "win32":
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        os.chmod(path, 0o600)
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def open_db(path: Path | str) -> sqlite3.Connection:
    """啟動時呼叫：schema 版本不符就拒絕啟動。"""
    conn = connect(path)
    actual = conn.execute("PRAGMA user_version").fetchone()[0]
    if actual != SCHEMA_VERSION:
        conn.close()
        raise SchemaVersionError(
            f"資料庫 {path} 的 schema 版本是 {actual}，程式預期 {SCHEMA_VERSION}；"
            "請重建資料庫（scripts/seed.py）或先做遷移"
        )
    return conn


def seed(conn: sqlite3.Connection, employees: Iterable[Employee], balances: Iterable[Balance]):
    with transaction(conn):
        conn.executemany(
            "INSERT INTO employees (id, role, manager_id) VALUES (?, ?, ?)",
            [(e.id, e.role.value, e.manager_id) for e in employees],
        )
        conn.executemany(
            "INSERT INTO balances"
            " (employee_id, leave_type, balance_minutes, reserved_minutes, version)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                (b.employee_id, b.leave_type.value, b.total_minutes, b.reserved_minutes, b.version)
                for b in balances
            ],
        )
