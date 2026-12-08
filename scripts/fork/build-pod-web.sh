#!/usr/bin/env bash
#
# Fork：构建 POD 网页端插件的浏览器模块（fork/pod-web-ui → backend/app/channels/fork/pod_web/static）。
#
# 在 deer-flow-dev-frontend 镜像（node 22）里跑：依赖（preact / esbuild / typescript，版本锁在 package-lock.json）
# 装在 docker 卷 deer-flow-pod-web-ui-modules 里，不落进仓库，走 npmmirror。先 tsc 严格类型检查、跑单测，再打包；
# 任何一步失败都不动已有的产物。产物（static/ui_manifest.json + static/dist/index.mjs）提交进仓库。
# 插件资源在网关启动时快照：换了产物要重启网关（docker restart deer-flow-gateway）才生效，浏览器再刷新。
#
# 用法：bash scripts/fork/build-pod-web.sh
# 可覆盖：FRONTEND_IMAGE（deer-flow-dev-frontend:latest）、NPM_REGISTRY（https://registry.npmmirror.com）

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${FRONTEND_IMAGE:-deer-flow-dev-frontend:latest}"
REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}"

docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "✗ 缺少 $IMAGE：先 DEER_FLOW_FRONTEND=1 bash scripts/fork/rebuild-dev.sh" >&2; exit 1; }

docker run --rm -m 2g --memory-swap 2g --cpus 2 \
    -e NPM_REGISTRY="$REGISTRY" \
    -v "$ROOT:/repo" -v deer-flow-pod-web-ui-modules:/repo/fork/pod-web-ui/node_modules \
    -w /repo/fork/pod-web-ui --entrypoint sh "$IMAGE" -c '
        set -e
        if [ -f package-lock.json ]; then
            npm ci --no-audit --no-fund --registry="$NPM_REGISTRY"
        else
            npm install --no-audit --no-fund --registry="$NPM_REGISTRY"
        fi
        ./node_modules/.bin/tsc --noEmit -p .
        node build.mjs --test
        node build.mjs
        rm -rf .test-dist
    '
echo "==> 产物：backend/app/channels/fork/pod_web/static/（重启网关后生效）"
