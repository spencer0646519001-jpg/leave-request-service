"""EVAL-13：每次執行後檢查 SQLite 的完整性。"""

from pathlib import Path

from app.domain.models import LeaveRequest
from eval.dataset import EvalCase


def check_integrity(db_path: Path, case: EvalCase, result: LeaveRequest) -> tuple[str, ...]:
    """回傳發現的問題；沒有問題時回傳 ()。"""
    raise NotImplementedError
