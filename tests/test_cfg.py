"""CFG-01～03：待出題主管確認的設定值（spec §5），收到回覆只改 .env。LLM-10、LLM-14：LLM 設定。"""

import pytest

from app.config import ConfigError, load_config

BASE_ENV = {"LLM_PROVIDER": "fake"}


def test_cfg_01_defaults_when_unset():
    config = load_config(BASE_ENV)

    assert config.decision_mode == "auto"
    assert config.leave_unit_minutes == 1


def test_cfg_02_invalid_decision_mode_rejected():
    with pytest.raises(ConfigError, match="DECISION_MODE"):
        load_config({**BASE_ENV, "DECISION_MODE": "foo"})


def test_cfg_03_non_positive_unit_rejected():
    with pytest.raises(ConfigError, match="LEAVE_UNIT_MINUTES"):
        load_config({**BASE_ENV, "LEAVE_UNIT_MINUTES": "0"})


def test_cfg_04_recommend_mode_rejected():
    # 設定接受 recommend、程式卻照 auto 自動核准 = fail-open
    with pytest.raises(ConfigError, match="recommend.*尚未實作"):
        load_config({**BASE_ENV, "DECISION_MODE": "recommend"})


def test_cfg_05_unit_other_than_one_rejected_until_implemented():
    # 程式還沒用到這個值；接受 30 卻照 1 分鐘扣 = 設定被默默忽略（M10）
    with pytest.raises(ConfigError, match="LEAVE_UNIT_MINUTES=30.*尚未實作"):
        load_config({**BASE_ENV, "LEAVE_UNIT_MINUTES": "30"})

    assert load_config({**BASE_ENV, "LEAVE_UNIT_MINUTES": "1"}).leave_unit_minutes == 1


# LLM-10：openai_compat 時其餘 5 個設定全部必填，無預設金鑰
OPENAI_COMPAT_ENV = {
    "LLM_PROVIDER": "openai_compat",
    "LLM_BASE_URL": "https://llm.example.com/v1",
    "LLM_MODEL": "some-model",
    "LLM_API_KEY": "sk-test",
    "LLM_TIMEOUT_SECONDS": "1.5",
    "LLM_MAX_CONCURRENCY": "3",
}
OPENAI_COMPAT_REQUIRED = [k for k in OPENAI_COMPAT_ENV if k != "LLM_PROVIDER"]


def test_llm_10_openai_compat_reads_all_settings():
    llm = load_config(OPENAI_COMPAT_ENV).llm.openai_compat

    assert llm.base_url == "https://llm.example.com/v1"
    assert llm.model == "some-model"
    assert llm.api_key == "sk-test"
    assert llm.timeout_seconds == 1.5
    assert llm.max_concurrency == 3


@pytest.mark.parametrize("missing", OPENAI_COMPAT_REQUIRED)
def test_llm_10_missing_setting_fails_at_startup(missing: str):
    env = {k: v for k, v in OPENAI_COMPAT_ENV.items() if k != missing}

    with pytest.raises(ConfigError, match=missing):
        load_config(env)


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "abc"),
        ("LLM_MAX_CONCURRENCY", "0"),
        ("LLM_MAX_CONCURRENCY", "1.5"),
    ],
)
def test_llm_10_non_positive_timeout_or_concurrency_rejected(name: str, raw: str):
    with pytest.raises(ConfigError, match=name):
        load_config({**OPENAI_COMPAT_ENV, name: raw})


# LLM-14：排隊期限選填，沒設定時等於 LLM_TIMEOUT_SECONDS（OPENAI_COMPAT_ENV 是 1.5）


def test_llm_14_queue_timeout_defaults_to_call_timeout():
    # 預設成 0 → 一排隊就逾時，正常尖峰也全部轉人工；預設成 None → 等於沒有期限
    llm = load_config(OPENAI_COMPAT_ENV).llm.openai_compat

    assert llm.queue_timeout_seconds == 1.5


def test_llm_14_queue_timeout_reads_setting():
    env = {**OPENAI_COMPAT_ENV, "LLM_QUEUE_TIMEOUT_SECONDS": "0.5"}

    assert load_config(env).llm.openai_compat.queue_timeout_seconds == 0.5


@pytest.mark.parametrize("raw", ["0", "-1", "abc"])
def test_llm_14_non_positive_queue_timeout_rejected(raw: str):
    with pytest.raises(ConfigError, match="LLM_QUEUE_TIMEOUT_SECONDS"):
        load_config({**OPENAI_COMPAT_ENV, "LLM_QUEUE_TIMEOUT_SECONDS": raw})


def test_llm_14_empty_queue_timeout_rejected():
    # 「設了但是空字串」不是「沒設定」：和 DECISION_MODE、LEAVE_UNIT_MINUTES 一樣報錯，
    # 不默默改用預設值（Codex review 42bc272 P2）
    with pytest.raises(ConfigError, match="LLM_QUEUE_TIMEOUT_SECONDS"):
        load_config({**OPENAI_COMPAT_ENV, "LLM_QUEUE_TIMEOUT_SECONDS": ""})
