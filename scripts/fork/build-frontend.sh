#!/usr/bin/env bash
#
# Fork：构建前端生产版（next build），供常驻的 deer-flow-frontend（next start）使用。
#
# 为什么：Next.js 开发服务器（pnpm dev）常驻 5–9G，2026-10-31 起被迫停掉；生产版 next start 常驻约 0.1–0.2G
# （2026-12-07 实测空闲 98M、跑过十几个页面 130M），可以一直开着。代价是改了 frontend/ 的源码要重新构建一次。
# - 用现有的 deer-flow-dev-frontend 镜像（node 22 + 依赖都在镜像里），不联网装包；frontend/package.json 或
#   pnpm-lock.yaml 变了（同步上游后），先 DEER_FLOW_FRONTEND=1 bash scripts/fork/rebuild-dev.sh 重建镜像。
# - 构建在一次性容器里跑，限 BUILD_MEMORY（6g）内存、BUILD_CPUS（4）核：实测约 2 分钟、峰值约 5G。
#   开跑前看宿主机可用内存（≥ MIN_AVAILABLE_GB，8）和网关容器实占（< MAX_GATEWAY_PCT%，60），不够就不跑（--force 跳过）。
# - 先构建到仓库外的临时目录（和仓库同一块盘，换的时候只是改名），成功后换成 frontend/.next 再重启前端容器；
#   构建失败时正在跑的前端不受影响。next.config.js 的 rewrites 在构建时写死，所以构建时就要给
#   DEER_FLOW_INTERNAL_GATEWAY_BASE_URL=http://gateway:8001。
#
# 用法：bash scripts/fork/build-frontend.sh [--force] [--no-restart]
# 可覆盖：BUILD_MEMORY、BUILD_CPUS、MIN_AVAILABLE_GB、MAX_GATEWAY_PCT、FRONTEND_IMAGE（deer-flow-dev-frontend:latest）、
#         FRONTEND_CONTAINER（deer-flow-frontend）、GATEWAY_CONTAINER（deer-flow-gateway）、
#         DEER_FLOW_FRONTEND_BUILD_DIR（临时目录，默认仓库旁边的 .deer-flow-frontend-build）

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FRONTEND="$ROOT/frontend"
IMAGE="${FRONTEND_IMAGE:-deer-flow-dev-frontend:latest}"
MEMORY="${BUILD_MEMORY:-6g}"
CPUS="${BUILD_CPUS:-4}"
MIN_AVAILABLE_GB="${MIN_AVAILABLE_GB:-8}"
MAX_GATEWAY_PCT="${MAX_GATEWAY_PCT:-60}"
FRONTEND_CONTAINER="${FRONTEND_CONTAINER:-deer-flow-frontend}"
GATEWAY_CONTAINER="${GATEWAY_CONTAINER:-deer-flow-gateway}"
BUILD_DIR="${DEER_FLOW_FRONTEND_BUILD_DIR:-$(dirname "$ROOT")/.deer-flow-frontend-build}"
NAME=deer-flow-frontend-build
FORCE=0
RESTART=1
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        --no-restart) RESTART=0 ;;
        *) echo "不认识的参数：$arg（只有 --force / --no-restart）" >&2; exit 2 ;;
    esac
done

fail() {
    echo "✗ $*" >&2
    exit 1
}

docker image inspect "$IMAGE" >/dev/null 2>&1 || fail "缺少 $IMAGE：先 DEER_FLOW_FRONTEND=1 bash scripts/fork/rebuild-dev.sh 构建前端镜像"

# 网关容器实占（RSS + 换出，不含可回收缓存），百分比
gateway_pct() {
    local cid stat
    cid="$(docker inspect -f '{{.Id}}' "$GATEWAY_CONTAINER" 2>/dev/null)" || { echo 0; return; }
    for stat in "/sys/fs/cgroup/memory/docker/$cid/memory.stat" "/sys/fs/cgroup/memory/system.slice/docker-$cid.scope/memory.stat"; do
        if [ -r "$stat" ]; then
            awk '$1 == "total_rss" || $1 == "total_swap" { u += $2 } $1 == "hierarchical_memory_limit" { l = $2 } END { if (l > 0 && l < 1e15) printf "%d", u * 100 / l; else print 0 }' "$stat"
            return
        fi
    done
    echo 0
}

