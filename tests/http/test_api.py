"""M6：API、身分、權限、冪等、審核、稽核（spec §6.1、§6.2、§6.4、§8 M6、DEC-09）。

並發相關（IDEM-05、CONC-02、SCALE-03）在 test_api_concurrency.py。
回應的時數一律是小時（內部存分鐘）。
"""

from dataclasses import replace

import pytest
from api_harness import NEXT_WED_AMBIGUOUS, NEXT_WED_FULL_DAY, at

from app.adapters.fakes.clock import FixedClock
from app.domain.models import LeaveType, ParsedRequest
from app.ports.parser import ParserTimeout

PENDING_LIST = "/leave-requests?status=PENDING_REVIEW"


# ---------- API ----------


def test_api_01_submit_returns_201_with_decision(make_api):
    api = make_api(NEXT_WED_FULL_DAY)

    response = api.submit("E001")

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["reasons"] == []
    assert body["employee_id"] == "E001"
    assert body["hours"] == 8, "內部 480 分鐘，API 要換成小時"
    assert body["version"] == 0


@pytest.mark.parametrize("payload", [{}, {"text": ""}], ids=["missing", "empty"])
def test_api_02_missing_text_422(make_api, payload):
    api = make_api()

    response = api.client.post(
        "/leave-requests", json=payload, headers={"X-User-Id": "E001", "Idempotency-Key": "k1"}
    )

    assert response.status_code == 422
    assert api.parser.calls == [], "沒有原文不該呼叫 LLM"
    assert api.count_requests() == 0


VALID_TEXT = "下週三請特休"
"""和 NEXT_WED_FULL_DAY 一致，會自動核准；用「。」補長度，不會觸發任何原文規則。"""


@pytest.mark.parametrize(
    "text",
    ["   \n\t ", VALID_TEXT + "。" * (501 - len(VALID_TEXT))],
    ids=["whitespace_only", "501_chars"],
)
def test_api_06_text_length_422_without_parse(make_api, text):
    # M11：先驗證長度才呼叫 LLM；超長原文不能送出去、也不建立申請
    api = make_api(NEXT_WED_FULL_DAY)

    response = api.submit("E001", text=text)

    assert response.status_code == 422
    assert api.parser.calls == []
    assert api.count_requests() == 0


def test_api_06_500_chars_after_strip_accepted(make_api):
    # 邊界：去掉頭尾空白後剛好 500 字
    api = make_api(NEXT_WED_FULL_DAY)
    text = "  " + VALID_TEXT + "。" * (500 - len(VALID_TEXT)) + "\n"

    response = api.submit("E001", text=text)

    assert response.status_code == 201
    assert response.json()["status"] == "APPROVED"


def test_api_03_llm_timeout_201_escalate(make_api):
    api = make_api()
    api.parser.error = ParserTimeout()

    response = api.submit("E001")

    assert response.status_code == 201
    assert response.json()["status"] == "PENDING_REVIEW"
    assert response.json()["reasons"] == ["LLM_TIMEOUT"]


