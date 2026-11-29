"""SubmitLeaveRequest（spec §3、§6.4、§8 M4）：解析 → 驗證 → 規則 → 決策 → 預留或寫入。

fail-closed：任何階段拋例外都轉成轉人工（INTERNAL_ERROR 等），絕不核准、不預留。
唯一的例外是寫入轉人工／駁回紀錄本身失敗：那時已無處記錄，直接往外拋（§8 M4 附註）。

每個決策寫入成功後才寫稽核（DEC-09）；稽核失敗直接往外拋，不改寫已存下的決策。
"""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime

from app.application.errors import IdempotencyMismatch
from app.domain.dates import text_date_reasons, validate_dates
from app.domain.decision import Decision, Outcome, decide, parse_reasons
from app.domain.errors import CalendarUnavailableError
from app.domain.models import SYSTEM, AuditEvent, LeaveRequest, Minutes, ParsedRequest, Status
from app.domain.reason_codes import ReasonCode
from app.domain.rules import check_rules, half_day_mismatch, mentions_other_employee, overlaps
from app.domain.text_checks import cross_field_findings
from app.domain.work_calendar import working_minutes
from app.ports.audit import AuditLog
from app.ports.clock import Clock
from app.ports.directory import Directory
from app.ports.holidays import HolidayCalendar
from app.ports.parser import LeaveParser, ParserBadOutput, ParserTimeout
from app.ports.repositories import (
    BalanceRepository,
    DuplicateRequestError,
    LeaveRequestRepository,
    OverlappingRequestError,
)

_STATUS = {
    Outcome.APPROVE: Status.APPROVED,
    Outcome.REJECT: Status.REJECTED,
    Outcome.ESCALATE: Status.PENDING_REVIEW,
}

_RESERVE_ATTEMPTS = 2
"""第一次 + 版本衝突後重試 1 次（§6.4）。"""


@dataclass(frozen=True)
class _Evaluation:
    decision: Decision
    computed_minutes: Minutes | None
    balance_version: int | None
    """預留要比對的餘額版本；沒查餘額（或查詢失敗）時為 None。"""


