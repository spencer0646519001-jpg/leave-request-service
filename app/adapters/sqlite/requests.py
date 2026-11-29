import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime
from pathlib import Path

from app.adapters.sqlite.connection import connect, connect_readonly, transaction
from app.domain.models import LeaveRequest, LeaveType, Minutes, ParsedRequest, Status
from app.domain.reason_codes import ReasonCode
from app.domain.rules import overlaps
from app.ports.repositories import DuplicateRequestError, OverlappingRequestError

_DUPLICATE_KEY = (
    "UNIQUE constraint failed: leave_requests.employee_id, leave_requests.idempotency_key"
)


class SqliteRequestRepo:
    """每次操作開自己的連線，執行緒之間不共用連線。

    readonly=True 時用唯讀連線（GET 端點，DB-16），任何寫入都會被 SQLite 拒絕。
    """

    def __init__(self, path: Path | str, *, readonly: bool = False) -> None:
        self._path = Path(path)
        self._connect = connect_readonly if readonly else connect

    def add(self, request: LeaveRequest) -> None:
        try:
            with closing(self._connect(self._path)) as conn, transaction(conn):
                _insert(conn, request)
        except sqlite3.IntegrityError as exc:
            _raise_if_duplicate(exc)
            raise

    def get(self, request_id: str) -> LeaveRequest | None:
        with closing(self._connect(self._path)) as conn:
            row = conn.execute(
                "SELECT id, employee_id, submitted_at, text, parsed_json, computed_minutes,"
                " status, reasons_json, reason_messages_json, decided_by, idempotency_key, version"
                " FROM leave_requests WHERE id = ?",
                (request_id,),
            ).fetchone()
        return None if row is None else _to_request(row)

    def find_by_idempotency_key(self, employee_id: str, key: str) -> LeaveRequest | None:
        with closing(self._connect(self._path)) as conn:
            row = conn.execute(
                "SELECT id, employee_id, submitted_at, text, parsed_json, computed_minutes,"
                " status, reasons_json, reason_messages_json, decided_by, idempotency_key, version"
                " FROM leave_requests WHERE employee_id = ? AND idempotency_key = ?",
                (employee_id, key),
            ).fetchone()
        return None if row is None else _to_request(row)

    def update(self, request: LeaveRequest, expected_version: int) -> bool:
        with closing(self._connect(self._path)) as conn, transaction(conn):
            cursor = conn.execute(
                "UPDATE leave_requests"
                " SET parsed_json = ?, computed_minutes = ?, status = ?, reasons_json = ?,"
                " reason_messages_json = ?, decided_by = ?, version = version + 1"
                " WHERE id = ? AND version = ?",
                (
                    _dump_parsed(request.parsed),
                    request.computed_minutes,
                    request.status.value,
                    _dump_reasons(request.reasons),
                    _dump_messages(request.reason_messages),
                    request.decided_by,
                    request.id,
                    expected_version,
                ),
            )
            return cursor.rowcount == 1

    def approve_and_reserve(
        self, request: LeaveRequest, *, balance_version: int, expected_request_version: int | None
    ) -> bool:
        leave_type, minutes = request.reservation()
        try:
            with closing(self._connect(self._path)) as conn, transaction(conn):
                # 審核：先確認申請仍是待審、版本相符。已被別人核准是版本衝突，
                # 不能先撞到重疊檢查或餘額 CHECK（CONC-08）
                if expected_request_version is not None and not _is_pending_at(
                    conn, request.id, expected_request_version
                ):
                    raise _VersionConflict
                # BEGIN IMMEDIATE 已拿到寫入鎖：這裡讀到的已核准申請，交易結束前不會變（§6.4）
                parsed = request.parsed
                if overlaps(parsed.start, parsed.end, _approved_of(conn, request.employee_id)):
                    raise OverlappingRequestError(request.id)
                reserved = conn.execute(
                    "UPDATE balances"
                    " SET reserved_minutes = reserved_minutes + ?, version = version + 1"
                    " WHERE employee_id = ? AND leave_type = ? AND version = ?",
                    (minutes, request.employee_id, leave_type.value, balance_version),
                )
                if reserved.rowcount != 1:
                    raise _VersionConflict
                if expected_request_version is None:
                    _insert(conn, request)
                    return True
                approved = conn.execute(
                    "UPDATE leave_requests"
                    " SET parsed_json = ?, computed_minutes = ?, status = ?, reasons_json = ?,"
                    " reason_messages_json = ?, decided_by = ?, version = version + 1"
                    " WHERE id = ? AND version = ? AND status = 'PENDING_REVIEW'",
                    (
                        _dump_parsed(request.parsed),
                        request.computed_minutes,
                        request.status.value,
                        _dump_reasons(request.reasons),
                        _dump_messages(request.reason_messages),
                        request.decided_by,
                        request.id,
                        expected_request_version,
                    ),
                )
                if approved.rowcount != 1:
                    raise _VersionConflict
                return True
        except _VersionConflict:
            return False  # transaction() 已經 ROLLBACK
        except sqlite3.IntegrityError as exc:
            _raise_if_duplicate(exc)  # 預留也已一併 ROLLBACK
            raise

    def list_pending(self) -> list[LeaveRequest]:
        with closing(self._connect(self._path)) as conn:
            rows = conn.execute(
                "SELECT id, employee_id, submitted_at, text, parsed_json, computed_minutes,"
                " status, reasons_json, reason_messages_json, decided_by, idempotency_key, version"
                " FROM leave_requests WHERE status = 'PENDING_REVIEW'"
            ).fetchall()
        # submitted_at 可能帶不同時區，用 datetime 排序，不用字串排序
        return sorted((_to_request(r) for r in rows), key=lambda r: r.submitted_at)

    def list_approved(self, employee_id: str) -> list[LeaveRequest]:
        with closing(self._connect(self._path)) as conn:
            return _approved_of(conn, employee_id)


