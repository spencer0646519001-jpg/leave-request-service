"""Use case 層的錯誤。HTTP adapter 把它們對應成狀態碼（§6.2：看不到 → 404、不能做 → 403）。"""

from app.domain.reason_codes import ReasonCode


class NotFound(Exception):
    """資源不存在，或呼叫者無權看到（不洩漏資源存在）。"""


class Forbidden(Exception):
    """看得到資源，但無權執行這個動作。"""


class Conflict(Exception):
    """版本不符、已不是待審，或狀態不允許（例：人工核准時餘額不足）。"""

    def __init__(self, message: str, reason: ReasonCode | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class Unprocessable(Exception):
    """請求本身無法處理（例：沒有可預留資料的申請不能核准，REV-01）。"""


class IdempotencyMismatch(Exception):
    """同一使用者、同一 Idempotency-Key，但內容不同（IDEM-02）。"""