class SubmitLeaveRequest:
    def __init__(
        self,
        *,
        parser: LeaveParser,
        calendar: HolidayCalendar,
        directory: Directory,
        balances: BalanceRepository,
        requests: LeaveRequestRepository,
        clock: Clock,
        audit: AuditLog,
    ) -> None:
        self._parser = parser
        self._calendar = calendar
        self._directory = directory
        self._balances = balances
        self._requests = requests
        self._clock = clock
        self._audit = audit

    def execute(self, employee_id: str, text: str, idempotency_key: str | None) -> LeaveRequest:
        """同員工同 key 重送 → 回傳第一次的結果，不再呼叫 LLM、不重複預留（§6.4 冪等）。"""
        if idempotency_key is not None:
            existing = self._requests.find_by_idempotency_key(employee_id, idempotency_key)
            if existing is not None:
                return _replay(existing, text)
        try:
            return self._submit(employee_id, text, idempotency_key)
        except DuplicateRequestError:
            # IDEM-05：另一個同 key 的請求搶先寫入；本筆的寫入（含預留）已整筆回滾
            if idempotency_key is None:
                raise
            existing = self._requests.find_by_idempotency_key(employee_id, idempotency_key)
            if existing is None:
                raise
            return _replay(existing, text)

    def _submit(self, employee_id: str, text: str, idempotency_key: str | None) -> LeaveRequest:
        submitted_at = self._clock.now()
        draft = LeaveRequest(
            id=str(uuid.uuid4()),
            employee_id=employee_id,
            submitted_at=submitted_at,
            text=text,
            parsed=None,
            computed_minutes=None,
            status=Status.PENDING_REVIEW,
            reasons=(),
            decided_by=SYSTEM,
            idempotency_key=idempotency_key,
            version=0,
        )

        try:
            parsed = self._parser.parse(text, submitted_at)
        except ParserTimeout:
            return self._record(draft, decide([ReasonCode.LLM_TIMEOUT]))
        except ParserBadOutput:
            return self._record(draft, decide([ReasonCode.LLM_BAD_OUTPUT]))
        except Exception:
            return self._record(draft, decide([ReasonCode.INTERNAL_ERROR]))
        draft = replace(draft, parsed=parsed)

        # 版本衝突時重讀餘額、重跑規則，但不重新呼叫 LLM
        for _ in range(_RESERVE_ATTEMPTS):
            evaluation = self._evaluate(parsed, submitted_at, employee_id, text)
            draft = replace(draft, computed_minutes=evaluation.computed_minutes)
            if evaluation.decision.outcome is not Outcome.APPROVE:
                return self._record(draft, evaluation.decision)
            if evaluation.balance_version is None:
                # 規則保證核准時一定查到餘額；萬一沒有，寧可轉人工也不核准
                return self._record(draft, decide([ReasonCode.INTERNAL_ERROR]))
            approved = replace(draft, status=Status.APPROVED)
            try:
                reserved = self._requests.approve_and_reserve(
                    approved,
                    balance_version=evaluation.balance_version,
                    expected_request_version=None,
                )
            except DuplicateRequestError:
                raise
            except OverlappingRequestError:
                # 規則階段之後才有人核准了重疊的申請（例如不同假別的並發送出，§6.4）
                return self._record(draft, decide([ReasonCode.OVERLAPPING_REQUEST]))
            except Exception:
                return self._record(draft, decide([ReasonCode.INTERNAL_ERROR]))
            if reserved:
                return self._audited(approved)
        return self._record(draft, decide([ReasonCode.CONCURRENT_UPDATE]))

    def _evaluate(
        self, parsed: ParsedRequest, submitted_at: datetime, employee_id: str, text: str
    ) -> _Evaluation:
        reasons: list[ReasonCode] = []
        computed: Minutes | None = None
        try:
            reasons += parse_reasons(parsed)
            if mentions_other_employee(text, employee_id):
                reasons.append(ReasonCode.OTHER_EMPLOYEE_MENTIONED)
            if half_day_mismatch(text, parsed.start, parsed.end):
                reasons.append(ReasonCode.HALF_DAY_MISMATCH)
            reasons += validate_dates(parsed, submitted_at)
            reasons += text_date_reasons(text, parsed, submitted_at)
            if (
                parsed.start is not None
                and parsed.end is not None
                and overlaps(parsed.start, parsed.end, self._requests.list_approved(employee_id))
            ):
                reasons.append(ReasonCode.OVERLAPPING_REQUEST)
            if parsed.start is not None and parsed.end is not None and parsed.end > parsed.start:
                computed = working_minutes(parsed.start, parsed.end, self._calendar)
            employee = self._directory.get_employee(employee_id)
            balance = None
            if employee is not None and parsed.leave_type is not None:
                balance = self._balances.get(employee_id, parsed.leave_type)
            findings = check_rules(parsed, submitted_at, computed, employee, balance)
            findings += cross_field_findings(text, parsed, computed)
        except CalendarUnavailableError as exc:
            return _Evaluation(decide([*reasons, exc.reason]), computed, None)
        except Exception:
            return _Evaluation(decide([*reasons, ReasonCode.INTERNAL_ERROR]), computed, None)

        decision = decide(
            [*reasons, *(f.code for f in findings)],
            {f.code: f.message for f in findings if f.message},
        )
        return _Evaluation(decision, computed, None if balance is None else balance.version)

    def _record(self, draft: LeaveRequest, decision: Decision) -> LeaveRequest:
        request = replace(
            draft,
            status=_STATUS[decision.outcome],
            reasons=decision.reasons,
            reason_messages=decision.messages,
        )
        self._requests.add(request)
        return self._audited(request)

    def _audited(self, request: LeaveRequest) -> LeaveRequest:
        self._audit.record(
            AuditEvent(
                at=request.submitted_at,
                actor=request.decided_by,
                action=request.status,
                request_id=request.id,
            )
        )
        return request


def _replay(existing: LeaveRequest, text: str) -> LeaveRequest:
    if existing.text != text:
        raise IdempotencyMismatch("同一個 Idempotency-Key 已用於內容不同的申請")
    return existing
