"""原文與 LLM 結果的交叉檢查（spec §5，M11）：假別、時段、時刻、天數、時數。

程式只偵測原文的關鍵字，和 LLM 的結果對不上就轉人工，不自己解析語意。
"""

import re
import unicodedata
from datetime import datetime, time

from app.domain.dates import TAIPEI
from app.domain.models import LeaveType, Minutes, ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.domain.rules import Finding, _format_hours
from app.domain.work_calendar import WORK_PERIODS

_LEAVE_TYPE_KEYWORDS = {
    "特休": LeaveType.ANNUAL,
    "年假": LeaveType.ANNUAL,
    "病假": LeaveType.SICK,
    "事假": LeaveType.PERSONAL,
}

_PERIODS = {"上午": WORK_PERIODS[0], "早上": WORK_PERIODS[0], "下午": WORK_PERIODS[1]}
_PERIOD = re.compile("|".join(_PERIODS))

_CLOCK = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_COLLOQUIAL_CLOCK = re.compile(
    r"(?:\d{1,2}|十[一二]?|[二三四五六七八九兩]"
    r"|(?<=上午|下午|早上|中午|晚上)\s*一"
    r"|一(?=\s*點(?:半|鐘|到|至|開始|前|後)))\s*點"
)
"""口語時刻只偵測、不換算。

「一點」只有看得出是時刻才算：前面是時段詞，或後面接半／鐘／到／至／開始／前／後。
「有一點不舒服」「早一點下班」不算（Codex review f6dc293：原本只認「一點半」，漏掉「下午一點」）。
"""

_ZH_DIGITS = {c: i for i, c in enumerate("〇一二三四五六七八九")} | {"兩": 2}
_DAYS = re.compile(r"(?<![\d.])(\d+|[一二三四五六七八九十兩]+)\s*(?:個\s*)?天")
"""「N 天」。「半天」不會命中（半不是數字），由上午／下午處理。"""

_HOURS = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:個\s*)?(?:小時|h(?![a-z]))", re.IGNORECASE)

_FULL_DAY_MINUTES = 480


def cross_field_findings(
    text: str, parsed: ParsedRequest, computed_minutes: Minutes | None
) -> tuple[Finding, ...]:
    """起訖為 null（或算不出時數）時只檢查假別：已有 PARSE_NO_DATE。"""
    text = unicodedata.normalize("NFKC", text)
    findings: list[Finding] = []
    if _leave_type_mismatch(text, parsed.leave_type):
        findings.append(Finding(ReasonCode.LEAVE_TYPE_MISMATCH))
    if parsed.start is None or parsed.end is None or computed_minutes is None:
        return tuple(findings)

    start, end = parsed.start.astimezone(TAIPEI), parsed.end.astimezone(TAIPEI)
    time_problems = [
        problem
        for problem in (
            _period_problem(text, start, end),
            _clock_problem(text, start, end),
            _days_problem(text, computed_minutes),
        )
        if problem
    ]
    if time_problems:
        # 一個 code 只存一句理由：多項不符時串在一起
        findings.append(Finding(ReasonCode.TIME_MISMATCH, "；".join(time_problems)))
    if hours_problem := _hours_problem(text, computed_minutes):
        findings.append(Finding(ReasonCode.HOURS_MISMATCH, hours_problem))
    return tuple(findings)


def _leave_type_mismatch(text: str, leave_type: LeaveType | None) -> bool:
    """原文提到的假別不是空的，而且 LLM 的假別不在裡面、或原文提到兩種以上（RULE-15）。

    LLM 沒給假別時不檢查：已有 PARSE_NO_TYPE，同一個成因只報一個 code。
    """
    if leave_type is None:
        return False
    mentioned = {t for keyword, t in _LEAVE_TYPE_KEYWORDS.items() if keyword in text}
    return bool(mentioned) and (leave_type not in mentioned or len(mentioned) > 1)


def _period_problem(text: str, start: datetime, end: datetime) -> str:
    """原文寫上午／早上／下午：起訖要在同一天、整段落在那個時段內（RULE-16）。"""
    words = _PERIOD.findall(text)
    periods = {_PERIODS[w] for w in words}
    if not periods:
        return ""
    if len(periods) > 1:
        return "原文同時寫了上午和下午"
    opens, closes = periods.pop()
    if start.date() == end.date() and opens <= start.time() and end.time() <= closes:
        return ""
    return f"原文寫「{words[0]}」，起訖 {_span(start, end)} 不在 {_hm(opens)}–{_hm(closes)} 內"


def _clock_problem(text: str, start: datetime, end: datetime) -> str:
    """原文的每個 H:MM 都要等於起或訖的時刻；口語時刻只偵測（RULE-17）。"""
    endpoints = {(start.hour, start.minute), (end.hour, end.minute)}
    for match in _CLOCK.finditer(text):
        if (int(match[1]), int(match[2])) not in endpoints:
            return f"原文寫 {match[0]}，起訖是 {_span(start, end)}"
    if colloquial := _COLLOQUIAL_CLOCK.search(text):
        return f"原文寫「{colloquial[0]}」，口語時刻需要人工確認"
    return ""


def _days_problem(text: str, computed_minutes: Minutes) -> str:
    """原文的每個「N 天」都要剛好是 N 個整天（N × 480 分鐘）（RULE-18）。"""
    for match in _DAYS.finditer(text):
        days = _to_int(match[1])
        if days is None or days * _FULL_DAY_MINUTES != computed_minutes:
            return f"原文寫 {match[1]} 天，依起訖計算為 {_format_hours(computed_minutes)} 小時"
    return ""


def _hours_problem(text: str, computed_minutes: Minutes) -> str:
    """原文的每個「N 小時」都要等於計算時數（RULE-19）。"""
    for match in _HOURS.finditer(text):
        stated = float(match[1]) * 60
        if stated != computed_minutes:
            return (
                f"原文寫 {_format_hours(stated)} 小時，"
                f"依起訖計算為 {_format_hours(computed_minutes)} 小時"
            )
    return ""


def _to_int(number: str) -> int | None:
    """阿拉伯數字或中文一～九十九（含「兩」）；認不得回傳 None（寧可轉人工）。"""
    if number.isdigit():
        return int(number)
    tens, sep, ones = number.partition("十")
    if not sep:
        return _ZH_DIGITS.get(number) if len(number) == 1 else None
    if len(tens) > 1 or len(ones) > 1:
        return None
    high = _ZH_DIGITS.get(tens, 1 if not tens else None)
    low = _ZH_DIGITS.get(ones, 0 if not ones else None)
    return None if high is None or low is None else high * 10 + low


def _hm(at: time) -> str:
    return at.strftime("%H:%M")


def _span(start: datetime, end: datetime) -> str:
    if start.date() == end.date():
        return f"{_hm(start.time())}–{_hm(end.time())}"
    return f"{start:%m/%d %H:%M}–{end:%m/%d %H:%M}"