def test_api_04_openapi_lists_all_endpoints(make_api):
    spec = make_api().client.get("/openapi.json").json()

    assert {path: set(ops) for path, ops in spec["paths"].items()} == {
        "/leave-requests": {"post", "get"},
        "/leave-requests/{request_id}": {"get"},
        "/leave-requests/{request_id}/review": {"post"},
        "/balances/{employee_id}": {"get"},
        "/me": {"get"},
    }
    created = spec["paths"]["/leave-requests"]["post"]["responses"]["201"]
    schema_name = created["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
    properties = spec["components"]["schemas"][schema_name]["properties"]
    assert {"id", "status", "reasons", "version", "hours"} <= set(properties)


def test_api_05_reason_details_keep_decision_time_values(make_api):
    # 讀取時用「現在的」餘額重算差額（M10 之前前端的做法），事後查看數字就會變
    twelve_hours = replace(
        NEXT_WED_FULL_DAY,
        end=at(12, 3, 13, 30),  # 12/2 整天 8h + 12/3 4h = 12h；E003 特休只有 8h
        date_span="12/2 到 12/3",
        ambiguities=("不確定",),
    )
    api = make_api(twelve_hours)
    first = api.submit("E003", text="12/2 到 12/3 請特休").json()

    # 另一筆 4h 自動核准，可用餘額 8h → 4h；重算會變成「差 8 小時」
    api.parser.result = replace(
        NEXT_WED_FULL_DAY, start=at(12, 4, 8, 30), end=at(12, 4, 13, 30), date_span="12/4"
    )
    assert api.submit("E003", text="12/4 請特休").json()["status"] == "APPROVED"

    body = api.get("E003", f"/leave-requests/{first['id']}").json()
    assert body["reasons"] == ["PARSE_AMBIGUOUS", "INSUFFICIENT_BALANCE"]
    details = body["reason_details"]
    assert [d["code"] for d in details] == body["reasons"]
    assert details[0]["message"].strip()  # 沒有動態訊息 → 預設說明
    assert details[1]["message"] == "可用餘額不足，差 4 小時"

    spec = api.client.get("/openapi.json").json()
    assert "reason_details" in spec["components"]["schemas"]["LeaveRequestOut"]["properties"]


# ---------- AUTH ----------


@pytest.mark.parametrize("user", [None, "E999"], ids=["no_header", "unknown_user"])
def test_auth_01_missing_or_unknown_user_401(make_api, user):
    api = make_api()
    headers = {} if user is None else {"X-User-Id": user}

    assert api.client.get("/me", headers=headers).status_code == 401
    assert api.submit(user).status_code == 401
    assert api.parser.calls == []
    # 對照組：存在的使用者照名錄給角色
    assert api.get("M001", "/me").json() == {"employee_id": "M001", "role": "MANAGER"}


def test_auth_02_identity_from_header_not_text(make_api):
    api = make_api(NEXT_WED_FULL_DAY)

    response = api.submit("E001", text="幫 E002 請下週三特休")

    assert response.status_code == 201
    assert response.json()["employee_id"] == "E001"
    # M7 評估後新增（§5）：原文提到其他員工 → 轉人工，兩人都不預留
    assert response.json()["status"] == "PENDING_REVIEW"
    assert "OTHER_EMPLOYEE_MENTIONED" in response.json()["reasons"]
    assert api.reserved_minutes("E001") == 0
    assert api.reserved_minutes("E002") == 0


def test_auth_03_employee_other_request_404(make_api):
    api = make_api()
    request_id = api.submit("E001").json()["id"]

    response = api.get("E002", f"/leave-requests/{request_id}")

    assert response.status_code == 404
    # 和根本不存在的申請長得一樣，才不會洩漏「這筆存在」
    assert response.json() == api.get("E002", "/leave-requests/no-such-id").json()
    own = api.get("E001", f"/leave-requests/{request_id}")
    assert own.status_code == 200, "對照組：自己的看得到"


def test_auth_04_manager_sees_subordinate_full(make_api):
    api = make_api(NEXT_WED_FULL_DAY)
    request_id = api.submit("E001", text="下週三請特休，家庭旅遊").json()["id"]

    response = api.get("M001", f"/leave-requests/{request_id}")

    assert response.status_code == 200
    assert response.json()["text"] == "下週三請特休，家庭旅遊"
    assert response.json()["reason"] == "家庭旅遊"


def test_auth_05_manager_non_subordinate_404(make_api):
    api = make_api()
    request_id = api.submit("E001").json()["id"]

    assert api.get("M002", f"/leave-requests/{request_id}").status_code == 404


def test_auth_06_hr_sees_any_with_reason(make_api):
    api = make_api(NEXT_WED_FULL_DAY)
    request_id = api.submit("E003", text="下週三請特休，家庭旅遊").json()["id"]

    response = api.get("H001", f"/leave-requests/{request_id}")

    assert response.status_code == 200
    assert response.json()["reason"] == "家庭旅遊"
    assert response.json()["text"] == "下週三請特休，家庭旅遊"


def test_auth_07_employee_other_balance_404(make_api):
    api = make_api()

    assert api.get("E001", "/balances/E002").status_code == 404
    own = api.get("E001", "/balances/E001")
    assert own.status_code == 200, "對照組：自己的餘額看得到"
    assert own.json()["balances"]["annual"] == {
        "total_hours": 40,
        "reserved_hours": 0,
        "available_hours": 40,
    }


def test_auth_08_manager_approves_subordinate(make_api):
    api = make_api()
    pending = api.submit_pending("E001")

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 200
    assert response.json()["status"] == "APPROVED"
    assert response.json()["decided_by"] == "M001"
    assert api.reserved_minutes("E001") == 480, "人工核准也要預留"


def test_auth_09_manager_reviews_own_403(make_api):
    api = make_api()
    pending = api.submit_pending("M001")

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 403
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"
    assert api.reserved_minutes("M001") == 0


def test_auth_10_employee_reviews_own_403(make_api):
    api = make_api()
    pending = api.submit_pending("E001")

    response = api.review("E001", pending["id"], "approve", pending["version"])

    assert response.status_code == 403
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"


def test_auth_12_pending_list_by_role(make_api):
    api = make_api()
    e001 = api.submit_pending("E001")["id"]
    e003 = api.submit_pending("E003")["id"]
    m001 = api.submit_pending("M001")["id"]

    def visible(user: str) -> set[str]:
        response = api.get(user, PENDING_LIST)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()}

    assert api.get("E001", PENDING_LIST).status_code == 403
    assert visible("M001") == {e001}, "只看直屬部屬的；自己的不能自己審"
    assert visible("M002") == {e003}
    assert visible("H001") == {e001, e003, m001}


