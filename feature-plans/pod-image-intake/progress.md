# POD 单聊只发图快速登记 · 进度

[Last Updated: 2026-11-30]

## 当前阶段

2026-11-13 13:41 网关已上线（一次热重载，Feishu 13:41:39 重连）；人设 13:44 重装。2026-11-30 04:28 引擎加拆解排队、12:19 补强为「最多 8 个 + 按内存放行」，容器 7G，看门狗两级恢复，12:23 人设重装；等下一次一次发很多张图时看排队和内存。

## 2026-11-30 OOM 防护补强（`.pod-memguard-wip`，12:19:05 引擎 / 12:22 看门狗 / 12:23 人设）

- **起因**（用户 11-30 要求复查 OOM 方案的并发和内存）：6G 下最坏情况仍会顶满——常驻约 2.1–2.8G + 6 个拆解各 0.45G + 对话框规格图不限个数（一条消息 20 款就是 20 个进程约 3.4G）+ 长重试的策划不看内存；看门狗唯一手段是重启容器，会打断所有 podctl 后台；没有内存预警。用户定：容器提到 7G、拆解上限提到 8。
- **改动**：
  - 11:13 `docker/docker-compose.cursor-agent.yaml` 6G → 7G，`docker update --memory 7g` 在线生效（`memory.limit_in_bytes` 7516192768，不用重启）。
  - 引擎 14 个文件：新 `memguard.py`（`usage` / `rss_mb` / `ramp_mb` / `room` / `describe` / `doctor_checks`）；`analyze_queue.can_start`（名额 + 内存 + 空闲放 1 个），`request` / `kick` 用它，`DEFAULT_MAX = 8`；`auto_retry` 拆解走 `can_start`、策划 / 二次大变化看 `room`，起了带 pid 记进在跑的；`size_packs.deliver_many`（等空位、每款等内存）；`cli._deliver_sizes` 一条消息一个 `sizes-chat`；doctor「内存余量」；样例、SKILL / usage / guide。
  - 看门狗换成两级恢复 + 内存预警（`scripts/fork/gateway_watchdog.sh`，cron 不变）。
  - 人设「收到图片」那句改成「同时最多拆 8 张，内存紧时更少」。
- **测试**：新 `test_memguard.py` 6 个，排队 2 个、规格图 2 个新用例（26 张起 8 个；5.0G 只放 1 个、3.0G 起到在跑 5 个；长重试 6.0 → 4.3 → 4.0 → 2.0G 逐个放；规格图第 4 个等空位、6.5G 等内存、5.2G 不等）。副本 SQLite 全量 1118 过（353 / 323 / 442）；Postgres（网关容器，两把锁）14 个文件 208 过，改完排队用例后 `test_analyze_queue` + `test_memguard` 19 过；41 项变异全抓到（`/work/tmp/memguard-mutate.py`）；ruff check 干净、没有新增未格式化文件；SkillScan 与底稿相同（8 项）。看门狗：临时容器（网关镜像跑最小 `uvicorn --reload` 应用）验证杀掉 worker 后软拉起、低阈值走内存预警（附进程列表）；上线后用真实容器 + 临时状态目录补测跨天记峰值（放一个假的前一天峰值，日志记出一行峰值）、预警回落清零。
- **上线读回**：`/work/tmp/memguard-deploy.sh` 核对线上 = 底稿后拷入（备份 `/work/backups/pod-blanket-skill-20261130-121904-before-memguard.tgz`）；doctor 0 错误，「内存余量」ok（实占 1.1G / 7.0G，16%），「拆解排队」上限 8；podctl 后台 `oom_score_adj` 500、网关进程 0；两个不在底账的货号走多款规格图：回「这几款都做不了规格图」、没起后台。看门狗 `--dry-run`「内存实占 0.9G / 7.0G（13%）」、12:23:01 cron 真跑写出 `memory` / `peak`。
- **待观察**：下一次一次发十几、几十张图时同时「拆解中」不超过 8 张、内存紧时更少；`logs/gateway-watchdog.log` 每天的峰值行（应低于 85%）；推送群有没有「内存实占」预警或「只重拉了网关 worker」。

## 2026-11-30 网关被 OOM 杀掉后的拆解排队（`.pod-analyzecap-wip`，04:28:25 引擎 / 04:34:31 人设）

