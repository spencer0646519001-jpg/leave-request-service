"""ARCH-03: LLM_PROVIDER 切換 parser，不改程式碼。
ARCH-04: LLM_PROVIDER 未設定或值不在允許清單 → 啟動時報錯，不得退回 fake。"""

import socket

import pytest

from app.adapters.fakes.parser import FakeParser
from app.adapters.llm.openai_compat import OpenAICompatParser
from app.bootstrap import build_parser
from app.config import ConfigError, load_config

OPENAI_COMPAT_ENV = {
    "LLM_PROVIDER": "openai_compat",
    "LLM_BASE_URL": "http://127.0.0.1:9/v1",
    "LLM_MODEL": "dummy-model",
    "LLM_API_KEY": "dummy-key",
    "LLM_TIMEOUT_SECONDS": "1",
    "LLM_MAX_CONCURRENCY": "1",
}


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("組裝 parser 時不可以連網路")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_arch_03_fake_provider_builds_fake_parser(no_network):
    parser = build_parser(load_config({"LLM_PROVIDER": "fake"}))

    assert isinstance(parser, FakeParser)


def test_arch_03_openai_compat_provider_builds_openai_parser(no_network):
    parser = build_parser(load_config(OPENAI_COMPAT_ENV))

    assert isinstance(parser, OpenAICompatParser)


@pytest.mark.parametrize(
    "env",
    [{}, {"LLM_PROVIDER": ""}, {"LLM_PROVIDER": "opneai"}],
    ids=["missing", "empty", "typo"],
)
def test_arch_04_invalid_provider_fails_at_startup(env):
    with pytest.raises(ConfigError):
        build_parser(load_config(env))
