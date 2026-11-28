"""CFG-01～03：待出題主管確認的設定值（spec §5），收到回覆只改 .env。"""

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