- **现象**（用户 11-30 03:00 报「规格图坏了，对话框喊没用，也不自动出」）：网关容器只剩 uvicorn 监督进程，没有 worker；`/health` 容器内外都超时；`gateway.log` 停在 11-29 20:31:45。
- **查明**：
  - 内核日志 11-29 20:36–21:12 网关容器内存组（6G）12 次 OOM，第一次时容器里 26 个 python 合计 6.1G，正好是 20:31 王小雪一次登记的 26 张（S1082–S1107）各自的 `seed analyze`；网关 worker 被杀后 `uvicorn --reload` 不重拉，容器照样 Up。
  - 26 张里 11 张拆解被杀（记 `exited`）；OOM 之前对话框规格图正常（11-29 16:52–19:01 都做好发出，FLR0296 / FLR0118 是没有图案才被要了两次）。
  - 不自动出是另一回事：妙手 11-22 06:58 起没从 Temu 拉到单（`orders_watch` 一直 stalled，mooya `temu_order_lines` 最近 3 天 0 条），没有新动销就不触发。
- **恢复**：03:14:14 `docker restart deer-flow-gateway`（容器里当时没有 podctl 后台），25 秒 `/health` 200、03:14:40 飞书重连、03:15:40 巡检恢复；长重试 03:15–03:44 把 11 张都重拆完。对话框链路给韦笑发了一次 FLRP0999（`sent: true`）。停机期间的飞书消息没有补推。重启清空了 `logs/gateway.log`（dev-entrypoint 用 `>`）。
- **改动**（见 README 关键决策 11-30）：新 `analyze_queue.py`、`oom.py`，`cli`（`seed analyze --detach` 走 `analyze_queue.request`、`_auto_tick` 每分钟 kick、`main` 收尾 `_after_bg`）、`auto_retry`（共用上限、跳过在排的）、`tasks`（`analyze_queued`「排队拆解」）、`shelf`（不能归档）、`queue_view`（算拆解策划中）、`doctor`「拆解排队」、`db` 新表 `analyze_queue`、`maintenance` 清理、`podctl.py` 入口 `oom.apply`；样例 `batch.analyze_max_running: 6`；SKILL / usage / guide；人设「收到图片」第 2 步一句。
- **测试**：新 `test_analyze_queue.py` 11 个、`test_oom.py` 4 个；副本 SQLite 全量 1100 过（390 / 374 / 336）；最终代码相关子集 SQLite / Postgres（网关容器，两把锁）各 157 过；31 项变异全抓到（`/work/tmp/analyzecap-mutate.py`，第一轮漏的「再发一次换到队尾」查出排队时间只到秒、同一秒按编号排，改成微秒并补用例）；ruff check 干净，新文件整份 format、老文件只套自己的行；SkillScan 与底稿相同（8 项）。
- **上线读回**：`/work/tmp/analyzecap-deploy.sh` 核对线上 = 底稿后拷入 17 个文件（备份 `/work/backups/pod-blanket-skill-20261130-042824-before-analyzecap.tgz`）；新表由第一个新进程建出；doctor 0 错误、「拆解排队」ok（上限 6、在跑 0）；新起的出图 worker `oom_score_adj` 300、`plan --derive-due` / `temu sync` 500，网关 worker 0。
- **看门狗**：`scripts/fork/gateway_watchdog.sh` + `/etc/cron.d/deer-flow-gateway-watchdog`（03:45 起每分钟）；用临时 nginx 容器走过连续失败 → 留底日志 → 重启 → 等不回来报群、6 小时内满 3 次只报一次、暂停文件、容器停着不管、恢复清零。
- **待观察**：下一次一次发十几、几十张图时，任务列表前 6 张「拆解中」、其余「排队拆解」，`doctor`「拆解排队」最前面的不超过 60 分钟；网关内存（`docker stats`）不再顶到 6G。

## 已完成

