"""CLI-01：以指定時間與身分執行（spec §8 M6；M7 評估用）。"""

import json

from app.adapters.cli import main


def test_cli_01_now_and_user_applied(capsys):
    # 刻意不用 FixedClock 的預設 11/24 09:00 與 E001，才分得出是不是真的吃到參數
    code = main(
        ["--user", "E002", "--now", "2026-12-01T10:15:00+08:00", "下週三請特休"],
        env={"LLM_PROVIDER": "fake"},
    )

    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["employee_id"] == "E002"
    assert output["submitted_at"] == "2026-12-01T10:15:00+08:00"
