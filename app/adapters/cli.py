"""CLI（spec §8 M6 CLI-01；M7 評估用）：以指定時間與身分送出一筆申請，印出決策 JSON。

    LLM_PROVIDER=fake uv run python -m app.adapters.cli \
        --user E001 --now 2026-11-24T09:00:00+08:00 "下週三請特休"

每次執行都用全新的 in-memory repo 與 §4.3 種子資料，結果可重現，不碰資料庫。
"""

import argparse
import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime

from app.adapters.clock import TAIPEI, SystemClock
from app.adapters.fakes.audit import InMemoryAuditLog
from app.adapters.fakes.clock import FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.repos import InMemoryBalanceRepo, InMemoryRequestRepo
from app.adapters.http.schemas import LeaveRequestOut
from app.application.submit import SubmitLeaveRequest
from app.bootstrap import build_calendar, build_parser
from app.config import load_config
from app.ports.clock import Clock


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="送出一筆請假申請並印出決策")
    parser.add_argument("text", help="請假原文")
    parser.add_argument("--user", required=True, help="申請人員工 ID（例 E001）")
    parser.add_argument("--now", help="申請時間 ISO 8601（沒有時區視為台北）；省略 = 現在")
    args = parser.parse_args(argv)

    directory = FakeDirectory()
    if directory.get_employee(args.user) is None:
        print(f"未知的員工 {args.user}", file=sys.stderr)
        return 2

    balances = InMemoryBalanceRepo()
    service = SubmitLeaveRequest(
        parser=build_parser(load_config(env)),
        calendar=build_calendar(),
        directory=directory,
        balances=balances,
        requests=InMemoryRequestRepo(balances),
        clock=_clock(args.now),
        audit=InMemoryAuditLog(),
    )
    result = service.execute(args.user, args.text, idempotency_key=str(uuid.uuid4()))
    print(LeaveRequestOut.of(result).model_dump_json(indent=2))
    return 0


def _clock(now: str | None) -> Clock:
    if now is None:
        return SystemClock()
    at = datetime.fromisoformat(now)
    return FixedClock(at.replace(tzinfo=TAIPEI) if at.tzinfo is None else at.astimezone(TAIPEI))


if __name__ == "__main__":
    sys.exit(main())