- **补登记盘帅 11-12 漏掉的 6 张**：
  - 拉图：一次性脚本按 6 个消息编号（`om_x100b606c760678…` 到 `om_x100b606c773068…`，17:14:53–17:15:13 发的）调飞书 `im/v1/messages/{id}` 取 `image_key`、再下载原图；6 张都没登记过（按 sha256 查）。
  - 登记：`seed add --from-inbox --uploader feishu:ou_5873…`，结果是 **S336–S341**，上传人记成盘帅（`seed_uploaders` 为 manual）。
  - 拆解：分两批，13:28 跑 S336–S338，13:40 跑 S339–S341。候选表进「盘帅 11-13」（按登记当天算）。
- **fork 代码**（在 `.gw-intake-wip` 里改，底稿是 `.gw-intake-base`，13:33 的线上版本）：
  - 新 `fork/pod_intake.py`（`PodImageIntakeMixin`）；
  - `fork/feishu.py` 把它混在 `ForkFeishuChannel` 最前面；
  - `fork/pod_cards.py` 抽出 `_pod_persona_chat`，快捷查询也改用它。
- **测试**：
  - `test_channels_fork_pod.py` 新增 `TestPodImageIntake`（9 个）和 2 个模块级用例；
  - 容器里的临时副本跑 fork / 飞书 / 渠道相关用例：735 通过、2 跳过；ruff check / format 干净；
  - 变异 14 项全被抓到：正文检查、metadata 检查、按各自消息编号下载、处理后释放 reservation、交回前不释放、拉起拆解、绑定、人设、「之前登记过」也算已处理、删 inbox、开关、20MB 上限、`--uploader`、`_pod_persona_chat`。
- **上线**：
  - 先确认 deerflow 库 `runs` 表没有 running / pending，网关日志最近也没有对话；
  - 4 个文件按依赖顺序一次拷入，只触发一次热重载；
  - 线上目录里 fork 渠道 + 人设测试 221 个通过；
  - 只读冒烟：线上代码的 `_pod_intake_download` 按消息编号取回盘帅那张图，sha256 和 S336 一致。
- **文档**：
  - `DEPLOYMENT.md`「飞书渠道运维 → POD 只发图快速登记」；
  - fork 补丁清单；
  - `SOUL.md`「收到图片」开头一段（已重装）。

## 下一步

- **待手测**：
  - 单聊一张张发 2–3 张图：几秒内回「已登记 S…」卡片，日志有 `[Feishu] pod intake: … created=[…]`，候选表照常出来；
  - 带一句文字发一张图（如「这张授权受限」）：仍然交给人设；
  - 电脑版一次发 5–6 张：只回一张卡片，编号连号。
- S336–S341 重新策划（见阻塞项），出方向后看候选表进「盘帅 11-13」。

## 阻塞项

- **S336–S341 拆解都完成了，第一次策划全卡在 Pattern DNA 编译**（不是本功能的问题，裂变 50 张那一路的）：
  - 现象：6 个都报 `Pattern DNA 编译失败：连不上 mooya：ReadTimeout: timed out`。
  - 原因：mooya 5175 每次只编一条，约 4 分钟一条（13:24–14:05 的完成时间一条接一条）；客户端 `plan.dna.timeout_seconds` 缺省 600 秒；同时有 3 个以上策划时，后面的就等超时了。mooya 编完照样回 200，但这边已经放弃了，编译结果没有缓存，重试要从头编。
  - 处理（用户定）：14:2x 把线上 `plan.dna.timeout_seconds` 调到 1800（备份 `podflow.yaml.bak-20261113-dnatimeout`）。
  - 重新策划交给另一路 14:30 上线的 `batch.auto_retry`（同时最多 3 个，新起的进程都用 1800 秒）。本想自己一个一个跑，发现自动重试已经在跑这几个系列，就停掉了，没有重复策划。
  - 14:43 的状态：
    - S340（F311）已出 35 个方向、在出图；
    - S336 / S337 / S338 在重新策划；
    - S339（F312）、S341（F313）排在自动重试里。
  - 补充（14:3x，另一会话）：S336–S341 的拆解是 13:28 / 13:40 拉起的，进程里还是 13:43 热修前的代码，DNA 编译按 `mooya.timeout_seconds` 60 秒等（`plan.dna.timeout_seconds` 是 13:43 才加的）。14:30 上线的 `batch.auto_retry` 已接手：14:32 巡检拉起 F308 / F311 / F310，成了以后接着拉起 F309 / F312 / F313；15:1x 六个都策划成（33–37 个方向），这一条已解除。
