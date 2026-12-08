#!/usr/bin/env bash
#
# Fork：网关看门狗。deer-flow-gateway 的 uvicorn 开着 --reload，真正处理请求的 worker 是监督进程拉起的子进程；
# worker 死了（2026-11-29 20:36 被容器内存上限 OOM 杀掉）监督进程不会重拉它，还占着 8001 端口，容器照样显示 Up，
# 飞书机器人、POD 每分钟的巡检、规格图全停（那次停了 6 个多小时）。
#
# 宿主机 cron 每分钟跑一次：
# - 内存：读宿主机上这个容器的内存组，实占（进程 RSS + 换出去的，不含可回收的文件缓存）连续 WATCHDOG_MEM_MINUTES 分钟
#   不低于上限的 WATCHDOG_MEM_WARN% 时，在 POD 推送群报一次（附占内存最多的几个进程），回到 WATCHDOG_MEM_CLEAR% 以下才清零；
#   每天第一次跑时在日志里记一行前一天的峰值。
# - 探活：在容器里探 http://127.0.0.1:8001/health（10 秒超时）。只有容器在跑、启动已超过 WATCHDOG_GRACE_SECONDS
#   （刚重建 / 重启时 uv 同步、导入要一会儿）、连续失败满 WATCHDOG_FAILS 次才动手，两级：
#   1. 监督进程还在、它下面的 worker 子进程没了（11-29 就是这样）：原样重写一个热重载监听的文件（WATCHDOG_RELOAD_FILE，
#      内容不变，git 无改动），WatchFiles 触发一次热重载，监督进程重拉 worker；容器不重启，podctl 后台不受影响。
#      等 WATCHDOG_SOFT_WAIT_SECONDS 恢复了就在推送群报一句；10 分钟内软拉起过又不通的，直接走第 2 级。
#   2. 还不行（或 worker 在却不应答）：把 logs/gateway.log 复制成 logs/gateway-<时间>.log（dev-entrypoint 启动时用 > 清空它），
#      docker restart（会中断容器里在跑的 podctl 后台，拆解 / 策划 / 出图都有长重试兜底），等 /health 回来在推送群报一句。
#      WATCHDOG_WINDOW_HOURS 小时内已经重启过 WATCHDOG_MAX_RESTARTS 次就不再重启，只在群里报一次，要人看。
# - 前端（2026-12-07 起常驻 next start）：每天记一行前一天的内存峰值；容器在跑、启动超过 WATCHDOG_FRONTEND_GRACE_SECONDS、
#   连续 WATCHDOG_FAILS 次不应答就 docker restart 前端容器（WATCHDOG_WINDOW_HOURS 小时内最多 WATCHDOG_MAX_RESTARTS 次，
#   不发群：网页挂了不影响飞书）。前端容器没在跑（有意停掉）不管。
# 有暂停文件（WATCHDOG_PAUSE_FILE）时什么也不做：有意让网关停着又不停容器时 touch 它，做完删掉。
# 容器没在跑（make docker-stop、正在重建）也不管：看门狗只修「容器在跑、网关不应答」。
#
# 用法：bash scripts/fork/gateway_watchdog.sh [--dry-run]（--dry-run 只探活、看内存、打印判断，不记次数、不动手、不发群）
# 可覆盖：GATEWAY_CONTAINER（默认 deer-flow-gateway）、WATCHDOG_FAILS（3）、WATCHDOG_GRACE_SECONDS（300）、
#         WATCHDOG_MAX_RESTARTS（3）、WATCHDOG_WINDOW_HOURS（6）、WATCHDOG_PAUSE_FILE（/work/tmp/gateway-watchdog.pause）、
#         WATCHDOG_STATE_DIR（/run/deer-flow-gateway-watchdog）、WATCHDOG_HEALTH_URL（容器里探的地址）、
#         WATCHDOG_WAIT_SECONDS（重启后最多等多久 /health 回来，180）、WATCHDOG_SOFT_WAIT_SECONDS（软拉起后最多等多久，90）、
#         WATCHDOG_RELOAD_FILE（软拉起重写的文件，默认仓库下 backend/app/channels/fork/__init__.py）、
#         WATCHDOG_MEM_WARN / WATCHDOG_MEM_CLEAR（百分比，85 / 75）、WATCHDOG_MEM_MINUTES（3）、
#         WATCHDOG_CGROUP_ROOT（内存组根目录，/sys/fs/cgroup/memory）、GATEWAY_LOG（备份哪个日志，默认仓库下 logs/gateway.log）、
#         FRONTEND_CONTAINER（deer-flow-frontend）、WATCHDOG_FRONTEND_URL（容器里探的地址）、WATCHDOG_FRONTEND_GRACE_SECONDS（120）
# 宿主机 cron（/etc/cron.d/deer-flow-gateway-watchdog）：
#   * * * * * root bash /work/deerflow/deer-flow/scripts/fork/gateway_watchdog.sh >> /work/deerflow/deer-flow/logs/gateway-watchdog.log 2>&1

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONTAINER="${GATEWAY_CONTAINER:-deer-flow-gateway}"
FAILS="${WATCHDOG_FAILS:-3}"
GRACE="${WATCHDOG_GRACE_SECONDS:-300}"
MAX_RESTARTS="${WATCHDOG_MAX_RESTARTS:-3}"
WINDOW_HOURS="${WATCHDOG_WINDOW_HOURS:-6}"
PAUSE_FILE="${WATCHDOG_PAUSE_FILE:-/work/tmp/gateway-watchdog.pause}"
STATE_DIR="${WATCHDOG_STATE_DIR:-/run/deer-flow-gateway-watchdog}"
HEALTH_URL="${WATCHDOG_HEALTH_URL:-http://127.0.0.1:8001/health}"
WAIT_SECONDS="${WATCHDOG_WAIT_SECONDS:-180}"
SOFT_WAIT="${WATCHDOG_SOFT_WAIT_SECONDS:-90}"
RELOAD_FILE="${WATCHDOG_RELOAD_FILE:-$ROOT/backend/app/channels/fork/__init__.py}"
MEM_WARN="${WATCHDOG_MEM_WARN:-85}"
MEM_CLEAR="${WATCHDOG_MEM_CLEAR:-75}"
MEM_MINUTES="${WATCHDOG_MEM_MINUTES:-3}"
CGROUP_ROOT="${WATCHDOG_CGROUP_ROOT:-/sys/fs/cgroup/memory}"
GATEWAY_LOG="${GATEWAY_LOG:-$ROOT/logs/gateway.log}"
FRONTEND="${FRONTEND_CONTAINER:-deer-flow-frontend}"
FRONTEND_URL="${WATCHDOG_FRONTEND_URL:-http://127.0.0.1:3000/login}"
FRONTEND_GRACE="${WATCHDOG_FRONTEND_GRACE_SECONDS:-120}"
PODCTL=/app/skills/public/pod-blanket/scripts/podctl.py
# 软拉起之后这么久内又不通，就不再软拉起（重拉的 worker 起来就挂，或者重写文件没触发热重载）
SOFT_COOLDOWN=600
DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then
    DRY_RUN=1