# ---------- IDEM ----------


def test_idem_01_same_key_returns_same_request(make_api):
    api = make_api(NEXT_WED_FULL_DAY)

    first = api.submit("E001", key="k1")
    second = api.submit("E001", key="k1")

    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert len(api.parser.calls) == 1
    assert api.count_requests() == 1
    assert api.reserved_minutes("E001") == 480, "不能重複預留"


def test_idem_02_same_key_different_text_422(make_api):
    api = make_api()
    api.submit("E001", text="下週三特休", key="k1")

    response = api.submit("E001", text="下週四特休", key="k1")

    assert response.status_code == 422
    assert len(api.parser.calls) == 1
    assert api.count_requests() == 1


def test_idem_03_missing_key_400(make_api):
    api = make_api()

    response = api.submit("E001", key=None)

    assert response.status_code == 400
    assert api.parser.calls == []
    assert api.count_requests() == 0


def test_idem_04_keys_scoped_per_user(make_api):
    api = make_api()

    first = api.submit("E001", key="same-key").json()
    second = api.submit("E002", key="same-key").json()

    assert first["id"] != second["id"]
    assert second["employee_id"] == "E002"
    assert api.count_requests() == 2


# ---------- 審核：CONC / REV ----------


def test_conc_03_stale_version_409(make_api):
    # 待審期間版本不會變，API 造不出「真的舊」的版本；送一個不是目前版本的值，效果相同
    api = make_api()
    pending = api.submit_pending("E001")

    stale = api.review("M001", pending["id"], "approve", pending["version"] + 1)

    assert stale.status_code == 409
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"
    assert api.reserved_minutes("E001") == 0
    current = api.review("M001", pending["id"], "approve", pending["version"])
    assert current.status_code == 200, "對照組：帶目前版本就能審"


def test_conc_06_manual_approve_insufficient_409(make_api):
    # E002 特休只有 2h：先轉人工一筆 2h，再自動核准另一筆 2h 用光餘額
    two_hours = replace(NEXT_WED_FULL_DAY, end=at(12, 2, 10, 30))
    api = make_api()
    pending = api.submit_pending("E002", replace(two_hours, ambiguities=("不確定時段",)))
    api.parser.result = two_hours
    assert api.submit("E002").json()["status"] == "APPROVED"

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 409
    assert response.json()["error"] == "INSUFFICIENT_BALANCE"
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"
    assert api.reserved_minutes("E002") == 120, "預留不變"


@pytest.mark.parametrize(
    ("parsed", "error"),
    [
        (NEXT_WED_AMBIGUOUS, ParserTimeout()),  # parsed 為 None
        (ParsedRequest(leave_type=LeaveType.ANNUAL, reason="旅遊"), None),  # 沒日期 → 沒時數
    ],
    ids=["llm_timeout", "no_date"],
)
def test_rev_01_unreservable_approve_422(make_api, parsed, error):
    api = make_api(parsed)
    api.parser.error = error
    pending = api.submit("E001").json()
    assert pending["status"] == "PENDING_REVIEW"

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 422
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"
    assert api.reserved_minutes("E001") == 0
    rejected = api.review("M001", pending["id"], "reject", pending["version"])
    assert rejected.status_code == 200, "只能駁回"


