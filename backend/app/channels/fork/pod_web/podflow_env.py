"""按 pod-blanket 引擎的规则找数据目录、secrets.env 和业务库（网关不 import 引擎，规则照抄一份）：

- 数据目录：PODFLOW_HOME，否则 $DEER_FLOW_HOME/pod-blanket（和 pod_intake.pod_inbox_dir 一致）；
- 业务库：podflow.yaml 的 database.url_name 留空 = 数据目录下的 podflow.db（SQLite，测试用）；填了 = secrets.env
  （或环境变量）里那个名字的 Postgres 连接串；
- 飞书应用凭证：环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET（网关的 .env），没有再看 secrets.env。
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

CONFIG_NAME = "podflow.yaml"
SECRETS_NAME = "secrets.env"
SQLITE_NAME = "podflow.db"


class PodflowEnvError(RuntimeError):
    pass


def podflow_home() -> Path:
    explicit = os.environ.get("PODFLOW_HOME")
    if explicit:
        return Path(explicit)
    from deerflow.config.paths import get_paths

    return get_paths().base_dir / "pod-blanket"


def read_secrets(home: Path) -> dict[str, str]:
    path = home / SECRETS_NAME
    secrets: dict[str, str] = {}
    if not path.is_file():
        return secrets
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            secrets[key.strip()] = value
    return secrets


def database_target(home: Path) -> tuple[str, str]:
    """("postgres", 连接串) 或 ("sqlite", 文件路径)。"""
    config_path = home / CONFIG_NAME
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.is_file() else None
    database = (config or {}).get("database") or {}
    name = str(database.get("url_name") or "").strip() if isinstance(database, dict) else ""
    if not name:
        return "sqlite", str(home / SQLITE_NAME)
    url = read_secrets(home).get(name) or os.environ.get(name)
    if not url:
        raise PodflowEnvError(f"pod-blanket 配的业务库 {name} 在 secrets.env 里没有连接串")
    return "postgres", url


def feishu_credentials(home: Path) -> tuple[str, str]:
    app_id = os.environ.get("FEISHU_APP_ID")
    secret = os.environ.get("FEISHU_APP_SECRET")
    if not (app_id and secret):
        secrets = read_secrets(home)
        app_id, secret = secrets.get("FEISHU_APP_ID"), secrets.get("FEISHU_APP_SECRET")
    if not (app_id and secret):
        raise PodflowEnvError("没有飞书应用凭证（FEISHU_APP_ID / FEISHU_APP_SECRET）")
    return app_id, secret
