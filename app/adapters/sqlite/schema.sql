-- spec §6.5.2：資料正確性的最後防線。就算程式有 bug，資料庫也拒絕寫入不合法的資料。
-- 時數與餘額一律以分鐘（INTEGER）儲存。STRICT 讓型別不符的值直接被拒絕。

CREATE TABLE employees (
    id         TEXT PRIMARY KEY,
    role       TEXT NOT NULL CHECK (role IN ('EMPLOYEE', 'MANAGER', 'HR')),
    -- 延到 commit 才檢查，種子資料才不用管插入順序（主管可能排在部屬後面）
    manager_id TEXT REFERENCES employees (id) DEFERRABLE INITIALLY DEFERRED
) STRICT;

CREATE TABLE balances (
    employee_id      TEXT    NOT NULL REFERENCES employees (id),
    leave_type       TEXT    NOT NULL CHECK (leave_type IN ('annual', 'sick', 'personal')),
    balance_minutes  INTEGER NOT NULL CHECK (balance_minutes >= 0),
    reserved_minutes INTEGER NOT NULL DEFAULT 0 CHECK (reserved_minutes >= 0),
    version          INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    PRIMARY KEY (employee_id, leave_type),
    CHECK (reserved_minutes <= balance_minutes)
) STRICT;

CREATE TABLE leave_requests (
    id               TEXT    PRIMARY KEY,
    employee_id      TEXT    NOT NULL REFERENCES employees (id),
    submitted_at     TEXT    NOT NULL,
    text             TEXT    NOT NULL,
    parsed_json      TEXT,
    computed_minutes INTEGER CHECK (computed_minutes IS NULL OR computed_minutes >= 0),
    status           TEXT    NOT NULL
                     CHECK (status IN ('APPROVED', 'REJECTED', 'PENDING_REVIEW')),
    reasons_json     TEXT    NOT NULL DEFAULT '[]',
    -- M10：決策當下的動態理由文字 {code: message}；沒有的 code 用預設說明（§4.4）
    reason_messages_json TEXT NOT NULL DEFAULT '{}'
                     CHECK (json_valid(reason_messages_json)),
    decided_by       TEXT    NOT NULL,
    idempotency_key  TEXT,
    version          INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    UNIQUE (employee_id, idempotency_key)
) STRICT;

CREATE INDEX leave_requests_by_status ON leave_requests (status);

-- 狀態轉移只允許 PENDING_REVIEW → APPROVED / REJECTED。
-- 寫回同一個狀態不算轉移（例如只更新 version），放行。
CREATE TRIGGER leave_requests_status_guard
BEFORE UPDATE OF status ON leave_requests
WHEN NEW.status IS NOT OLD.status
 AND NOT (OLD.status = 'PENDING_REVIEW' AND NEW.status IN ('APPROVED', 'REJECTED'))
BEGIN
    SELECT RAISE(ABORT, 'invalid status transition');
END;

-- DEC-09：每次決策一筆。只允許 INSERT（DB-15），改或刪一律中止。
CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    at         TEXT    NOT NULL,
    actor      TEXT    NOT NULL,
    action     TEXT    NOT NULL,
    request_id TEXT
) STRICT;

CREATE TRIGGER audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

-- 必須和 connection.py 的 SCHEMA_VERSION 一致；不一致時 open_db 會拒絕啟動。
PRAGMA user_version = 3;