fi

for value in "$FAILS" "$GRACE" "$MAX_RESTARTS" "$WINDOW_HOURS" "$WAIT_SECONDS" "$SOFT_WAIT" "$MEM_WARN" "$MEM_CLEAR" "$MEM_MINUTES" "$FRONTEND_GRACE"; do
    if ! [[ "$value" =~ ^[0-9]+$ ]] || [ "$value" -lt 1 ]; then
        echo "[$(date '+%F %T')] 看门狗参数必须是正整数：$value" >&2
        exit 1
    fi
done
if [ "$MEM_CLEAR" -ge "$MEM_WARN" ] || [ "$MEM_WARN" -gt 100 ]; then
    echo "[$(date '+%F %T')] WATCHDOG_MEM_CLEAR 要小于 WATCHDOG_MEM_WARN，且都不超过 100：$MEM_CLEAR / $MEM_WARN" >&2
    exit 1
fi

log() {
    echo "[$(date '+%F %T')] $*"
}

if [ -e "$PAUSE_FILE" ]; then
    [ "$DRY_RUN" = 1 ] && log "有暂停文件 $PAUSE_FILE，不管"
    exit 0
fi

mkdir -p "$STATE_DIR"
exec 9>"$STATE_DIR/lock"
if ! flock -n 9; then
    log "上一轮还没结束（多半在等重启后的网关），跳过"
    exit 0