def _is_pending_at(conn: sqlite3.Connection, request_id: str, version: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM leave_requests WHERE id = ? AND version = ? AND status = 'PENDING_REVIEW'",
        (request_id, version),
    ).fetchone()
    return row is not None


def _approved_of(conn: sqlite3.Connection, employee_id: str) -> list[LeaveRequest]:
    rows = conn.execute(
        "SELECT id, employee_id, submitted_at, text, parsed_json, computed_minutes,"
        " status, reasons_json, reason_messages_json, decided_by, idempotency_key, version"
        " FROM leave_requests WHERE employee_id = ? AND status = 'APPROVED'",
        (employee_id,),
    ).fetchall()
    return [_to_request(r) for r in rows]


class _VersionConflict(Exception):
    """樂觀鎖影響 0 列：拋出來讓 transaction() 回滾，再在外層轉成 False。"""


def _raise_if_duplicate(exc: sqlite3.IntegrityError) -> None:
    if _DUPLICATE_KEY in str(exc):
        raise DuplicateRequestError(str(exc)) from exc


def _insert(conn: sqlite3.Connection, request: LeaveRequest) -> None:
    conn.execute(
        "INSERT INTO leave_requests"
        " (id, employee_id, submitted_at, text, parsed_json, computed_minutes,"
        " status, reasons_json, reason_messages_json, decided_by, idempotency_key, version)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            request.id,
            request.employee_id,
            request.submitted_at.isoformat(),
            request.text,
            _dump_parsed(request.parsed),
            request.computed_minutes,
            request.status.value,
            _dump_reasons(request.reasons),
            _dump_messages(request.reason_messages),
            request.decided_by,
            request.idempotency_key,
            request.version,
        ),
    )


def _to_request(row: sqlite3.Row) -> LeaveRequest:
    return LeaveRequest(
        id=row["id"],
        employee_id=row["employee_id"],
        submitted_at=datetime.fromisoformat(row["submitted_at"]),
        text=row["text"],
        parsed=_load_parsed(row["parsed_json"]),
        computed_minutes=None
        if row["computed_minutes"] is None
        else Minutes(row["computed_minutes"]),
        status=Status(row["status"]),
        reasons=tuple(ReasonCode(code) for code in json.loads(row["reasons_json"])),
        decided_by=row["decided_by"],
        idempotency_key=row["idempotency_key"],
        version=row["version"],
        reason_messages={
            ReasonCode(code): message
            for code, message in json.loads(row["reason_messages_json"]).items()
        },
    )


def _dump_reasons(reasons: tuple[ReasonCode, ...]) -> str:
    return json.dumps([code.value for code in reasons])


def _dump_messages(messages: Mapping[ReasonCode, str]) -> str:
    return json.dumps(
        {code.value: message for code, message in messages.items()}, ensure_ascii=False
    )


def _dump_parsed(parsed: ParsedRequest | None) -> str | None:
    if parsed is None:
        return None
    return json.dumps(
        {
            "leave_type": parsed.leave_type.value if parsed.leave_type else None,
            "start": parsed.start.isoformat() if parsed.start else None,
            "end": parsed.end.isoformat() if parsed.end else None,
            "date_span": parsed.date_span,
            "stated_hours": parsed.stated_hours,
            "reason": parsed.reason,
            "ambiguities": list(parsed.ambiguities),
        },
        ensure_ascii=False,
    )


def _load_parsed(raw: str | None) -> ParsedRequest | None:
    if raw is None:
        return None
    data = json.loads(raw)
    return ParsedRequest(
        leave_type=LeaveType(data["leave_type"]) if data["leave_type"] else None,
        start=datetime.fromisoformat(data["start"]) if data["start"] else None,
        end=datetime.fromisoformat(data["end"]) if data["end"] else None,
        date_span=data["date_span"],
        stated_hours=data["stated_hours"],
        reason=data["reason"],
        ambiguities=tuple(data["ambiguities"]),
    )
