"""DEC-10：每個 reason code 都有預設的繁中說明（spec §4.4「理由文字」，M10）。"""

import pytest

from app.domain.reason_codes import ReasonCode
from app.domain.reason_messages import ReasonDetail, reason_details


@pytest.mark.parametrize("code", list(ReasonCode), ids=lambda c: c.value)
def test_dec_10_every_code_has_default_message(code):
    # 新增 code 卻忘了加說明 → API 回空訊息或 KeyError
    (detail,) = reason_details((code,), {})

    assert detail.code is code
    assert detail.message.strip()


def test_dec_10_dynamic_message_overrides_default_in_reason_order():
    reasons = (ReasonCode.PARSE_AMBIGUOUS, ReasonCode.INSUFFICIENT_BALANCE)
    messages = {ReasonCode.INSUFFICIENT_BALANCE: "可用餘額不足，差 4 小時"}

    details = reason_details(reasons, messages)

    assert [d.code for d in details] == list(reasons)
    assert details[1] == ReasonDetail(ReasonCode.INSUFFICIENT_BALANCE, "可用餘額不足，差 4 小時")
    assert details[0].message == reason_details((ReasonCode.PARSE_AMBIGUOUS,), {})[0].message