fi
FAILS_FILE="$STATE_DIR/fails"
RESTARTS_FILE="$STATE_DIR/restarts"
GAVE_UP_FILE="$STATE_DIR/gave_up"
SOFT_FILE="$STATE_DIR/soft_at"
MEM_FILE="$STATE_DIR/memory"
PEAK_FILE="$STATE_DIR/peak"
touch "$RESTARTS_FILE"

probe() {
    timeout 20 docker exec "$CONTAINER" curl -s -m 10 -o /dev/null -w '%{http_code}' "$HEALTH_URL" 2>/dev/null || true
}

notify() {
    if ! timeout 60 docker exec "$CONTAINER" python "$PODCTL" notify --text "$1" >/dev/null 2>&1; then
        log "推送群消息没发出去：$1"
    fi
}

gb() {
    awk -v b="$1" 'BEGIN { printf "%.1fG", b / 1073741824 }'
}

# 容器里的进程：pid ppid args（宿主机 pid）
procs() {
    timeout 20 docker top "$CONTAINER" -eo pid,ppid,args 2>/dev/null | tail -n +2 || true
}

# 热重载监督进程（.venv/bin/uvicorn …，不是外面那层 uv run）的 pid，和它下面 worker 子进程（spawn_main）的 pid
reloader_pid() {
    procs | awk '/\/bin\/uvicorn app\.gateway\.app:app/ && /--reload/ && !/uv run/ { print $1; exit }'
}

worker_pid() {
    procs | awk -v parent="$1" '$2 == parent && /spawn_main/ { print $1; exit }'
}

# 占内存最多的 5 个进程（docker top 要带 PID 列才认得出容器里的进程，取完再去掉）
top_procs() {
    timeout 20 docker top "$CONTAINER" -eo pid,rss,args 2>/dev/null | tail -n +2 \
        | awk '{ $1 = ""; print substr($0, 2) }' | sort -rn | head -5 \
        | sed -e 's#/app/backend/.venv/bin/python ##; s#/app/skills/public/pod-blanket/scripts/##' \
            -e 's#-c from multiprocessing.spawn import spawn_main.*#网关 worker（uvicorn）#' \
        | awk '{ rss = $1; $1 = ""; printf "- %dMB %s\n", rss / 1024, substr($0, 2, 90) }' || true
}

read -r cid running started < <(docker inspect -f '{{.Id}} {{.State.Running}} {{.State.StartedAt}}' "$CONTAINER" 2>/dev/null || echo "- false -")

