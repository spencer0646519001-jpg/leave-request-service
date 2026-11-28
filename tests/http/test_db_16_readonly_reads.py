"""DB-16：GET 端點用的 repository 走唯讀連線（spec §6.5、§8 M4b；Codex P1 自 M4b 延後）。

API 測試的 GET 都經過 build_sqlite_repos 的唯讀 repo，這裡證明那些 repo 真的寫不進去。
"""

import sqlite3
from pathlib import Path

import pytest
from api_harness import seeded_db

from app.adapters.fakes.clock import SPEC_BASE_NOW
from app.bootstrap import build_sqlite_repos
from app.domain.models import SYSTEM, LeaveRequest, Status


def pending_request() -> LeaveRequest:
    return LeaveRequest(
        id="R1",
        employee_id="E001",
        submitted_at=SPEC_BASE_NOW,
        text="請假原文",
        parsed=None,
        computed_minutes=None,
        status=Status.PENDING_REVIEW,
        reasons=(),
        decided_by=SYSTEM,
        idempotency_key="k1",
        version=0,
    )


def test_db_16_readonly_repo_rejects_writes(tmp_path: Path):
    repos = build_sqlite_repos(seeded_db(tmp_path / "leave.db"))
    request = pending_request()

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        repos.read_requests.add(request)

    repos.requests.add(request)  # 對照組：寫入用的 repo 寫得進去
    assert repos.read_requests.get(request.id) == request, "唯讀 repo 照樣讀得到"
