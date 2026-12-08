#!/usr/bin/env bash
#
# Fork：清理 pod-blanket 数据目录里的本机素材副本。图片只以 OSS 为准，本机只做写入中转。
#
# 在 gateway 容器里跑 `podctl storage prune`：只删 storage_objects 里已确认上传、且本机副本超过
# N 小时没动的文件，待上传的不删；读取缺文件时 ensure_local() 从 OSS 拉回。
# 刚出的图随后还会被选款表、拼图用到，默认留 2 小时，免得刚删就拉回；
# 数据目录所在盘剩余空间低于阈值时，当次不留，删掉所有已上传的副本。
#
# 用法：bash scripts/fork/pod_storage_prune.sh [--dry-run]（参数原样传给 storage prune）
# 可覆盖：POD_PRUNE_HOURS（默认 2）、POD_PRUNE_LOW_FREE_GB（默认 20）、POD_PRUNE_URGENT_HOURS（默认 0）、
#         POD_HOME（量剩余空间用，默认仓库下 backend/.deer-flow/pod-blanket）、GATEWAY_CONTAINER（默认 deer-flow-gateway）
# 宿主机 cron（/etc/cron.d/pod-blanket-storage-prune）：
#   15 * * * * root bash /work/deerflow/deer-flow/scripts/fork/pod_storage_prune.sh >> /work/deerflow/deer-flow/backend/.deer-flow/pod-blanket/logs/storage-prune.log 2>&1

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
POD_HOME="${POD_HOME:-$ROOT/backend/.deer-flow/pod-blanket}"
GATEWAY_CONTAINER="${GATEWAY_CONTAINER:-deer-flow-gateway}"
PODCTL=/app/skills/public/pod-blanket/scripts/podctl.py
HOURS="${POD_PRUNE_HOURS:-2}"
LOW_FREE_GB="${POD_PRUNE_LOW_FREE_GB:-20}"
URGENT_HOURS="${POD_PRUNE_URGENT_HOURS:-0}"

# awk 把非数字当 0，写错的值会变成「全部删掉」
for value in "$HOURS" "$URGENT_HOURS"; do
    if ! [[ "$value" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
        echo "[$(date '+%F %T')] 保留小时数必须是非负数字：$value" >&2
        exit 1
    fi
done

exec 9>/run/lock/pod-storage-prune.lock
if ! flock -n 9; then
    echo "[$(date '+%F %T')] 上一次清理还没结束，跳过"
    exit 0
fi

free_gb() {
    df -Pk "$POD_HOME" | awk 'NR == 2 { print int($4 / 1048576) }'
}

before="$(free_gb)"
hours="$HOURS"
if [ "$before" -lt "$LOW_FREE_GB" ]; then
    hours="$URGENT_HOURS"
fi
days="$(awk -v h="$hours" 'BEGIN { printf "%.6f", h / 24 }')"
echo "[$(date '+%F %T')] 剩余 ${before}G，清理 ${hours} 小时前的本机副本"
docker exec "$GATEWAY_CONTAINER" python "$PODCTL" storage prune --older-than-days "$days" "$@"
echo "[$(date '+%F %T')] 清理后剩余 $(free_gb)G"
