"""日期重算與驗證（spec §5）：程式依 date_span 自己算日期，不相信 LLM 算的。"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.domain.models import ParsedRequest
from app.domain.reason_codes import ReasonCode
from app.domain.work_calendar import WORK_PERIODS

TAIPEI = ZoneInfo("Asia/Taipei")

WEEKDAYS = "一二三四五六日"
RELATIVE_DAYS = {"今天": 0, "明天": 1, "後天": 2}

_PHRASES = (
    r"(?P<relative>今天|明天|後天)"
    rf"|(?P<week>這|下)週(?P<weekday>[{WEEKDAYS}])"
    r"|(?<!\d)(?P<m1>\d{1,2})/(?P<d1>\d{1,2})(?!\d)"
    r"|(?<!\d)(?P<m2>\d{1,2})月(?P<d2>\d{1,2})日"
)
"""可重算語法（§5）。date_span 的重算與原文掃描共用這一份。"""

PHRASE = re.compile(rf"\s*(?:{_PHRASES})\s*")
TEXT_DATE = re.compile(_PHRASES)
RANGE_SEPARATOR = re.compile(r"[到至]")
_WHITESPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """NFKC（全形轉半形）並移除所有空白；原文和 date_span 用同一個函式（§5，M10）。"""
    return _WHITESPACE.sub("", unicodedata.normalize("NFKC", text))


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date


def resolve_span(span: str, today: date) -> DateRange | ReasonCode:
    """把 date_span 重算成日期區間；認不得 → DATE_UNVERIFIED，說法互相矛盾 → DATE_CONFLICT。"""
    parts = RANGE_SEPARATOR.split(normalize(span))
    if len(parts) > 2:
        return ReasonCode.DATE_UNVERIFIED
    days = [_resolve_single(part, today) for part in parts]
    for failure in (ReasonCode.DATE_UNVERIFIED, ReasonCode.DATE_CONFLICT):
        if failure in days:
            return failure
    return DateRange(start=days[0], end=days[-1])


def validate_dates(parsed: ParsedRequest, submitted_at: datetime) -> tuple[ReasonCode, ...]:
    """回傳所有符合的日期 reason；沒有問題時回傳 ()。優先順序由決策層決定。"""
    today = submitted_at.astimezone(TAIPEI).date()
    reasons: list[ReasonCode] = []

    resolved: DateRange | ReasonCode = ReasonCode.DATE_UNVERIFIED
    if parsed.date_span is not None:
        resolved = resolve_span(parsed.date_span, today)
    if isinstance(resolved, ReasonCode):
        reasons.append(resolved)

    if parsed.start is None or parsed.end is None:
        reasons.append(ReasonCode.PARSE_NO_DATE)
        return tuple(reasons)

    start_day = parsed.start.astimezone(TAIPEI).date()
    end_day = parsed.end.astimezone(TAIPEI).date()
    if parsed.end <= parsed.start:
        reasons.append(ReasonCode.INVALID_RANGE)
    if not (_in_working_hours(parsed.start) and _in_working_hours(parsed.end)):
        reasons.append(ReasonCode.OUTSIDE_WORKING_HOURS)
    if start_day < today:
        reasons.append(ReasonCode.DATE_IN_PAST)
    if isinstance(resolved, DateRange) and resolved != DateRange(start=start_day, end=end_day):
        reasons.append(ReasonCode.DATE_MISMATCH)

    return tuple(reasons)


def text_date_reasons(
    text: str, parsed: ParsedRequest, submitted_at: datetime
) -> tuple[ReasonCode, ...]:
    """§5 原文檢查（不靠 LLM 抄的 date_span 是否可信）。

    - span 每一段正規化後都必須是原文的子字串，否則 DATE_UNVERIFIED（M10 外部審閱）。
    - 原文中的日期不在 start～end 的日期範圍內 → DATE_CONFLICT（M7 評估 H03）。
      認得語法、卻不是存在的日期（例 2/30）也算，寧可轉人工。
    起訖為 null 時仍檢查 span 出處（比照 DATE-18），只略過需要日期範圍的原文掃描。
    """
    reasons: list[ReasonCode] = []
    if parsed.date_span is not None and not _span_in_text(parsed.date_span, text):
        reasons.append(ReasonCode.DATE_UNVERIFIED)
    if parsed.start is None or parsed.end is None:
        return tuple(reasons)
    today = submitted_at.astimezone(TAIPEI).date()
    first = parsed.start.astimezone(TAIPEI).date()
    last = parsed.end.astimezone(TAIPEI).date()
    for match in TEXT_DATE.finditer(unicodedata.normalize("NFKC", text)):
        day = _phrase_to_date(match, today)
        if day is None or not first <= day <= last:
            reasons.append(ReasonCode.DATE_CONFLICT)
            break
    return tuple(reasons)


def _span_in_text(span: str, text: str) -> bool:
    """逐段比對：原文寫「至」、LLM 寫「到」也算同一段區間。"""
    haystack = normalize(text)
    return all(part in haystack for part in RANGE_SEPARATOR.split(normalize(span)))


def _in_working_hours(at: datetime) -> bool:
    """台北時間落在任一上班時段內（含端點）。例：00:00 起訖會讓當天工時為 0（M7 評估 H06）。"""
    clock = at.astimezone(TAIPEI).time()
    return any(opens <= clock <= closes for opens, closes in WORK_PERIODS)


def _resolve_single(text: str, today: date) -> date | ReasonCode:
    """一段（不含「到／至」）裡可以有多個說法，全部指向同一天才算數。"""
    days: set[date] = set()
    pos = 0
    while pos < len(text):
        match = PHRASE.match(text, pos)
        if match is None:
            return ReasonCode.DATE_UNVERIFIED
        day = _phrase_to_date(match, today)
        if day is None:
            return ReasonCode.DATE_UNVERIFIED
        days.add(day)
        pos = match.end()
    if not days:
        return ReasonCode.DATE_UNVERIFIED
    if len(days) > 1:
        return ReasonCode.DATE_CONFLICT
    return days.pop()


def _phrase_to_date(match: re.Match[str], today: date) -> date | None:
    if match["relative"]:
        return today + timedelta(days=RELATIVE_DAYS[match["relative"]])
    if match["week"]:
        monday = today - timedelta(days=today.weekday())
        weeks_ahead = 1 if match["week"] == "下" else 0
        return monday + timedelta(weeks=weeks_ahead, days=WEEKDAYS.index(match["weekday"]))
    month = int(match["m1"] or match["m2"])
    day = int(match["d1"] or match["d2"])
    return _nearest_future(month, day, today)


def _nearest_future(month: int, day: int, today: date) -> date | None:
    """無年份的日期推最近的未來日期；申請當天算當天。不存在的日期回傳 None。"""
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if candidate >= today:
            return candidate
    return None
