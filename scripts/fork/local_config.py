#!/usr/bin/env python3
"""Fork：从 deploy/fork/config.yaml 生成本地开发用的 config.yaml（Mac + SQLite + 测试飞书机器人）。

用法：
    python3 scripts/fork/local_config.py

读取仓库根目录的 .env.local（变量名见 .env.local.example），输出到
backend/.deer-flow-local/config.yaml（gitignored，每次启动前重生成）。

与生产配置的差异：
- database.backend: sqlite，数据放 /app/backend/.deer-flow-local/data（容器内路径），不再连 Postgres；
- scheduler.enabled: false（本地不跑定时任务）；
- channels.feishu 只引用 $FEISHU_TEST_APP_ID / $FEISHU_TEST_APP_SECRET，默认人设 lead_agent；
- channels.wechat 关闭并去掉凭证引用；
- plugins 里的 pod-web 默认关闭（LOCAL_POD_WEB=1 打开）；
- sandbox.mounts 清空（不挂 /projects、/prod_data）；
- models 中引用了 .env.local 里没有的变量的条目会被删掉（避免整份配置加载失败）。

守卫：FEISHU_TEST_APP_ID / FEISHU_TEST_APP_SECRET 缺失、或 FEISHU_TEST_APP_ID 等于生产的
FEISHU_APP_ID 时直接退出；生成结果中残留未提供的 $VAR 引用也会报错。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SOURCE_CONFIG = ROOT / "deploy" / "fork" / "config.yaml"
ENV_FILE = ROOT / ".env.local"
OUT_DIR = ROOT / "backend" / ".deer-flow-local"
OUT_CONFIG = OUT_DIR / "config.yaml"
OUT_EXTENSIONS = OUT_DIR / "extensions_config.json"

# 容器内路径（backend 挂在 /app/backend）
CONTAINER_HOME = "/app/backend/.deer-flow-local"
CONTAINER_SQLITE_DIR = f"{CONTAINER_HOME}/data"

_ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


class LocalConfigError(RuntimeError):
    """本地配置做不了，原因直接给人看。"""


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[name] = value
    return values


def _resolve_var(value: Any) -> str | None:
    """若 value 是以 $VAR 开头的引用，返回变量名；否则 None（与 AppConfig.resolve_env_variables 一致）。"""
    if isinstance(value, str) and value.startswith("$") and len(value) > 1:
        name = value[1:]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return name
    return None


def _iter_var_refs(node: Any, path: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _iter_var_refs(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            yield from _iter_var_refs(item, f"{path}[{idx}]")
    else:
        name = _resolve_var(node)
        if name:
            yield path, name


def build_local_config(source: dict[str, Any], env: dict[str, str], *, pod_web: bool) -> tuple[dict[str, Any], list[str]]:
    """返回（本地配置, 被省略的模型名列表）。"""
    config = yaml.safe_load(yaml.safe_dump(source, sort_keys=False))

    # 数据库：本地 SQLite，不连任何 Postgres
    database = config.setdefault("database", {})
    database["backend"] = "sqlite"
    database["sqlite_dir"] = CONTAINER_SQLITE_DIR
    database.pop("postgres_url", None)
    database.pop("postgres_schema", None)

    # 不跑定时任务
    scheduler = config.setdefault("scheduler", {})
    scheduler["enabled"] = False

    # 飞书：只用测试应用凭证
    channels = config.setdefault("channels", {})
    feishu = channels.setdefault("feishu", {})
    feishu["enabled"] = True
    feishu["app_id"] = "$FEISHU_TEST_APP_ID"
    feishu["app_secret"] = "$FEISHU_TEST_APP_SECRET"
    feishu_session = feishu.setdefault("session", {})
    feishu_session["assistant_id"] = "lead_agent"

    wechat = channels.get("wechat")
    if isinstance(wechat, dict):
        wechat["enabled"] = False
        wechat.pop("bot_token", None)
        wechat.pop("ilink_bot_id", None)

    # POD 网页插件默认关闭
    for plugin in config.get("plugins") or []:
        if isinstance(plugin, dict) and plugin.get("name") == "pod-web":
            plugin["enabled"] = pod_web
            plugin_config = plugin.get("config")
            if isinstance(plugin_config, dict):
                plugin_config["enabled"] = pod_web

    # 沙箱不挂生产目录
    sandbox = config.setdefault("sandbox", {})
    sandbox["mounts"] = []

    # 模型：本地 Mac 上 host.docker.internal:4001 未必有 LiteLLM，可用 LOCAL_LITELLM_BASE_URL 指向真实地址
    # （例如 Tailscale 上的 http://100.75.49.57:4001/v1）；不设则保持原地址
    litellm_base_url = env.get("LOCAL_LITELLM_BASE_URL", "").strip()
    if litellm_base_url:
        for model in config.get("models") or []:
            if not isinstance(model, dict):
                continue
            for field in ("base_url", "api_base"):
                if model.get(field) == "http://host.docker.internal:4001/v1":
                    model[field] = "$LOCAL_LITELLM_BASE_URL"

    # 删掉引用了本地未提供变量的模型（例如只有 LITELLM_API_KEY 时去掉豆包 / 硅基流动）
    dropped: list[str] = []
    kept_models: list[Any] = []
    for model in config.get("models") or []:
        missing = [name for _, name in _iter_var_refs(model) if not env.get(name)]
        if missing:
            dropped.append(str(model.get("name", "?")))
            continue
        kept_models.append(model)
    if not kept_models:
        raise LocalConfigError("models 里没有任何可用模型：.env.local 至少要提供 LITELLM_API_KEY / SILICONFLOW_API_KEY / VOLCENGINE_API_KEY 之一")
    config["models"] = kept_models

    # 其余残留引用必须是 .env.local 里有的变量
    missing_refs = sorted({f"{path or '<root>'}: ${name}" for path, name in _iter_var_refs(config) if not env.get(name)})
    if missing_refs:
        raise LocalConfigError(
            "以下配置引用在 .env.local 里没有对应变量：" + "；".join(missing_refs[:10])
        )

    return config, dropped


def validate_feishu_env(env: dict[str, str]) -> None:
    app_id = env.get("FEISHU_TEST_APP_ID", "").strip()
    app_secret = env.get("FEISHU_TEST_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise LocalConfigError(
            f"{ENV_FILE} 缺少 FEISHU_TEST_APP_ID / FEISHU_TEST_APP_SECRET（测试飞书自建应用的凭证，不能复用生产应用的）"
        )
    prod_app_id = env.get("FEISHU_APP_ID", "").strip()
    if prod_app_id and app_id == prod_app_id:
        raise LocalConfigError("FEISHU_TEST_APP_ID 与生产的 FEISHU_APP_ID 相同，本地必须用单独的测试飞书应用")


def write_outputs(config: dict[str, Any], *, path: Path = OUT_CONFIG, extensions_path: Path = OUT_EXTENSIONS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = "# 本地开发配置：由 scripts/fork/local_config.py 从 deploy/fork/config.yaml 生成，不要手改（改 deploy/fork/config.yaml 后重跑）\n"
    path.write_text(header + yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    if not extensions_path.exists():
        extensions_path.write_text('{\n  "middlewares": [],\n  "mcpServers": {},\n  "skills": {}\n}\n', encoding="utf-8")


def main() -> int:
    try:
        env = parse_env_file(ENV_FILE)
        validate_feishu_env(env)
        if not SOURCE_CONFIG.exists():
            raise LocalConfigError(f"找不到 {SOURCE_CONFIG}")
        source = yaml.safe_load(SOURCE_CONFIG.read_text(encoding="utf-8")) or {}
        pod_web = os.environ.get("LOCAL_POD_WEB") == "1"
        config, dropped = build_local_config(source, env, pod_web=pod_web)
    except LocalConfigError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    write_outputs(config)
    print(f"==> 已生成 {OUT_CONFIG.relative_to(ROOT)}（database=sqlite，scheduler=off，pod-web={'on' if pod_web else 'off'}）")
    if dropped:
        print(f"==> 已省略本地缺少 key 的模型：{', '.join(dropped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
