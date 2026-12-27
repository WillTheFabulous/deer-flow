#!/usr/bin/env bash
#
# Fork：本地开发栈（Mac Docker）启停脚本。独立项目名 deer-flow-local、独立端口 2126、
# 本地 SQLite（backend/.deer-flow-local/），不碰 ECS 生产栈 deer-flow-dev，不连生产数据库。
#
# 用法：
#   bash scripts/fork/local-dev.sh build   # 首次：构建本地 gateway / frontend dev 镜像（Mac 直连网络即可，不需要镜像源）
#   bash scripts/fork/local-dev.sh up      # 生成配置并启动 redis / gateway / nginx / frontend
#   bash scripts/fork/local-dev.sh down    # 停止并移除本地栈容器（不动数据目录）
#   bash scripts/fork/local-dev.sh logs    # 跟踪本地 gateway 容器日志
#   bash scripts/fork/local-dev.sh restart-gateway
#   bash scripts/fork/local-dev.sh ps
#
# 前置：仓库根目录有 .env.local（见 .env.local.example）；首次先跑 build 构建本地镜像。

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

PROJECT=deer-flow-local
PORT="${LOCAL_PORT:-2126}"
ENV_FILE="$ROOT/.env.local"
LOCAL_HOME="$ROOT/backend/.deer-flow-local"
COMPOSE=(docker compose --env-file "$ENV_FILE" -p "$PROJECT" -f docker-compose-dev.yaml -f docker-compose.local.yaml)

fail() {
    echo "✗ $*" >&2
    exit 1
}

preflight() {
    command -v docker >/dev/null 2>&1 || fail "找不到 docker"
    [ -f "$ENV_FILE" ] || fail "缺少 $ENV_FILE：先 cp .env.local.example .env.local 并填入测试飞书应用凭证与模型 key"
    python3 "$ROOT/scripts/fork/local_config.py" || exit 1
    mkdir -p "$LOCAL_HOME/data"
}

local_images() {
    docker image inspect "${DEER_FLOW_LOCAL_IMAGE:-deer-flow-local-gateway:dev}" >/dev/null 2>&1 \
        || fail "找不到本地 gateway 镜像 ${DEER_FLOW_LOCAL_IMAGE:-deer-flow-local-gateway:dev}：先跑 bash scripts/fork/local-dev.sh build"
    docker image inspect "${DEER_FLOW_LOCAL_FRONTEND_IMAGE:-deer-flow-local-frontend:dev}" >/dev/null 2>&1 \
        || fail "找不到本地 frontend 镜像 ${DEER_FLOW_LOCAL_FRONTEND_IMAGE:-deer-flow-local-frontend:dev}：先跑 bash scripts/fork/local-dev.sh build"
}

cmd_build() {
    [ -f "$ENV_FILE" ] || fail "缺少 $ENV_FILE：先 cp .env.local.example .env.local 并填入测试飞书应用凭证与模型 key"
    (cd docker && DEER_FLOW_ROOT="$ROOT" "${COMPOSE[@]}" build gateway frontend)
    echo "==> 本地镜像已构建：deer-flow-local-gateway:dev / deer-flow-local-frontend:dev"
}

cmd_up() {
    preflight
    local_images
    (cd docker && DEER_FLOW_ROOT="$ROOT" "${COMPOSE[@]}" up -d --no-build redis gateway nginx frontend)
    echo "==> 本地栈已启动：http://127.0.0.1:${PORT}"
    echo "    首次打开网页走 /initialize 创建本地管理员；数据在 backend/.deer-flow-local/data/deerflow.db"
    echo "    日志：bash scripts/fork/local-dev.sh logs"
}

cmd_down() {
    [ -f "$ENV_FILE" ] || fail "缺少 $ENV_FILE：compose 文件引用了它；建好后才能执行 down"
    (cd docker && DEER_FLOW_ROOT="$ROOT" "${COMPOSE[@]}" down)
    echo "==> 本地栈已停止（数据保留在 backend/.deer-flow-local/；删掉它即可重置）"
}

cmd_logs() {
    docker logs -f deer-flow-local-gateway
}

cmd_restart_gateway() {
    docker restart deer-flow-local-gateway
}

cmd_ps() {
    docker ps -a --filter "name=deer-flow-local-" --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
}

case "${1:-}" in
    build) cmd_build ;;
    up) cmd_up ;;
    down) cmd_down ;;
    logs) cmd_logs ;;
    restart-gateway) cmd_restart_gateway ;;
    ps) cmd_ps ;;
    *) echo "用法：bash scripts/fork/local-dev.sh {build|up|down|logs|restart-gateway|ps}" >&2; exit 2 ;;
esac
