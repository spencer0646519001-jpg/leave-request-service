"""建立種子資料庫（spec §6.5.7）。資料來自 app/adapters/fakes/seed.py（§4.3）。

資料庫路徑由環境變數 DATABASE_PATH 決定；檔案已存在時拒絕覆寫。

    DATABASE_PATH=leave.db uv run python -m scripts.seed
"""

import os
import sys
from contextlib import closing

from app.adapters.fakes.seed import BALANCES, EMPLOYEES
from app.adapters.sqlite.connection import init_db, open_db, seed


def main() -> None:
    path = os.environ.get("DATABASE_PATH")
    if not path:
        sys.exit("請設定 DATABASE_PATH，例如 DATABASE_PATH=leave.db")
    try:
        init_db(path)
    except FileExistsError as e:
        sys.exit(str(e))
    with closing(open_db(path)) as conn:
        seed(conn, EMPLOYEES, BALANCES)
    print(f"已建立 {path}：{len(EMPLOYEES)} 位員工、{len(BALANCES)} 筆餘額")


if __name__ == "__main__":
    main()
