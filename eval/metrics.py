"""計分（spec §8 M7「計分細則」）。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.ports.parser import LeaveParser
from eval.dataset import EvalCase


@dataclass(frozen=True)
class Rate:
    correct: int
    total: int


def evaluate(
    cases: Sequence[EvalCase],
    parser_for: Callable[[EvalCase], LeaveParser],
    runs: int = 1,
    db_dir: Path | None = None,
):
    """db_dir 有給時，每次執行的 SQLite 檔留在 db_dir/{case_id}-{run}.db；否則用暫存目錄。"""
    raise NotImplementedError
