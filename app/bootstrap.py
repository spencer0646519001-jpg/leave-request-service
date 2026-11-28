"""依設定組裝 adapters。換 LLM 只改設定，不改程式碼（ARCH-03）。

啟動 API：

    DATABASE_PATH=leave.db LLM_PROVIDER=fake uv run uvicorn app.bootstrap:build_app --factory
"""

import os
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import assert_never

from fastapi import FastAPI

from app.adapters.clock import SystemClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.parser import FakeParser
from app.adapters.holidays.csv_calendar import CsvHolidayCalendar
from app.adapters.http.app import create_app
from app.adapters.identity.header import HeaderIdentity
from app.adapters.llm.openai_compat import OpenAICompatParser
from app.adapters.sqlite.audit import SqliteAuditLog
from app.adapters.sqlite.balances import SqliteBalanceRepo
from app.adapters.sqlite.connection import open_db
from app.adapters.sqlite.requests import SqliteRequestRepo
from app.config import AppConfig, ConfigError, LLMProvider, load_config
from app.ports.holidays import HolidayCalendar
from app.ports.parser import LeaveParser
from app.ports.repositories import Repositories

HOLIDAYS_DIR = Path(__file__).resolve().parents[1] / "data" / "holidays"


def build_parser(config: AppConfig) -> LeaveParser:
    match config.llm.provider:
        case LLMProvider.FAKE:
            return FakeParser()
        case LLMProvider.OPENAI_COMPAT:
            if config.llm.openai_compat is None:
                raise ConfigError("LLM_PROVIDER=openai_compat 但缺少 LLM 設定")
            return OpenAICompatParser(config.llm.openai_compat)
        case unreachable:
            assert_never(unreachable)


def build_calendar() -> HolidayCalendar:
    files = sorted(HOLIDAYS_DIR.glob("*.csv"))
    if not files:
        raise ConfigError(f"{HOLIDAYS_DIR} 沒有辦公日曆資料")
    return CsvHolidayCalendar.from_files(files)


def build_sqlite_repos(path: Path | str) -> Repositories:
    """POST 用可寫 repo；GET 用唯讀 repo（§6.5、DB-16）。"""
    return Repositories(
        requests=SqliteRequestRepo(path),
        balances=SqliteBalanceRepo(path),
        read_requests=SqliteRequestRepo(path, readonly=True),
        read_balances=SqliteBalanceRepo(path, readonly=True),
    )


def build_app(env: Mapping[str, str] | None = None) -> FastAPI:
    env = os.environ if env is None else env
    config = load_config(env)
    db_path = env.get("DATABASE_PATH")
    if not db_path:
        raise ConfigError("請設定 DATABASE_PATH（先用 scripts/seed.py 建立資料庫）")
    if not Path(db_path).exists():
        raise ConfigError(f"{db_path} 不存在，請先用 scripts/seed.py 建立")
    with closing(open_db(db_path)):  # schema 版本不符就拒絕啟動
        pass
    directory = FakeDirectory()
    return create_app(
        identity=HeaderIdentity(directory),
        directory=directory,
        parser=build_parser(config),
        calendar=build_calendar(),
        clock=SystemClock(),
        repos=build_sqlite_repos(db_path),
        audit=SqliteAuditLog(db_path),
    )
