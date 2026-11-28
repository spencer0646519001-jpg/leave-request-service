"""計分（spec §8 M7「計分細則」）。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.ports.parser import LeaveParser
from eval.dataset import EvalCase


@dataclass(frozen=True)
class Rate:
    correct: int
    total: int


def evaluate(
    cases: Sequence[EvalCase], parser_for: Callable[[EvalCase], LeaveParser], runs: int = 1
):
    raise NotImplementedError