# ---- 内存：实占连续高了在群里报一次，每天记前一天的峰值
check_memory() {
    local stat="" used="" limit="" pct=0 today="" high=0 warned=0 peak_day="" peak_used="" peak_limit=""
    for candidate in "$CGROUP_ROOT/docker/$cid/memory.stat" "$CGROUP_ROOT/system.slice/docker-$cid.scope/memory.stat"; do
        if [ -r "$candidate" ]; then
            stat="$candidate"
            break
        fi
    done
    [ -n "$stat" ] || return 0
    used=$(awk '$1 == "total_rss" || $1 == "total_swap" { s += $2 } END { printf "%.0f", s }' "$stat")
    limit=$(awk '$1 == "hierarchical_memory_limit" { print $2 }' "$stat")
    if ! [[ "$limit" =~ ^[0-9]+$ ]] || [ "$limit" -le 0 ] || [ "${#limit}" -gt 15 ]; then
        return 0
    fi
    pct=$(( used * 100 / limit ))
    if [ "$DRY_RUN" = 1 ]; then
        log "内存实占 $(gb "$used") / $(gb "$limit")（${pct}%），预警线 ${MEM_WARN}%"
        return 0
    fi
    today="$(date +%F)"
    if [ -f "$PEAK_FILE" ]; then
        read -r peak_day peak_used peak_limit < "$PEAK_FILE" || true
    fi
    if [ -n "${peak_day:-}" ] && [ "$peak_day" != "$today" ] && [[ "${peak_used:-}" =~ ^[0-9]+$ ]] && [[ "${peak_limit:-}" =~ ^[0-9]+$ ]] && [ "$peak_limit" -gt 0 ]; then
        log "${peak_day} 网关容器内存实占峰值 $(gb "$peak_used") / $(gb "$peak_limit")（$(( peak_used * 100 / peak_limit ))%）"
    fi
    if [ "${peak_day:-}" != "$today" ] || ! [[ "${peak_used:-}" =~ ^[0-9]+$ ]] || [ "$used" -gt "$peak_used" ]; then
        echo "$today $used $limit" > "$PEAK_FILE"
    fi
    if [ -f "$MEM_FILE" ]; then
        read -r high warned < "$MEM_FILE" || true
    fi
    [[ "${high:-}" =~ ^[0-9]+$ ]] || high=0
    [[ "${warned:-}" =~ ^[01]$ ]] || warned=0
    if [ "$pct" -ge "$MEM_WARN" ]; then
        high=$((high + 1))
        if [ "$high" -ge "$MEM_MINUTES" ] && [ "$warned" = 0 ]; then
            warned=1
            log "内存实占 $(gb "$used") / $(gb "$limit")（${pct}%），连续 ${high} 分钟不低于 ${MEM_WARN}%"
            notify "【网关看门狗】deer-flow 网关容器内存实占 $(gb "$used") / $(gb "$limit")（${pct}%），已连续 ${high} 分钟不低于 ${MEM_WARN}%，满了会先杀后台任务。占得最多的：
$(top_procs)"
        fi
    else
        high=0
        if [ "$pct" -lt "$MEM_CLEAR" ] && [ "$warned" = 1 ]; then
            warned=0
            log "内存实占回到 $(gb "$used") / $(gb "$limit")（${pct}%）"
        fi
    fi
    echo "$high $warned" > "$MEM_FILE"
}

if [ "$running" = "true" ]; then
    check_memory
fi