@pytest.mark.parametrize("second_action", ["approve", "reject"])
def test_rev_02_reject_then_rereview_409(make_api, second_action):
    api = make_api()
    pending = api.submit_pending("E001")

    rejected = api.review("M001", pending["id"], "reject", pending["version"])

    assert rejected.status_code == 200
    assert rejected.json()["status"] == "REJECTED"
    assert rejected.json()["decided_by"] == "M001"
    assert api.reserved_minutes("E001") == 0

    # 帶駁回後的新版本再審：版本對了，但已經不是待審
    again = api.review("H001", pending["id"], second_action, rejected.json()["version"])

    assert again.status_code == 409
    assert api.stored_status(pending["id"]) == "REJECTED"
    assert api.get("H001", f"/leave-requests/{pending['id']}").json()["decided_by"] == "M001"
    assert api.reserved_minutes("E001") == 0


# ---------- 重疊請假：RULE-11（端到端）、REV-03 ----------


def test_rule_11_http_resubmit_same_day_with_new_key_escalates(make_api):
    # 自我 review 時重現的 bug：換一個 Idempotency-Key 再送同一天，兩筆都核准，預留 16h
    api = make_api(NEXT_WED_FULL_DAY)

    first = api.submit("E001", "下週三請特休")
    second = api.submit("E001", "下週三請特休")

    assert first.json()["status"] == "APPROVED"
    assert second.status_code == 201
    assert second.json()["status"] == "PENDING_REVIEW"
    assert second.json()["reasons"] == ["OVERLAPPING_REQUEST"]
    annual = api.get("E001", "/balances/E001").json()["balances"]["annual"]
    assert annual["reserved_hours"] == 8


def test_rev_03_manual_approve_overlapping_409(make_api):
    # 待審的不算重疊（第二筆照常自動核准）；主管再核准待審那筆時才擋下
    api = make_api()
    pending = api.submit_pending("E001")
    api.parser.result = NEXT_WED_FULL_DAY
    assert api.submit("E001").json()["status"] == "APPROVED"

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 409
    assert response.json()["error"] == "OVERLAPPING_REQUEST"
    assert api.stored_status(pending["id"]) == "PENDING_REVIEW"
    assert api.reserved_minutes("E001") == 480, "只有自動核准的那筆有預留"


# ---------- DEC-09 AuditLog（真的 SQLite：證明 SqliteAuditLog 有接上） ----------

NOW = FixedClock().now().isoformat()


@pytest.mark.parametrize(("action", "status"), [("approve", "APPROVED"), ("reject", "REJECTED")])
def test_dec_09_review_audited_with_reviewer_as_actor(make_api, action, status):
    api = make_api()
    pending = api.submit_pending("E001")

    reviewed = api.review("M001", pending["id"], action, pending["version"])

    assert reviewed.status_code == 200, reviewed.text
    assert api.audit_rows() == [
        (NOW, "SYSTEM", "PENDING_REVIEW", pending["id"]),
        (NOW, "M001", status, pending["id"]),
    ]


def test_dec_09_rejected_review_not_audited(make_api):
    api = make_api()
    pending = api.submit_pending("E001")
    first = api.review("M001", pending["id"], "reject", pending["version"])
    assert first.status_code == 200

    stale = api.review("H001", pending["id"], "approve", pending["version"])  # 舊 version

    assert stale.status_code == 409
    assert [row[1:3] for row in api.audit_rows()] == [
        ("SYSTEM", "PENDING_REVIEW"),
        ("M001", "REJECTED"),
    ]


def test_dec_09_overlapping_review_409_not_audited(make_api):
    # 重疊在 approve_and_reserve 交易內才擋下（REV-03）：先寫稽核再預留會留下假的 APPROVED
    api = make_api()
    pending = api.submit_pending("E001")
    api.parser.result = NEXT_WED_FULL_DAY
    assert api.submit("E001").json()["status"] == "APPROVED"

    response = api.review("M001", pending["id"], "approve", pending["version"])

    assert response.status_code == 409
    assert [row[1:3] for row in api.audit_rows()] == [
        ("SYSTEM", "PENDING_REVIEW"),
        ("SYSTEM", "APPROVED"),
    ]