if [ "$FORCE" != 1 ]; then
    available_gb=$(awk '/^MemAvailable:/ { printf "%d", $2 / 1048576 }' /proc/meminfo)
    [ "$available_gb" -ge "$MIN_AVAILABLE_GB" ] || fail "宿主机可用内存只有 ${available_gb}G（要 ≥ ${MIN_AVAILABLE_GB}G）：晚点再构建，或 --force"
    pct="$(gateway_pct)"
    [ "$pct" -lt "$MAX_GATEWAY_PCT" ] || fail "网关容器内存实占 ${pct}%（要 < ${MAX_GATEWAY_PCT}%，拆解 / 规格图正忙）：晚点再构建，或 --force"
fi

mkdir -p "$BUILD_DIR"
NEW="$BUILD_DIR/next-new"
OLD="$BUILD_DIR/next-old"
rm -rf "$NEW" "$OLD"
mkdir -p "$NEW"
# 上一次构建的缓存挪过来复用（同一块盘，只是改名）
if [ -d "$FRONTEND/.next/cache" ]; then
    mv "$FRONTEND/.next/cache" "$NEW/cache"
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
echo "==> 构建前端生产版（限 $MEMORY 内存、$CPUS 核）"
start=$(date +%s)
if ! docker run --rm --name "$NAME" -m "$MEMORY" --memory-swap "$MEMORY" --cpus "$CPUS" \
    -e NODE_OPTIONS=--max-old-space-size=4096 -e SKIP_ENV_VALIDATION=1 -e NEXT_TELEMETRY_DISABLED=1 -e CI=true \
    -e DEER_FLOW_INTERNAL_GATEWAY_BASE_URL=http://gateway:8001 \
    -v "$FRONTEND/src:/app/frontend/src:ro" -v "$FRONTEND/public:/app/frontend/public:ro" \
    -v "$FRONTEND/next.config.js:/app/frontend/next.config.js:ro" -v "$NEW:/app/frontend/.next" \
    -w /app/frontend --entrypoint sh "$IMAGE" -c './node_modules/.bin/next build'; then
    # 缓存挪回去，正在跑的前端照旧用原来的 .next
    if [ -d "$NEW/cache" ] && [ -d "$FRONTEND/.next" ] && [ ! -e "$FRONTEND/.next/cache" ]; then
        mv "$NEW/cache" "$FRONTEND/.next/cache"
    fi
    fail "构建失败（见上面的输出），正在跑的前端没动"
fi
[ -f "$NEW/BUILD_ID" ] || fail "构建结束了却没有 BUILD_ID，正在跑的前端没动"
echo "==> 构建完成，用了 $(( $(date +%s) - start )) 秒"

if [ -d "$FRONTEND/.next" ]; then
    mv "$FRONTEND/.next" "$OLD"
fi
mv "$NEW" "$FRONTEND/.next"
rm -rf "$OLD"
echo "==> 已换上新的 frontend/.next（BUILD_ID $(cat "$FRONTEND/.next/BUILD_ID")）"

if [ "$RESTART" = 1 ] && [ "$(docker inspect -f '{{.State.Running}}' "$FRONTEND_CONTAINER" 2>/dev/null || echo false)" = "true" ]; then
    # 容器挂的是旧目录（目录按 inode 挂载），重启后才看到新的
    docker restart "$FRONTEND_CONTAINER" >/dev/null
    echo "==> 已重启 $FRONTEND_CONTAINER"
else
    echo "==> 前端容器没在跑：在 docker/ 下 docker compose -p deer-flow-dev -f docker-compose-dev.yaml -f docker-compose.cursor-agent.yaml up -d --no-build frontend"
fi