# ---- 前端：每天记前一天的内存峰值；在跑却连续不应答就重启前端容器（不发群）
check_frontend() {
    local fcid="" frunning="" fstarted="" stat="" used="" limit="" today="" peak_day="" peak_used="" peak_limit=""
    local code=0 ffails=0 fuptime=0 fnow=0 recent=0 gave_up=0
    read -r fcid frunning fstarted < <(docker inspect -f '{{.Id}} {{.State.Running}} {{.State.StartedAt}}' "$FRONTEND" 2>/dev/null || echo "- false -")
    if [ "$frunning" != "true" ]; then
        [ "$DRY_RUN" = 1 ] && log "前端容器没在跑：不管"
        return 0
    fi
    for candidate in "$CGROUP_ROOT/docker/$fcid/memory.stat" "$CGROUP_ROOT/system.slice/docker-$fcid.scope/memory.stat"; do
        if [ -r "$candidate" ]; then
            stat="$candidate"
            break
        fi
    done
    if [ -n "$stat" ]; then
        used=$(awk '$1 == "total_rss" || $1 == "total_swap" { s += $2 } END { printf "%.0f", s }' "$stat")
        limit=$(awk '$1 == "hierarchical_memory_limit" { print $2 }' "$stat")
        if [ "$DRY_RUN" = 1 ]; then
            log "前端内存实占 $(gb "$used")"
        else
            today="$(date +%F)"
            if [ -f "$STATE_DIR/frontend_peak" ]; then
                read -r peak_day peak_used peak_limit < "$STATE_DIR/frontend_peak" || true
            fi
            if [ -n "$peak_day" ] && [ "$peak_day" != "$today" ] && [[ "$peak_used" =~ ^[0-9]+$ ]] && [[ "$peak_limit" =~ ^[0-9]+$ ]]; then
                log "${peak_day} 前端容器内存实占峰值 $(gb "$peak_used") / $(gb "$peak_limit")"
            fi
            if [ "$peak_day" != "$today" ] || ! [[ "$peak_used" =~ ^[0-9]+$ ]] || [ "$used" -gt "$peak_used" ]; then
                echo "$today $used $limit" > "$STATE_DIR/frontend_peak"
            fi
        fi
    fi
    timeout 20 docker exec "$FRONTEND" wget -q -T 10 -O /dev/null "$FRONTEND_URL" >/dev/null 2>&1 || code=$?
    ffails="$(cat "$STATE_DIR/frontend_fails" 2>/dev/null || echo 0)"
    [[ "$ffails" =~ ^[0-9]+$ ]] || ffails=0
    if [ "$code" = 0 ]; then
        if [ "$DRY_RUN" = 1 ]; then
            log "前端应答正常"
        elif [ "$ffails" -gt 0 ]; then
            log "前端恢复应答（之前连续失败 $ffails 次）"
            echo 0 > "$STATE_DIR/frontend_fails"
        fi
        return 0
    fi
    ffails=$((ffails + 1))
    fuptime=$(( $(date +%s) - $(date -d "$fstarted" +%s) ))
    if [ "$DRY_RUN" = 1 ]; then
        log "前端不应答（wget 退出码 $code），算上这次连续 $ffails 次，容器已启动 ${fuptime} 秒"
        return 0
    fi
    echo "$ffails" > "$STATE_DIR/frontend_fails"
    log "前端不应答（wget 退出码 $code），连续第 $ffails 次；容器已启动 ${fuptime} 秒"
    if [ "$fuptime" -lt "$FRONTEND_GRACE" ] || [ "$ffails" -lt "$FAILS" ]; then
        return 0
    fi
    fnow=$(date +%s)
    touch "$STATE_DIR/frontend_restarts"
    recent=$(awk -v s="$((fnow - WINDOW_HOURS * 3600))" '$1 >= s' "$STATE_DIR/frontend_restarts" | wc -l)
    if [ "$recent" -ge "$MAX_RESTARTS" ]; then
        gave_up="$(cat "$STATE_DIR/frontend_gave_up" 2>/dev/null || echo 0)"
        [[ "$gave_up" =~ ^[0-9]+$ ]] || gave_up=0
        if [ "$gave_up" -lt "$((fnow - WINDOW_HOURS * 3600))" ]; then
            echo "$fnow" > "$STATE_DIR/frontend_gave_up"
            log "前端 ${WINDOW_HOURS} 小时内已自动重启 $recent 次，不再重启，要人看：docker logs $FRONTEND、logs/frontend.log"
        fi
        return 0
    fi
    echo "$fnow" >> "$STATE_DIR/frontend_restarts"
    echo 0 > "$STATE_DIR/frontend_fails"
    log "重启 $FRONTEND"
    docker restart "$FRONTEND" >/dev/null
}

# 前端检查出了错不能挡住下面的网关探活
( check_frontend ) || log "前端检查出错（不影响网关探活）"

# ---- 探活
code="$(probe)"
fails="$(cat "$FAILS_FILE" 2>/dev/null || echo 0)"
[[ "$fails" =~ ^[0-9]+$ ]] || fails=0
if [ "$code" = "200" ]; then
    if [ "$DRY_RUN" = 1 ]; then
        log "/health 200，之前连续失败 $fails 次"
    elif [ "$fails" -gt 0 ]; then
        log "/health 恢复（之前连续失败 $fails 次）"
        echo 0 > "$FAILS_FILE"
    fi
    exit 0
fi

if [ "$running" != "true" ]; then
    log "/health 不通（${code:-无回应}），容器没在跑：不管（停容器、重建时是这样）"
    [ "$DRY_RUN" = 1 ] || echo 0 > "$FAILS_FILE"
    exit 0
fi
uptime=$(( $(date +%s) - $(date -d "$started" +%s) ))
fails=$((fails + 1))
if [ "$DRY_RUN" = 1 ]; then
    log "/health 不通（${code:-无回应}），容器已启动 ${uptime} 秒；算上这次连续失败 $fails 次（满 $FAILS 次且启动超过 $GRACE 秒才动手）"
    exit 0
