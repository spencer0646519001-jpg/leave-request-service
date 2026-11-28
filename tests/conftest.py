"""pytest 的暫存檔放在專案內的 .pytest_tmp/，不用系統 Temp。

Windows 上系統 Temp 的 pytest-of-<user> 權限壞掉時，
所有用到 tmp_path 的測試都會在 setup 階段 ERROR。
這裡只改 temproot（不用 --basetemp）：pytest 仍會替每次執行建立獨立編號的資料夾，
同時跑兩個 pytest 不會互相清掉對方的暫存檔。已經設定 PYTEST_DEBUG_TEMPROOT 時以外部設定為準。
"""

import os
from pathlib import Path

_TEMPROOT = Path(__file__).resolve().parents[1] / ".pytest_tmp"

if "PYTEST_DEBUG_TEMPROOT" not in os.environ:
    _TEMPROOT.mkdir(exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(_TEMPROOT)
