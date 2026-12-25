"""scripts/fork/local_config.py：本地开发配置生成（SQLite + 测试飞书机器人 + 不跑定时任务）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fork" / "local_config.py"
_spec = importlib.util.spec_from_file_location("local_config", _SCRIPT)
assert _spec is not None and _spec.loader is not None
local_config = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = local_config
_spec.loader.exec_module(local_config)

_SOURCE = {
    "models": [
        {"name": "doubao", "api_key": "$VOLCENGINE_API_KEY"},
        {"name": "glm", "api_key": "$SILICONFLOW_API_KEY"},
        {"name": "gpt", "api_key": "$LITELLM_API_KEY"},
    ],
    "database": {"backend": "postgres", "postgres_url": "$DATABASE_URL", "sqlite_dir": ".deer-flow/data"},
    "scheduler": {"enabled": True},
    "sandbox": {"mounts": [{"host_path": "/projects", "container_path": "/mnt/projects"}]},
    "channels": {
        "session": {"assistant_id": "lead_agent"},
        "feishu": {
            "enabled": True,
            "app_id": "$FEISHU_APP_ID",
            "app_secret": "$FEISHU_APP_SECRET",
            "session": {"assistant_id": "pod-blanket"},
        },
        "wechat": {
            "enabled": False,
            "bot_token": "$WECHAT_BOT_TOKEN",
            "ilink_bot_id": "$WECHAT_ILINK_BOT_ID",
        },
    },
    "channel_connections": {"enabled": True, "require_bound_identity": True, "feishu": {"enabled": True}},
    "plugins": [{"name": "pod-web", "enabled": True, "config": {"enabled": True}}],
}

_ENV = {
    "FEISHU_TEST_APP_ID": "cli_test",
    "FEISHU_TEST_APP_SECRET": "test-secret",
    "LITELLM_API_KEY": "k",
}


def test_parse_env_file_reads_comments_and_quotes(tmp_path: Path):
    env_file = tmp_path / ".env.local"
    env_file.write_text(
        "# comment\nFEISHU_TEST_APP_ID=cli_test\n\nFEISHU_TEST_APP_SECRET='sec'\nLOCAL_PORT=\"2126\"\n",
        encoding="utf-8",
    )
    env = local_config.parse_env_file(env_file)
    assert env == {"FEISHU_TEST_APP_ID": "cli_test", "FEISHU_TEST_APP_SECRET": "sec", "LOCAL_PORT": "2126"}


def test_parse_env_file_missing_returns_empty(tmp_path: Path):
    assert local_config.parse_env_file(tmp_path / "missing.env") == {}


def test_validate_feishu_env_requires_test_credentials():
    with pytest.raises(local_config.LocalConfigError, match="FEISHU_TEST_APP_ID"):
        local_config.validate_feishu_env({})


def test_validate_feishu_env_rejects_production_app_id():
    env = {**_ENV, "FEISHU_APP_ID": "cli_test"}
    with pytest.raises(local_config.LocalConfigError, match="相同"):
        local_config.validate_feishu_env(env)


def test_build_local_config_switches_to_sqlite_and_local_feishu():
    config, dropped = local_config.build_local_config(_SOURCE, _ENV, pod_web=False)

    assert config["database"]["backend"] == "sqlite"
    assert config["database"]["sqlite_dir"].startswith("/app/backend/.deer-flow-local/")
    assert "postgres_url" not in config["database"]
    assert config["scheduler"]["enabled"] is False
    assert config["channels"]["feishu"]["app_id"] == "$FEISHU_TEST_APP_ID"
    assert config["channels"]["feishu"]["app_secret"] == "$FEISHU_TEST_APP_SECRET"
    assert config["channels"]["feishu"]["session"]["assistant_id"] == "lead_agent"
    assert config["channels"]["wechat"]["enabled"] is False
    assert "bot_token" not in config["channels"]["wechat"]
    assert config["sandbox"]["mounts"] == []
    assert config["plugins"][0]["enabled"] is False
    assert config["plugins"][0]["config"]["enabled"] is False
    assert config["channel_connections"]["require_bound_identity"] is True
    # 没有生产飞书变量引用、没有数据库变量引用
    dumped = yaml.safe_dump(config)
    assert "$FEISHU_APP_ID" not in dumped
    assert "$DATABASE_URL" not in dumped


def test_build_local_config_drops_models_with_missing_keys():
    config, dropped = local_config.build_local_config(_SOURCE, _ENV, pod_web=False)
    assert dropped == ["doubao", "glm"]
    assert [m["name"] for m in config["models"]] == ["gpt"]


def test_build_local_config_keeps_model_when_its_key_is_present():
    env = {**_ENV, "VOLCENGINE_API_KEY": "v"}
    config, dropped = local_config.build_local_config(_SOURCE, env, pod_web=False)
    assert dropped == ["glm"]
    assert [m["name"] for m in config["models"]] == ["doubao", "gpt"]


def test_build_local_config_pod_web_toggle():
    config, _ = local_config.build_local_config(_SOURCE, _ENV, pod_web=True)
    assert config["plugins"][0]["enabled"] is True
    assert config["plugins"][0]["config"]["enabled"] is True


def test_build_local_config_rewrites_litellm_base_url_when_configured():
    data = {
        "models": [
            {"name": "gpt", "api_key": "$LITELLM_API_KEY", "base_url": "http://host.docker.internal:4001/v1"},
            {"name": "ds", "api_key": "$LITELLM_API_KEY", "api_base": "http://host.docker.internal:4001/v1"},
            {"name": "other", "api_key": "$LITELLM_API_KEY", "base_url": "https://example.com/v1"},
        ]
    }
    env = {**_ENV, "LOCAL_LITELLM_BASE_URL": "http://100.75.49.57:4001/v1"}
    config, _ = local_config.build_local_config(data, env, pod_web=False)
    assert config["models"][0]["base_url"] == "$LOCAL_LITELLM_BASE_URL"
    assert config["models"][1]["api_base"] == "$LOCAL_LITELLM_BASE_URL"
    assert config["models"][2]["base_url"] == "https://example.com/v1"


def test_build_local_config_keeps_litellm_url_when_not_configured():
    data = {"models": [{"name": "gpt", "api_key": "$LITELLM_API_KEY", "base_url": "http://host.docker.internal:4001/v1"}]}
    config, _ = local_config.build_local_config(data, _ENV, pod_web=False)
    assert config["models"][0]["base_url"] == "http://host.docker.internal:4001/v1"


def test_build_local_config_raises_when_no_model_usable():
    data = {"models": [{"name": "doubao", "api_key": "$VOLCENGINE_API_KEY"}]}
    with pytest.raises(local_config.LocalConfigError, match="没有任何可用模型"):
        local_config.build_local_config(data, _ENV, pod_web=False)


def test_build_local_config_raises_on_unresolved_variable():
    data = {"models": [{"name": "gpt", "api_key": "$LITELLM_API_KEY"}], "title": {"model": "$UNKNOWN_MODEL"}}
    with pytest.raises(local_config.LocalConfigError, match="UNKNOWN_MODEL"):
        local_config.build_local_config(data, _ENV, pod_web=False)


def test_real_fork_config_builds_with_minimal_local_env():
    source = yaml.safe_load((_SCRIPT.parents[2] / "deploy" / "fork" / "config.yaml").read_text(encoding="utf-8"))
    config, dropped = local_config.build_local_config(source, _ENV, pod_web=False)
    assert config["database"]["backend"] == "sqlite"
    assert config["scheduler"]["enabled"] is False
    assert config["channels"]["feishu"]["app_id"] == "$FEISHU_TEST_APP_ID"
    # 真实配置里 gpt-5.6-* 等走 LITELLM_API_KEY，应该保留下来
    assert any(m["name"].startswith("gpt-5.6") for m in config["models"])
    assert "doubao-seed-2.0-pro" in dropped


def test_write_outputs_creates_config_and_extensions(tmp_path: Path):
    config, _ = local_config.build_local_config(_SOURCE, _ENV, pod_web=False)
    config_path = tmp_path / "config.yaml"
    extensions_path = tmp_path / "extensions_config.json"
    local_config.write_outputs(config, path=config_path, extensions_path=extensions_path)

    text = config_path.read_text(encoding="utf-8")
    assert text.startswith("# 本地开发配置")
    assert yaml.safe_load(text)["database"]["backend"] == "sqlite"
    assert extensions_path.exists()
