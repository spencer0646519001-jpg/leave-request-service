"""DB-09、DB-10：AST 掃描 SQL 組法與 sqlite3 的使用範圍（spec §6.5.5、§6.5.6）。"""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"
SQLITE_DIR = APP_DIR / "adapters" / "sqlite"
SQL_METHODS = {"execute", "executemany"}


def find_non_constant_sql(source: str) -> list[int]:
    """回傳 execute／executemany 的 SQL 參數不是字串常數的行號。"""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in SQL_METHODS
        ):
            sql = node.args[0] if node.args else None
            if not (isinstance(sql, ast.Constant) and isinstance(sql.value, str)):
                lines.append(node.lineno)
    return lines


def imports_sqlite3(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        else:
            continue
        if any(name.split(".")[0] == "sqlite3" for name in names):
            return True
    return False


def test_db_09_sqlite_adapter_sql_is_constant():
    files = sorted(SQLITE_DIR.rglob("*.py"))
    assert files, f"{SQLITE_DIR} 沒有任何 .py 檔，掃描不能空跑"

    violations = {
        str(f.relative_to(APP_DIR)): found
        for f in files
        if (found := find_non_constant_sql(f.read_text(encoding="utf-8")))
    }

    assert violations == {}


def test_db_09_scanner_detects_built_sql():
    source = "\n".join(
        [
            'conn.execute(f"SELECT * FROM t WHERE id = {x}")',
            'conn.execute("SELECT * FROM t WHERE id = %s" % x)',
            'conn.execute("SELECT * FROM t WHERE id = {}".format(x))',
            'conn.executemany("SELECT * FROM t WHERE id = " + x, rows)',
            "conn.execute(sql)",
            'conn.execute("SELECT * FROM t WHERE id = ?", (x,))',
        ]
    )

    assert find_non_constant_sql(source) == [1, 2, 3, 4, 5]


def test_db_10_only_sqlite_adapter_imports_sqlite3():
    offenders = [
        str(f.relative_to(APP_DIR))
        for f in sorted(APP_DIR.rglob("*.py"))
        if SQLITE_DIR not in f.parents and imports_sqlite3(f.read_text(encoding="utf-8"))
    ]

    assert offenders == []


def test_db_10_scanner_detects_sqlite3_import():
    assert imports_sqlite3("import sqlite3")
    assert imports_sqlite3("from sqlite3 import connect")
    assert imports_sqlite3("import sqlite3.dbapi2 as db")
    assert not imports_sqlite3("import json")