fi
echo "$fails" > "$FAILS_FILE"
log "/health 不通（${code:-无回应}），连续第 $fails 次；容器已启动 ${uptime} 秒"
if [ "$uptime" -lt "$GRACE" ] || [ "$fails" -lt "$FAILS" ]; then
    exit 0
fi

now=$(date +%s)
down_since="$(date -d "@$((now - fails * 60))" '+%H:%M')"

# ---- 第 1 级：监督进程还在、worker 子进程没了，重写一个热重载监听的文件把 worker 拉起来
soft_at="$(cat "$SOFT_FILE" 2>/dev/null || echo 0)"
[[ "$soft_at" =~ ^[0-9]+$ ]] || soft_at=0
parent="$(reloader_pid)"
if [ -n "$parent" ] && [ -z "$(worker_pid "$parent")" ] && [ -f "$RELOAD_FILE" ] && [ $((now - soft_at)) -ge "$SOFT_COOLDOWN" ]; then
    log "监督进程 $parent 还在、worker 子进程没了：重写 $RELOAD_FILE 触发热重载（容器不重启）"
    echo "$now" > "$SOFT_FILE"
    content="$(cat "$RELOAD_FILE"; printf x)"
    printf '%s' "${content%x}" > "$RELOAD_FILE"
    deadline=$(( $(date +%s) + SOFT_WAIT ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        sleep 5
        if [ "$(probe)" = "200" ]; then
            log "worker 重新拉起，/health 200（worker $(worker_pid "$parent")）"
            echo 0 > "$FAILS_FILE"
            notify "【网关看门狗】deer-flow 网关约 ${down_since} 起不应答（worker 进程没了），$(date '+%H:%M') 只重拉了网关 worker，容器和后台任务都没动。不应答期间在单聊里发的规格图、图片请重发一次。"
            exit 0
        fi
    done
    log "重写后 ${SOFT_WAIT} 秒 /health 还不通，改重启容器"
fi

# ---- 第 2 级：重启容器
since=$((now - WINDOW_HOURS * 3600))
recent=$(awk -v s="$since" '$1 >= s' "$RESTARTS_FILE" | wc -l)
if [ "$recent" -ge "$MAX_RESTARTS" ]; then
    gave_up="$(cat "$GAVE_UP_FILE" 2>/dev/null || echo 0)"
    [[ "$gave_up" =~ ^[0-9]+$ ]] || gave_up=0
    log "${WINDOW_HOURS} 小时内已经自动重启 $recent 次，不再重启，要人看"
    if [ "$gave_up" -lt "$since" ]; then
        echo "$now" > "$GAVE_UP_FILE"
        notify "【网关看门狗】deer-flow 网关又不应答了（${WINDOW_HOURS} 小时内已自动重启 ${recent} 次），不再自动重启，要人看：logs/gateway-watchdog.log、docker top ${CONTAINER}"
    fi
    exit 0
fi

stamp="$(date +%Y%m%d-%H%M%S)"
if [ -f "$GATEWAY_LOG" ]; then
    backup="$(dirname "$GATEWAY_LOG")/gateway-$stamp.log"
    cp "$GATEWAY_LOG" "$backup"
    log "日志留底 $backup"
fi
log "重启 $CONTAINER"
echo "$(date +%s)" >> "$RESTARTS_FILE"
echo 0 > "$FAILS_FILE"
docker restart "$CONTAINER" >/dev/null
deadline=$(( $(date +%s) + WAIT_SECONDS ))
while [ "$(date +%s)" -lt "$deadline" ]; do
    sleep 5
    if [ "$(probe)" = "200" ]; then
        log "重启后 /health 200"
        notify "【网关看门狗】deer-flow 网关约 ${down_since} 起不应答，$(date '+%H:%M') 已自动重启恢复。不应答期间在单聊里发的规格图、图片请重发一次。"
        exit 0
    fi
done
log "重启 ${WAIT_SECONDS} 秒后 /health 还不通"
notify "【网关看门狗】deer-flow 网关约 ${down_since} 起不应答，已自动重启，但 ${WAIT_SECONDS} 秒后还没恢复，要人看：logs/gateway-watchdog.log"
