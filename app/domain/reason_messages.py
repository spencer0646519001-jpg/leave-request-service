"""理由文字（spec §4.4「理由文字」，M10）。

申請只存規則階段產生的動態訊息（例「可用餘額不足，差 4 小時」）；其餘 code 用這裡的預設說明。
動態訊息的數字是決策當下的值，事後查看不重算。訊息不放 LLM 原始輸出、例外訊息或其他員工的資料。
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.domain.reason_codes import ReasonCode

DEFAULT_MESSAGES: Mapping[ReasonCode, str] = {
    ReasonCode.PARSE_NO_DATE: "無法從原文判斷請假日期",
    ReasonCode.PARSE_NO_TYPE: "無法判斷假別（只接受特休、病假、事假）",
    ReasonCode.PARSE_AMBIGUOUS: "原文有不明確的地方，需要人工確認",
    ReasonCode.LEAVE_TYPE_MISMATCH: "原文寫的假別與解析出的假別不一致",
    ReasonCode.DATE_UNVERIFIED: "原文的日期說法無法由程式確認",
    ReasonCode.DATE_MISMATCH: "解析出的日期與程式重算的日期不一致",
    ReasonCode.DATE_CONFLICT: "原文中的日期互相矛盾，或不在請假區間內",
    ReasonCode.DATE_IN_PAST: "請假日期早於申請當天",
    ReasonCode.INVALID_RANGE: "結束時間不晚於開始時間",
    ReasonCode.OUTSIDE_WORKING_HOURS: "起訖時間不在上班時段內",
    ReasonCode.CALENDAR_UNAVAILABLE: "請假日期超出已載入的辦公日曆",
    ReasonCode.HOURS_MISMATCH: "填寫的時數與依起訖計算的時數不一致",
    ReasonCode.HALF_DAY_MISMATCH: "原文寫上午／下午半天，起訖卻不是那個半天時段",
    ReasonCode.TIME_MISMATCH: "原文寫的時段、時刻或天數與起訖不一致",
    ReasonCode.ZERO_HOURS: "申請區間內沒有工作時數",
    ReasonCode.INSUFFICIENT_BALANCE: "可用餘額不足",
    ReasonCode.OVERLAPPING_REQUEST: "與已核准的請假時段重疊",
    ReasonCode.CONCURRENT_UPDATE: "同時有其他申請更新餘額，需要人工確認",
    ReasonCode.UNKNOWN_EMPLOYEE: "員工不在名錄中",
    ReasonCode.OTHER_EMPLOYEE_MENTIONED: "原文提到其他員工，需要人工確認",
    ReasonCode.ANNUAL_NOTICE_VIOLATION: "特休需提前 1 天申請",
    ReasonCode.LLM_TIMEOUT: "解析服務逾時，需要人工確認",
    ReasonCode.LLM_BAD_OUTPUT: "解析服務回傳的格式不正確，需要人工確認",
    ReasonCode.INTERNAL_ERROR: "系統發生未預期的錯誤，需要人工確認",
}


@dataclass(frozen=True)
class ReasonDetail:
    code: ReasonCode
    message: str


def reason_details(
    reasons: Iterable[ReasonCode], messages: Mapping[ReasonCode, str]
) -> tuple[ReasonDetail, ...]:
    """依 reasons 的順序配上說明：有動態訊息用動態訊息，否則用預設說明。"""
    return tuple(
        ReasonDetail(code, messages.get(code) or DEFAULT_MESSAGES[code]) for code in reasons
    )
