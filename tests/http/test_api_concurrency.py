"""IDEM-05、CONC-02、SCALE-03：真的執行緒 + SQLite 檔案 DB（spec §6.4、§7、§8 M6）。"""

import random
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from api_harness import NEXT_WED_FULL_DAY, ApiWorld, seeded_db

from app.adapters.fakes.parser import FakeParser
from app.adapters.fakes.seed import EMPLOYEES
from app.adapters.sqlite.connection import connect


class GatedParser(FakeParser):
    """每個 parse 呼叫都等到 parties 個呼叫同時進來才回傳：保證它們都已經查過冪等 key、都沒查到。"""

    def __init__(self, parties: int):
        super().__init__(NEXT_WED_FULL_DAY)
        self._barrier = threading.Barrier(parties, timeout=5)

    def parse(self, text, submitted_at):
        result = super().parse(text, submitted_at)
        try:
            self._barrier.wait()
        except threading.BrokenBarrierError:
            pass  # 實作若自己序列化、只呼叫一次 LLM，也算正確，不在這裡卡死
        return result


def test_idem_05_concurrent_same_key_one_row(tmp_path: Path):
    db = seeded_db(tmp_path / "leave.db")
    api = ApiWorld(db, NEXT_WED_FULL_DAY, parser=GatedParser(parties=2))

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: api.submit("E001", key="same-key"), range(2)))

    assert [r.status_code for r in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert api.count_requests() == 1
    assert api.reserved_minutes("E001") == 480, "後到的那筆預留必須回滾"


def test_conc_02_concurrent_review_one_409(make_api):
    api = make_api()
    pending = api.submit_pending("E001")
    barrier = threading.Barrier(2, timeout=5)

    def review(user: str) -> int:
        barrier.wait()
        return api.review(user, pending["id"], "approve", pending["version"]).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(review, ["M001", "H001"]))

    assert codes == [200, 409]
    assert api.stored_status(pending["id"]) == "APPROVED"
    assert api.reserved_minutes("E001") == 480, "只能預留一次"


def test_scale_03_50_concurrent_posts(make_api):
    rng = random.Random(20261124)
    users = [rng.choice(EMPLOYEES).id for _ in range(50)]
    api = make_api(NEXT_WED_FULL_DAY)

    with ThreadPoolExecutor(max_workers=50) as pool:
        responses = list(pool.map(api.submit, users))

    assert [r.text for r in responses if r.status_code != 201] == []
    assert api.count_requests() == 50
    with closing(connect(api.db)) as conn:
        approved = dict(
            conn.execute(
                "SELECT employee_id, sum(computed_minutes) FROM leave_requests"
                " WHERE status = 'APPROVED' GROUP BY employee_id"
            ).fetchall()
        )
        balances = conn.execute(
            "SELECT employee_id, balance_minutes, reserved_minutes FROM balances"
            " WHERE leave_type = 'annual'"
        ).fetchall()
    for employee_id, total, reserved in balances:
        assert reserved <= total, employee_id
        # 比「不超額」更嚴：預留的時數必須剛好等於核准申請的時數，沒有遺失也沒有多扣
        assert reserved == approved.get(employee_id, 0), employee_id
