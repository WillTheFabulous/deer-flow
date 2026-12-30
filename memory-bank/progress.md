# Progress
[Last Updated: 2026-12-30]

## 已完成里程碑

### 2026-12-30 地毯自动上架 + 毛毯勾上马上进「N店地毯已选」（`5bf2d4ee` 14:14；`feature-plans/pod-rug`）

- 做了什么：① mooya 六家地毯店从「只进采集箱」切自动发布，积压 365 款全部上架；②「地毯店铺键」公式改成直接看同一行上毛毯店的勾，不等「毛毯已选」标签（原来中位 12 分钟）；没登记的行收到勾当场登记，地毯没选中的能再勾。
- 关键文件：`views.py`（`mirror_stores` / `mirror_state`）、`rug_tables.py`（`_ensure_formulas` / `_sync_keys` / `_adopt_rows` / `_new_keys`）。
- 验证：真飞书探针（勾上 / 取消几秒内跟上）；SQLite 全量 1312、Postgres 109；线上 3 张表 40 款毛毯勾着、地毯没勾的都在地毯已选里。
- 部署要点：合并前确认没有表格同步在跑；383 张表的公式由表格同步改，新的先改，约 4 秒一张。备份见 `.pod-temu-NOTE.md` 12-30。
- 经验：等程序写标签的筛选天生慢一轮同步，同一行上就有的列直接写进公式；改自动发布前先确认图有人看过（地毯出图没写着装，21 款擦边图随积压发了出去）。

### 2026-12-25 定制款真按定制上架上线（mooya 16:55 上 5175；PR #12，16:59 pull、17:12 开关；`feature-plans/pod-custom-listing`）

- 做了什么：候选表三列（程序提示、人来勾），交单带人标的判定；mooya 按定制价建箱，等人在妙手打开定制开关后自动发布；推送群每天一张「定制款要你处理」；定制款不出规格图、不推图案原图；人手工上掉的由 mooya 认领。
- 关键文件：`custom_marks.py`、`custom_follow.py`、`mooya_listing.py`；新表 `custom_marks`、`custom_progress`。
- 验证：全量 1304 过、Postgres 子集 135 过、变异 27 项全抓到。预填第 1 版回测没全过，`temu.custom.auto` 不开。
- 经验：对方服务升级后多出来的字段，本机存着的旧记录不会自己长出来，轮询按「有没有变」跳过时要单独补；「7 天后不再问」这类期限，碰上人会事后处理的状态要另定。

### 2026-12-22 地毯并进候选表：一张表两套视图 + 迁完 85 张旧地毯表（PR #10 19:09:58；`feature-plans/pod-rug`）

- 做了什么：地毯不再单独建表，候选表上加地毯店的列、「地毯结果」「地毯货号」「毛毯已选」、两个公式和地毯那套画册；表顶「▶ 毛毯选款完成」「▶ 地毯选款完成」各定各的；地毯犹豫期另记 `rug_tick_pending`；`podctl table rug-merge`（缺省只看）迁 12-19 起的旧表。
- 验证：SQLite 全量 1232、Postgres 104、网关 162；预览 85 任务 / 37 勾 / 0 失败，用户确认后 `--apply` 19:20–21:04 迁 85、删 85、0 失败；抽查 S1950 列、视图、表顶、旧表已删。
- 部署要点：等正在跑的表格同步结束再 pull（新旧模块不混用）；`--apply` 前结束旧代码的长驻 `table poll`、导出库备份；迁移用 `docker exec -d` 在容器里跑。备份 `/work/backups/pod-rug-merge-db-20261222-192032-before-apply.json`、数据目录 `backups/rug-merge-20261222-112054/`。
- 经验：每个任务读完旧表到删掉之间有一两分钟窗口，迁移期间让人别在旧表上勾。

### 2026-12-22 表格同步提速第一批 + 到点的勾卡住修好（PR #8 15:02、PR #9 17:26；`feature-plans/pod-table-sync-perf`）

- 做了什么：补授权只授还在的表名、合成一次写（A0）；候选表店铺勾比对、回读循环外读一次元数据（A / B）；写「选中的款」和逐天循环共用 `books.SeedIndex`，归属整表读一次（D2 里的一块）。
- 起因：12-21 一轮 50–174 分钟；12-22 `table ticks` 一张表要 80 多分钟（56 份 × 逐行查 18,092 次归属），325 条到点的勾卡了 5 个多小时。
- 验证：`tests/test_sync_read_once.py` 改前红改后绿；SQLite 全量 1227 / 1228、Postgres 子集 67 / 72。线上 16:39 那一轮 104 分钟，店铺勾比对 30 多分钟降到 1.1；上线后 `table ticks` 每张表约一分钟，18:11 前 325 条全部处理完（地毯 37 条进 `rug_items`）；18:24 起第一轮全用新代码 45 分钟（后 29 分钟 86% 在等飞书：套图列 11.1、补新行 5.5，上架列 0.3，逐行查归属和等写入锁看不到了）。
- 部署要点：只改 `skills/`，主目录 pull 后下一个 `podctl` 进程就用新代码；卡住的 `table ticks` 结束后要手动 `kick_ticks`（巡检 10 分钟才拉一次）。
- 经验：后台进程「跑着」不等于在干活：`bg.running` 只看 pid，进程卡住时巡检不再拉新的，要看进程起了多久。
### 2026-12-19 POD 地毯上线：毛毯 / 地毯分表选款 + 扩图、地毯套图、全自动上架（mooya 22:15 上 5175；deer-flow 22:30 代码 / 22:42 开关；`feature-plans/pod-rug`）

- 做了什么：每个任务两张候选表（毛毯 / 地毯，同一批图各选各的），两张表的「N店已选」带另一品类已选的店；勾地毯店 5 分钟后交 mooya `/outpaint` 扩成 2:3 → 另建地毯款（`assets.status='rug'`）→ `pod_rug` 套图 → 全自动上架（mooya 地毯样板，2–6 店借 1 店样板）；「选中的款」「已上架的款」加品类；地毯规格图 / 定制本期不做。
- 关键文件：`rug.py` / `rug_tables.py` / `rug_canvas.py`、网关 `pod_cards.py`（`pod_rug_add`）；新表 5 张（只加不改）。
- 验证：SQLite 全量 1220、Postgres 相关 168、网关 162、人设 2 全过；线上 `doctor` 地毯 9 项 ok（含 mooya 店铺行两边一致）。
- 部署要点：线上就是 `main`，合 PR #3 后 pull；先上代码再改配置（旧代码不认 `category`）；`podflow.yaml` 加 6 家地毯店（DTA…DTF）进 `temu.auto.stores`、`preset_rug`、`day_blocks: 220`；人设重装。回退 `rug.enabled: false`，细节见 `.pod-temu-NOTE.md` 12-19。
- 经验：三路并行实现时，合并后按合并后的代码重核共享函数的口径（`approved_assets` 带不带地毯款）；外部接口的 502 分清网关层（不记次数）和端点自己判的失败（记次数）。

### 2026-12-15 开通金丹虹、杨笛

- 做了什么：`onboard_member.py add` 建账号（不设密码）。杨笛 `yang***@onetarjz.com` 绑 `ou_8aaca833…`；金丹虹 `jind***@163.com` 17:15 前绑 `ou_cd8dbdb4…`。两人当时都不在「POD 推送」，17:15 金丹虹已在通讯录权限范围。
- 配置：`podflow.yaml` 备份 `podflow.yaml.bak-20261215-members`（加杨笛前）、`podflow.yaml.bak-20261215-before-jindan`（加金丹虹前）。`table.share_edit` 与 `notify.sales.receivers` 两人已加。推送仍只发「POD 推送」群。金丹虹用 `POST /im/v1/chats/:chat_id/members` 拉进群；杨笛当时已在群里。
- 验证：两人飞书绑定各 1；周表格 W44 到 W51 共 12 本（含 4 本续本）补可编辑、0 错误；读回 W51 金丹虹 `perm=edit`，W51 / W50-2 杨笛 `perm=edit`。群成员读回有金丹虹、杨笛。
- 遗留：网页登录没开。

### 2026-12-10 1店上架用礼品折叠图做第一张（20:31 上线）

- 做了什么：用户要 1店上架时第一张换成毛毯礼品折叠图。勾了 `mooya.fold_stores`（`[s1]`）里的店的款入队时交 mooya 新预设 `pod_blanket_fold` / `pod_blanket_2d_fold`（多一张礼品折叠，一套 10 张场景图，`podflow/gift_fold.py`）；本机图位校验不算折叠图，折叠预设缺折叠图按缺图自愈。排图在 mooya：1店折叠图第 1 张、去掉 02，其他店不上它；套图出完后才补勾 1店的款没有折叠图（用户接受）。
- 验证：worktree SQLite 全量 1170 过；新测试 6 个 + 4 项变异；拷入后线上 40 过；网关读回 `fold_stores ['s1']`。mooya 侧 5174 smoke 两套 gate pass、19:47 上 5175、19:49 生产店铺规则。
- 部署：以线上为底三方合并、临时名 + `command mv -f` 拷入，备份 `/work/backups/pod-blanket-skill-20261210-203138-before-foldlead.tgz`；回退删 `fold_stores` 一行。详见 `feature-plans/pod-listing-autopilot/progress.md` 12-10、`.pod-temu-NOTE.md` 同日一节。

### 2026-12-08 工作区推送 GitHub（11-02 以来的 fork 改动）

- 做了什么：分三个提交推到 `origin/main`（公开仓库）：pod-blanket 技能；fork 代码（网关插件 / 飞书渠道 / 网页端 UI / 运维脚本 / compose / 部署配置）；文档（memory-bank / feature-plans / DEPLOYMENT）。推送前给文档和测试里的成员 QQ 邮箱、飞书 open_id、「POD 推送」群 chat_id 打码（11 处）；`pod_cards.py`、`test_channels_fork_pod.py` 按 ruff 格式化（网关热重载一次）。
- 不入库：`.pod-*` 三方合并副本（约 1.2G）和循环软链 `backend/packages/packages`（写在 `.git/info/exclude`）、`docs/` 两份模型消费账单 xlsx、根目录妙手 API 文档 PDF。
- 验证：`ruff check` / `ruff format --check` 全过；`test_weekly_books.py` 17 过（宿主机）；`test_channels_fork_pod.py` 156 过（一次性容器，跑法见 systemPatterns §8 运维）。
- CI（`b8b6381f`）：Lint Check 转绿。Memory Bank Guard 红是 gitleaks 误报（妙手文档 Java 示例 `ak_1234567890abcdef`，11-02 起就红），已加 `gitleaks:allow`。Unit Tests 从 11-02 的 1 个分片红变成 4 个：已确认 `deploy/fork/agents/pod-blanket/config.yaml` 被通配 `config.yaml` 忽略、从没入库，`test_fork_personas.py` 2 个用例因此失败，已 `git add -f`；其余失败要登录 GitHub 看日志，未定位。Skill Review 与 11-02 同一步骤红；Replay E2E 因改了 `services.py` 首次触发，契约层过、渲染层挂在 Playwright 安装。

### 2026-12-07 POD 网页端：前端恢复 + 飞书 POD 推送与功能网页复现（`feature-plans/pod-web-console`）

- 做了什么：前端改生产模式常驻（`next start`，上限 1G，实测 0.09–0.13G；`scripts/fork/build-frontend.sh` 限 6G / 4 核构建）；看门狗加前端检查；`onboard_member.py web` 给只走飞书的 4 人开网页密码（7 人都能网页登录）；引擎 `push_log` / `push_files`（`notify._send` 每发一条飞书消息记一行）；上游全栈插件 `backend/app/channels/fork/pod_web`（侧栏 POD 推送 / 工作台 / 快捷，按原样渲染飞书卡片，复用 `pod_cards` 卡片与按钮逻辑；上传走 `/api/langgraph/fork/pod/…`）；`services.py` 一处挂接点让网页对话写 `channel_user_id`；开 `agents_api`。
- 验证：fork 单测 291、引擎全量 1164 + Postgres 30、UI tsc + 7；上游全量 21401 过（36 个失败都是测试环境，改动前同样失败或副本问题）；预发连线上数据只读联调；线上临时 QA 账号 + 只给 QA 的推送记录，无头 Chromium 走三页、控制台无错，测完删除。23:36 第一批真推送（规格图案卡 + 压缩包）已正确入表。
- 上线：22:05 前端、22:55:32 引擎（备份 `/work/backups/pod-blanket-skill-20261207-225532-before-pushlog.tgz`）、23:08:56 网关（备份 `/work/backups/pod-web-20261207-230855-before-gateway/`），热重载 3 次，没有重启容器。
- 经验：本机 `cp` 是 `cp -i` 别名，非交互拷文件一律 `command cp -f`（一次没覆盖上，前端被旧配置起成开发服务器约 20 秒）；引擎 `ui tasks` 要 30 秒上下，网页 podctl 超时放到 90 秒。

### 2026-12-04 规格图 / 定制成图加设计出血（15:27 引擎 / 配置 / 人设，`feature-plans/pod-size-packs`）

- 做了什么：改好比例以后、交付以前，四边各加 `temu.listed.sizes.bleed_cm`（线上 4）厘米，给工厂裁切公差和毛毯厚度留余量。用户选「边框沿法线拉开」：只拉宽最外一圈和边缘同色的边框带，带以内逐像素不动。新 `podflow/bleed.py`；规格图包开着出血时四张（30x40 / 40x50 / 50x60 / 60x80，同为 3:4 的两张出血像素不一样），定制成图同一项。厘米按工厂尺寸表 1 英寸 = 2.5 cm。
- 验证：新 `test_bleed.py` 6 个 + 规格图 / 定制单 4 个；SQLite 全量 1141 过，Postgres 5 个文件 87 过，13 项变异全抓到。线上 FLR0381 人工拉伸 dry-run：四张 1912x2488 / 1991x2452 / 2042x2426 / 1820x2396，四边 92 / 74 / 61 / 46 px。
- 上线时 litellm 的 `gpt-5.6-sol-high` 上游连接报错，mooya 判档 591 秒失败（不是这次改动）；期间规格图按重试、第 3 次拉伸兜底，出血照加。已做好的包不回头重做。

### 2026-12-03 开通孙楠、郑玮可

- 做了什么：`onboard_member.py add` 建账号（不设密码）。孙楠 `243***@qq.com` 16:59:51 绑定 `ou_99f436f5…`；郑玮可 `110***@qq.com` 17:00:13 绑定 `ou_e3a552d9…`。通讯录权限范围原先按人列出、不含这两人，用户在开放平台加上并发布后才搜得到机器人。
- 配置：`podflow.yaml` 备份 `podflow.yaml.bak-20261203-members`。`table.share_edit` 与 `notify.sales.receivers` 各加两人。推送仍只发「POD 推送」群。
- 验证：`list` 两人飞书绑定各 1；`doctor`「通知方式」仍是推送群、0 error；当场补可编辑，W44 到 W49 共八本都是 3 人、无 `share_edit_error`；飞书读回 W49 / W48-2 两人 `perm=edit`；通讯录取到「孙楠」「郑玮可」，已进 `uploaders` 缓存。
- 遗留：应用没有群成员写权限，要韦笑把两人拉进「POD 推送」（`oc_a44be50a…`）才能收新动销、动销报告和每日销量。

### 2026-11-30 定制订单出图（mooya 12:14 `/direct-edit` 上 5175；13:18 引擎 / 13:19 网关 / 13:19 人设；`.pod-custom-wip`，`feature-plans/pod-custom-orders`）

- 做了什么：单聊「定制 货号 尺寸 内容」（网关 `QUICK_CUSTOM`）或照片图文一起发（人设 `--photo`）→ `podctl custom make`，后台找图案和商品图，交 mooya 直接编辑各改一次（字读回核对），生产图按订单比例交叠线裁切，卡片 + 生产图 + 效果图只发本人。新表 `custom_orders`，kind `custom` 同时 2 单。
- 关键文件：`podflow/custom_orders.py`、`mooya.py`、`listed_table.main_image`、`db.py`、`cli.py`；网关 `pod_cards.py`；人设 SOUL「定制订单」。
- 验证：SQLite 全量 1131、PG 105、36 项变异全抓到、网关 + 人设 231、SkillScan 同底稿；试跑 4 单（FLRP2384 Emma / JUHP2109 Milo / WMT1427 LEO=Oliver；LMT0084 照片 + Max，照片用 AI 生成的柯基样例）都一次读回对上，文字单约 2 分钟、照片单约 3 分钟。
- 经验：根分区曾被各会话 `/tmp` 测试目录写满（清掉 4.2G），测试临时目录改放 `/work/tmp`；一单只收一张照片，图案里有两个相框时放同一张。

### 2026-11-30 OOM 防护补强：按内存放行 + 拆解上限 8 + 对话框规格图一条消息一个后台 + 看门狗两级 + 容器 7G（11:13 / 12:19 引擎 / 12:22 看门狗 / 12:23 人设；`.pod-memguard-wip`，`feature-plans/pod-image-intake`、`pod-size-packs`）

- 起因：用户要求复查 OOM 方案的并发与内存。6G 下最坏叠加仍会顶满：常驻 2.1–2.8G + 拆解各 0.45G + 对话框规格图每款一个进程、不限个数（20 款约 3.4G）+ 长重试的策划不看内存；看门狗只会重启容器、会打断全部后台；没有内存预警。用户定：7G、拆解上限 8。
- 代码：新 `memguard.py`（读 cgroup 实占 RSS + swap，`room` / `ramp_mb`，70% / 规格图 80% / 空闲 85%，doctor「内存余量」）；`analyze_queue.can_start`（名额 + 内存）；`auto_retry` 重活看内存；`size_packs.deliver_many` + `cli._spawn_chat`（一条消息一个 `sizes-chat`、全局 3 个、每款等内存）；看门狗先原样重写 `backend/app/channels/fork/__init__.py` 重拉 worker、不行再重启，加 85% 预警与每日峰值。
- 验证：SQLite 全量 1118、Postgres 14 个文件 208 + 19；41 项变异全抓到；SkillScan 同底稿。读回：doctor「内存余量」1.1G / 7.0G、拆解上限 8，podctl 500 / 网关 0，多款规格图路径不起多余后台，看门狗 cron 写出 `memory` / `peak`。
- 经验：限后台要同时看个数和内存实占（加在跑任务还会涨的）；同类的几件事一个后台按顺序做。

### 2026-11-30 上架积压放行：本机图位核对挡住的 150 单 + 「上架没交出去」提醒（04:46 引擎；`.pod-slotcheck-merge`，`feature-plans/pod-listing-autopilot`）

- 起因：用户觉得很多款没上去。150 单 queued 套图早已出完、货号也有，却从没交给 mooya（最早 10-31），全卡在本机 `temu_assets.slot_problems`：2D 标签 77 款（加标派生副本在本机没有方案 id，11-11 起一款没上过）、重复入图的 28 款（本机清单停在 18 / 19 / 28 张，mooya 已删到 10 张）等。本机拦截只记在本轮 waiting、不提醒。
- 代码：`_delivery` 派生场景图按同一套里标题唯一相同的管线场景图补方案 id；`readiness(slots=)`，mooya 模式 `_local_blocker` 不查图位、交给 mooya 建单预检；`listing_alerts._stuck_alerts`：确认了、套图出完超过 `temu.alerts.stuck_hours`（24）小时还没交的按店 + 原因汇总进推送群（`stuck_repeat_hours` 24）。
- 测试：新 `tests/test_listing_backlog.py` 7 个；合并副本 SQLite 全量 1109、Postgres 相关 73；10 项变异全抓到；SkillScan 与线上相同。
- 上线：规格图任务的拆解排队先上，以 04:30 的线上为底三方合并（重叠样例与 usage.md，0 冲突），04:46:49 拷入，备份 `/work/backups/pod-blanket-skill-20261130-044649-before-slotcheck.tgz`；线上配置不用改。第一轮交出 133 款（含 2D 77 款），「上架没交出去｜15 款」已发群；FLow0747 的 mooya 任务卡在 PENDING（作业已 COMPLETED），04:59 改回。
- 同日 mooya 侧：失败单 95 单全部上架（建箱超时按标题接上老采集箱、老采集箱重发后按妙手发布记录标已上架），3 个超 10 张的包去重；剩下要人定的见 feature 进度。

### 2026-11-30 网关被 OOM 杀掉 6 个半小时：恢复 + 拆解排队 + podctl 先挨杀 + 网关看门狗（04:28 引擎 / 04:34 人设；`.pod-analyzecap-wip`，`feature-plans/pod-image-intake`）

- 起因：用户报「规格图对话框喊没用、也不自动出」。11-29 20:31 一次收 26 张图，26 个 `seed analyze` 同时跑把网关容器 6G 吃满，20:36 起 OOM 杀掉网关 worker；uvicorn `--reload` 不重拉，容器照样 Up，飞书、巡检全停。不自动出另因妙手 11-22 起停单（没有新动销）。
- 恢复：03:14 `docker restart`（重启清空了 `logs/gateway.log`），长重试把被杀的 11 张拆完，对话框规格图给韦笑实发一次通过。
- 代码：新 `analyze_queue.py`（在跑的拆解类后台满 `batch.analyze_max_running` 6 个就排进表 `analyze_queue`，后台收尾和每分钟补拉，长重试共用上限）、新 `oom.py`（podctl `oom_score_adj` 500 / worker 300）；任务「排队拆解」、doctor「拆解排队」、人设一句。宿主机 `scripts/fork/gateway_watchdog.sh` + cron（连续 3 次 `/health` 不通才重启，6 小时最多 3 次，报推送群）。
- 验证：SQLite 全量 1100、最终子集 SQLite / Postgres 各 157；31 项变异全抓到；SkillScan 同底稿；看门狗用临时容器走过各分支；上线后新进程 300 / 500、网关 0。
- 经验：后台进程数要有上限；uvicorn `--reload` 的 worker 死了不会自己起来，要外部探活。

### 2026-11-27 `temu retry` 不再被刷回 +「建箱卡住」提醒发推送群（19:08 引擎，`feature-plans/pod-listing-autopilot`）

- 起因：11-24 Temu 毛毯类目新增必填属性，mooya 建箱两天全失败没人发现（不重试、brief 下失败卡不发）；`temu retry` 会被在跑的 sync 刷回 failed。mooya 同日 19:00 上了建箱重试（业务错误 10 / 60 / 360 分钟，第 4 次才 failed；缺必填属性整店等待、每个窗口试一单），等着的单带 `nextAttemptAt` / `waitReason`。
- 代码：`mooya_listing._reconfirmed`（本机重新确认、mooya 还是同一条旧失败时不刷回）；新 `listing_alerts.py`：样板卡住按店发（6 小时内不重发、恢复发一行）、重试用尽的失败按店铺 + 原因汇总，brief 下也发；`temu.alerts.enabled` / `repeat_hours`（true / 6），关掉退回旧红卡。
- 测试：新 `tests/test_listing_alerts.py` 4 个 + 竞态复现 1 个；合并副本 SQLite 全量 1087、Postgres 相关 93；9 项变异全抓到；SkillScan 与底稿相同。
- 上线：18:51 订单监控先上线，以 18:53:58 的线上为底三方合并（重叠样例与 usage.md，0 冲突），19:08:38 拷入，备份 `/work/backups/pod-blanket-skill-20261127-190838-before-listingalert.tgz`；线上配置不用改。
- 同日 mooya 清了 68 个多图交付包，清好的 7 款上线后第一轮自己交出去；Deer1034 / LMT0802 mooya 补完图后 `scenes refresh` 重拉清单，19:47 前都已上架（见 feature 进度）。

### 2026-11-27 停单提醒与补发 + 每日销量卡分清「订单没进来」（18:51 引擎，`feature-plans/pod-orders-watch`）

- 起因：用户说推送群的动销「完全都是零」。11-22 06:58 起妙手没从 Temu 拉到单（mooya 拉妙手照常成功；妙手 11-22 15:00 后只改过 2 个旧包裹；11-24 重授后也没回来）。群里每天「六店 0 件」，只在最后一行小字写「只进到 11-22 06:58」；「多日无订单」只进待办不推。
- 做了：销量卡三种状态（一单都没进来是红卡「（订单没进来）」、不列 0 件）；新 `orders_watch.py` 每 10 分钟看 mooya `ordersThrough` / `ordersSyncedAt`，停单（妙手 20 小时没进新单 / mooya 3 小时没拉单 / 读不到 mooya）、恢复在推送群各发一张；mooya 60 分钟没再收进新单后补发停单那几天的「（更正）」卡和一张新动销汇总，停单期间的首单不逐款推；`podctl report orders [--gap-from … --send]`。
- 阈值：两批单之间正常最长隔 17 小时，`stall_hours` 取 20（12 小时会每天晚上误报）。
- 验证：SQLite 全量 1081、Postgres 96 + 33、34 项变异、ruff、SkillScan 8 项同底稿；核对脚本在 11-20～11-22 对 SQL 全对上。
- 上线：17:35 临时 `fresh_hours: 0` → 18:51:54 拷入 → 18:52:51 认出停单、群里收到「POD 订单停了」→ 18:54 `fresh_hours` 回 36 → 18:58 人设重装。单回来后自动补发，`/work/tmp/ordwatch-backfill-watch.sh` 盯着并自动核对。
- 经验：缺数和 0 要分开显示；会长时间没新数据的链路，要有「多久没更新」的主动提醒，不能只写在卡片小字或待办里。

### 2026-11-26 六店上架两天全失败：Temu 毛毯类目新增必填「内衬材质」（修在 mooya，只动数据；deer-flow 零改动）

- 现象：用户说点了上架的款很多没出现在店里。11-24 19:49 起 mooya 建箱一律报 `产品属性【内衬材质】必填`。这边照 mooya 状态镜像成「上架失败」，推送又不发失败卡，所以没人发现。11-25 / 11-26 六店一款没上成。
- 原因：Temu 11-24 19:44 起把毛毯类目 11901 的「内衬材质」改成必填，mooya 的 6 个毛毯样板都没有这一项。
- 处理（mooya 侧）：用户定「涤纶 100%」，补进样板店铺模式；5 / 6 店配 `default_stock: 300`。失败单在 mooya 侧用 `temu_relist.py --codes` 分批重试：15:09–17:05 重试 1096 单，1089 单已上架。5 单交付包超过 10 张图，要人删图后重试；2 单还在 Temu 处理中。
- 发现：
  - `podctl temu retry` 在 mooya 模式下会被正在跑的那一轮 `temu sync` 刷回 failed（见已知问题第一条）。
  - 一轮 sync 要处理 1000 多单状态变化时会跑很久（16:36 起这一轮超过半小时），一两轮后才追平。
- 详见 mooya `feature-plans/temu-listing-unify/progress.md` 11-26 条，以及本仓 `feature-plans/pod-listing-autopilot/progress.md`。

### 2026-11-25 裂变节日锁 + 不出中文字（mooya 20:41 上 5175；deer-flow 21:43 上线，`.pod-locks-wip`，`feature-plans/pod-fission-holiday-text`）

- 做了什么：用户要「节日主题的不换节日；参考图有中文字，裂变也不出中文字」，定中文换意思相近的英文、节日图的主题 / 叙事 / 季节方向保留只在同一节日里换。新 S02H（P20）认节日与中文字，存 `fission_locks`；P05 每组带 `holiday_lock`、主题叙事字段换成字典 `holiday_change`；P18 第 6 类「换了节日」、P19 查节日与残留汉字；中文文字单元每个方向强制 D49 改英文（`chinese_text_left`），方向记 `no_chinese_text`，P06 提示词有汉字一律退回；DNA 带英文节日要求与 `english_text_only`（mooya 端改文字契约、编译后删汉字）。CLI `seed locks`、doctor 一行。
- 验证：新用例 24 个；SQLite 全量 1067 过（旧断言 `test_p06_validator_rules` 随汉字检查改）；Postgres 相关 98 过；33 项变异全抓到；ruff / SkillScan 与底稿同。隔离环境真调 S785（圣诞雪人 +「圣诞快乐」）：P20 认出圣诞节、U02 中文；6 个主题 / 叙事 / 季节方向全在圣诞里，中文都改成 Merry Christmas 等；小变化 S06 提示词 0 个汉字、写明整段换成 "Merry and Bright"。mooya 合成图真调 6 条无汉字。
- 部署要点：21:43:25 拷入（备份 `/work/backups/pod-blanket-skill-20261125-214324-before-locks.tgz`），worker 自动交接；读回 B1812（S935 圣诞图的二次大变化）12 个方向都在圣诞里；线上 `podflow.yaml` 不用改（缺省全开），回退写 `plan.fission_locks: false`；已策划的方向不重做，老图下一次策划前补识别。

### 2026-11-24 POD 毛毯上架一套成本（只读；账单在 `docs/consumption_export_20261123_170355_to_20261124_170355_task4264.xlsx`）

- 做了什么：近 24 小时 anyaigc 清单按既有 `scripts/cost` 归因。账单 ¥3,681，POD ¥2,661（裂变 ¥984、套图 ¥1,671、标题 ¥7）。**上架一套约 ¥4.0**：套图 ¥2.51 + 标题 ¥0.01 + 裂变按近 14 天选中率 18.3% 摊到每个选中款 ¥1.49。款已选中再上架是 ¥2.52。这一天参考图 78、候选图 3,605、套图 666、发布 652；待选 46,275。
- 验证：逐模型合计与账单「模型统计」一致。对比 11-12 的 ¥5.80，下降主要来自选中率（8.2% → 18.3%）和候选图单价（¥0.20 → ¥0.14）；套图本身 ¥2.21 → ¥2.51。选中率若回到 8%，约 ¥6。

### 2026-11-23 排队复查：裂变 LLM 名额 6 → 10 + 排队卡预计校准（21:48 配置 / 22:22 引擎、人设；`.pod-eta-wip`，`feature-plans/pod-fair-queue`）

- 做了什么：用户问排队是否合理、并发和速度、要不要加内存。排队按规则生效；裂变卡在自己的 LLM 名额（6/6 占满、生图 8 个平均用一半），过去 4 天 LLM 在途 1.5–50 个时 P06 单个请求都是每秒约 45 token，用户选 `llm_concurrency` 10、`workers` 16；套图卡在 mooya 生图名额（5175 约 15 个、在途 14），内存不是瓶颈，都不动。排队卡：钟点曲线乘最近 3 小时「实际 ÷ 预期」（0.4–2.5，往快里封顶到最快钟点），还没进队的二次大变化按最近每轮几个、前面的方向出完后 20 分钟进队先占位（排两遍）。
- 验证：`test_queue_view` 14 → 20；副本 SQLite 全量 1042、Postgres 137；15 项变异全抓到；线上只读试跑 2.1 秒，刘鸿宇 11-23 预计从 03:39 挪到 05:43。
- 部署要点：备份 `podflow.yaml.bak-20261123-llm10`、`/work/backups/pod-blanket-skill-20261123-222209-before-eta.tgz`；worker 两次自己交接。回退条件见 DEPLOYMENT「出图 worker 多工位」。11-24 03:25 核对后保留：夜里每小时 310–350 个（前几晚 210–253），没有 429 / 5xx。同晚 22:00–01:30 套图变慢是 mooya 5175 的 `gpt-5.6-sol-high` 步骤失败 42–54%（上游回包带非 ASCII 响应头，LiteLLM 报 Connection error），02:00 自己好了，与这次无关。
- 经验：单个请求每秒 token 是模型本身的速度，不能当降并发的依据；校准倍数不能拿今天的样本校准今天，往快里修正要封顶（套图夜里本来就到顶）。

### 2026-11-23 规格图改比例改用 mooya 叠线逐档裁切（mooya 20:21 上 5175；21:03 引擎 / 21:05 配置 / 21:07 人设；`.pod-cropfit-wip`，`feature-plans/pod-size-packs`）

- 做了什么：用户要把出单后规格图升级成 mooya 写好的「叠线逐档裁切适配」，选「mooya 出接口、逻辑只留一份」+「三张都精确比例」。mooya 新端点 `POST /api/service/v1/crop-line-fit` 只回每个比例的 plan；这边 `temu.listed.sizes.engine: crop_line_fit` 时 `decide_lines` 送同尺寸 JPEG + 三个比例 + `keep_tolerance` 0，`check_fit` 核对后 `apply_plan` 先对称裁再拉到精确比例，plan 存 `size_pack_fits`（原图换了重判）；失败照旧重试、第 3 次拉伸兜底；人工 `--method` 不问 mooya；P17 留作回退。
- 验证：新测试 18 个；副本 SQLite 全量 1036、Postgres 56；24 项变异全抓到；mooya 断言 82 / 324、13 项变异。线上 dry-run 两款各约 30 秒；JUHP1446 实做只发给韦笑。
- 部署要点：先上 mooya 端点、再上引擎（样例缺省 p17，只上代码不切）、最后改配置；备份 `/work/backups/pod-blanket-skill-20261123-210319-before-cropfit.tgz`、`podflow.yaml.bak-20261123-cropfit`。回退：`engine` 改回 `p17`。
- 经验：线上配置叠在样例上，样例里的值就是实际缺省，代码缺省被它盖住（测缺省要连样例一起断言）；视觉模型判档同一张图两次可能差一档。

### 2026-11-23 排队卡 + 裂变 / 套图按天按人排队（20:11 引擎 / 20:12 配置 / 20:14 网关、人设；`.pod-fairqueue-merge`，`feature-plans/pod-fair-queue`）

- 做了什么：用户要在飞书里按人、按每天上传的图看从裂变到套图排到哪、预计多久，并让各人出图更均匀。新 `fair_order`（先出更早那天上传的，同一天在出最少的人先领、一样多时排得最久的先领，同一人按上传先后；修改照旧最先），worker 领任务（`batch.queue_order: day_person`，去掉只看最早 500 个）与套图交单（`scenes.queue_order`）共用。新 `queue_view`：按人 × 上传日汇总，速度按过去 3 天整小时都有排队的小时按钟点取中位数；单聊「排队 / 排队 名字 / 我的排队」、工作台按钮、推送群 @机器人（只认推送群、不查绑定）、10/15/21 点推送群定时卡（`notify.queue_report`）。待选不写进卡片。
- 验证：新测试 26 个；合并副本 SQLite 全量 1018、Postgres 121 + 65；引擎 26 项、网关 9 项变异全抓到；线上库只读试跑 0.7 秒。
- 部署要点：18:17 batchrows 先上线，conftest 三方合并 0 冲突；备份 `/work/backups/pod-blanket-skill-20261123-201153-before-fairqueue.tgz`、`podflow.yaml.bak-20261123-fairqueue`、`gateway-20261123-201401-before-fairqueue`；网关拷前确认没有在跑的 run。
- 经验：估速度不能用固定值（套图夜里约 55 套 / 时、白天 10–30）；只认 worker 真会领的方向算「有排队」，否则旧批次里没人领的方向会把速度拉低。

### 2026-11-23 候选表新行成批建 + 删 W47 空文件夹（18:17 引擎；`.pod-batchrows-wip`）

- 做了什么：用户要把逐行写改成批量写。`candidates._add_rows` 没有预留行的新行同一张表攒满 50 行（`_ROW_BATCH`）或换表时 `batch_create`，每批一个 uuid4 `client_token`，重试带同一个，不会建两遍；预留行补图照旧逐行。用户开了 `base:block:delete`，删掉 W47 里 11-21 / 11-22 两对空文件夹。
- 验证：新测试 4 个；SQLite 全量 991、Postgres 38；6 项变异全抓到；SkillScan 同底稿。切换脚本持租约核对 25 张表、0 行多出来，补写从每小时约 570 行变成约 3,300 行，预计 19:15 写完。
- 部署要点：备份 `/work/backups/pod-blanket-skill-20261123-181725-before-batchrows.tgz`。先起 `.pod-batchrows-cutover.py` 守租约，再 SIGINT 旧同步，直接跑 `candidates.sync`，跳过整轮前面几十分钟。
- 经验：停逐行写的进程前，持着租约核对「飞书有、业务库没记」的行；批量写一定带 `client_token`。

### 2026-11-23 周表格写满自动续本 + 飞书 token 续期（16:05 引擎；`.pod-bookparts-wip`，`feature-plans/pod-weekly-books`）

- 起因：用户说 S700 以后周五传的都没出来。裂变早做完了，是 W47 写满了：295 张表 + 5 个仪表盘 = 飞书单本上限 300，复制候选表报 `800080105`。11-20 下午 S706 到 11-22 的 79 张图、3,640 条候选没进表。每轮同步把三千多行各复制一次，从 7 分钟拖到两个多小时，跑久了 token 过期（99991663），11-21 / 11-22 的文件夹第一次就是这样没建成。
- 用户定：还是每周一本，快满时自动续一本；卡住的按原上传日进续本。
- 做了什么：`books.py` 一周可有几本（`2026-W47-2`「…续 2」），新的一天进最后一本没满的（剩不到 120 块 / 15 文件夹就标满续开）；满本里那一天剩下的进续本「11-20 周五（续）」，挪表 / 归档按表所在那本；`feishu.Client` 提前续期、失效重取；同一轮建表失败只试一次；`doctor` 加本周用量。
- 验证：新测试 6 个底稿全红；SQLite 全量 988 过；Postgres 104 过；14 项变异全抓到；SkillScan 同底稿。线上 16:17 W47 标满、续本建好；11-21 / 11-22 在续本重建；16:58 11-20 进「（续）」；候选每小时约 570 行，预计 23:30 写完；推送群发了链接。
- 部署要点：备份 `/work/backups/pod-blanket-skill-20261123-160502-before-bookparts.tgz`，配置不改。上线后 SIGINT 旧同步，`table sync --retry` 清零重试次数。W47 里 11-21 / 11-22 两对空文件夹要人删。
- 经验：按量增长的飞书表要设计续本；长任务的飞书客户端要续 token；逐行循环里前置失败要本轮记住。

### 2026-11-21 套图同时 6 → 12 套（02:35 配置，用户定；运维，零代码）

- 起因：mooya 限流 11-20 修好后配额回到 24，瓶颈变成套图同时 6 套：每小时约 17 套（11-20 20:30–02:30 实测 16.7），前 24 小时新进约 1,136 套，队列 1,762 套。殷慧敏待上架 878 款（11-18 及以前 160、11-19 264、11-20 446）。
- 做了什么：`podflow.yaml` `scenes.max_in_flight: 6 → 12`（备份 `podflow.yaml.bak-20261121-scenes12`），02:35:48 给在跑的 `scenes sync` 发 SIGINT，新进程读到 12。
- 验证（02:42–03:12 每 5 分钟采样）：在飞 12 套；5175 跑满 `BATCH_GLOBAL_MAX_RUNNING=12`，全是套图；配额稳在 24；C 线路每 10 分钟成功率 97–100%、p90 59–117 秒；5175 内存 1.2–1.3G；单套平均 17.3 分钟（最长 26.7）；近 30 分钟完成 19 套（约每小时 38 套），0 失败。
- 风险与回退：5175 的 12 个作业名额是全环境合计，白天 ai_temu 页面作业要和套图抢；生图配额 24 与 5173 共用。回退改回 6（SIGINT `scenes sync` 或等下一个进程）。再往上加没用，得先放大 5175 的合计。5175 重建后的「改回」一律改回原值，mooya `DEPLOYMENT.md` 排空步骤已改。
- 经验：mooya `batch_tasks` 里有 4 个已完成作业遗留的 PENDING（job 303 / 802 / 807 / 808），数 5175 排队时要排除。

### 2026-11-20 裂变图生图与图案提取改走 c 线路 sunburst-c，文生图留在 sunburst（21:39 引擎 / 21:42 配置；`.pod-fanoutmodes-wip`）

- 起因：用户要裂变省钱。账单 11-19 17:40 ~ 11-20 17:40：候选图 ¥806（28%），2.5 key 上图生图每张 ¥0.207、文生图 ¥0.142；c 线路按次每张 ¥0.133。
- 验收：mooya `test-runs/runs/2026-11/20261120-pod-fission-sunburst-c-probe`（35 次付费、$0.76）。c key 26/26 成功、全部 1856x2304、p90 ≤146 秒，同一请求比 2.5 key 便宜：图生图 41%、文生图 17%、图案提取 18%。但 15/26 落低档渠道（output_tokens 160–230），1:1 细节偏软、小字乱码，判据 E / F 不过。用户定：图生图与图案提取换 c，文生图留 2.5。
- 做了什么：fanout 条目可写 `modes`（`stages/common.py::_fanout_items`），`doctor` 查每种出图方式都有模型；配置 sunburst `[t2i]` + sunburst-c `[i2i]`、`pattern_extract.models: [sunburst-c]`；人设小变化那句同步。
- 验证：副本 SQLite 982 过、Postgres 51 过、7 项变异全抓到、SkillScan 同底稿。读回：21:42 起图生图槽位开工时换成 sunburst-c（`slots_synced`），21:46 后图生图全走 c；c 第一级 46/47 成功、p90 101 秒，1 次回落 2.5 key；出过 1 张 1857x2304。
- 部署要点：先上引擎再改配置（旧引擎不认 `modes`，会让两个模型两种都出）；回退顺序相反。备份 `podflow.yaml.bak-20261120-sunburstc`、`/work/backups/pod-blanket-skill-20261120-213941-before-fanoutmodes.tgz`。
- 经验：按次计价线路验画面，必须挑带小字的样本做 1:1 裁切，并按 output_tokens 分组各看一张；缩略图看不出低档渠道。

### 2026-11-20 主动推送挪到五人共用的「POD 推送」群（17:01 引擎 / 17:09 配置 / 17:11 人设；`.pod-pushgroup-wip`，`feature-plans/pod-push-group`）

- 做了什么：用户说主动推送把单聊里喂的图顶上去。飞书每人和同一机器人只有一个单聊，用户选五人共用一个群（取代 11-11「不建群、各收一份」）。新配置 `notify.push_group`：新动销（卡片 + JPG + zip）、动销报告、每日销量、`--notify`、不带接收人的通知都只发群里一份；群里卡片删掉回调按钮（网关只认单聊回调），链接按钮照留；单聊只回本人的请求（登记、查款、规格图、销量）。`podctl notify --create-group` 以应用身份建群（群主韦笑，成员取 receivers，uuid 防重，发说明）。
- 关键文件：`notify.py`（`push_group` / `group_card` / `create_group`）、`digest.py`（`receivers` / `_people` / `group_welcome`）、`cli.py`；新 `tests/test_push_group.py`。
- 验证：副本 SQLite 全量 975 过；Postgres（网关容器）相关 5 个文件 64 过；14 项变异全抓到；SkillScan 与底稿相同。线上：群 `oc_a44b…`（五人），说明和一张测试卡在群里、卡片没有「打开工作台」；doctor 写「发到推送群」；单聊查款卡仍带「打开工作台」。
- 部署要点：应用新开 `im:chat:create`（用户 17:0x 开并发布）。`podflow.yaml` 备份 `podflow.yaml.bak-20261120-pushgroup`，技能备份 `/work/backups/pod-blanket-skill-20261120-170111-before-pushgroup.tgz`。回退：删掉 `notify.push_group`，下一分钟回到逐人发。
- 经验：`ruff format` 在技能目录按默认 88 列，只套改动段时折行会把 `# noqa` 挪到右括号那行而失效；`usefixtures` 已带的夹具不要再写进参数。

### 2026-11-20 殷慧敏昨天 4店 / 6店没上架：套图队列堵着，额度已恢复（只读，无代码）

- 做了什么：11-19 18:39–23:04 她勾的 4店 81 款（Deer0989–Deer1069）、6店 179 款（LMT0385–LMT0564）都是 `queued`、已领号；`LMT0472` 已取消。260 套 `scene_sets` 仍 `queued`，最早 `SS5158`，按 `set_id` 前面还有约 567 套。
- 今早 `gpt-image-2.5-flare` 额度熔断（`anyaigc25_flare` 403）把套图打到数小时。12:53–13:33 盯新提交的 5032 / 5033 / 5035：33 / 50 / 21 分钟出完，`retry_count` 0，04:40 UTC 后没有新的 quota 报错。5017（`SS4567`）备注仍写停止重试，实际已在出图，13:12 出完，没有放回队列。5034 到 13:33 仍在场景出图（约 58 分钟、7 张）。
- 部署要点：无代码、无配置改动。6 个名额、每套大约 20–50 分钟，她的款还要一两天才能开始出套图，出完后全自动上架。
- 17:19 复查：260 款仍未上架（本机与 mooya `temu_listings` / 底账都没有），前面还有 551 套。11-20 全天只出完 42 套（前几天每天 300–400 套），12:00 后每小时 3–7 套。共享生图配额被压在 8–10，`slot_window` 在配额 ≤ 10 时只给 5175 两个槽（日志显示区间 [6, 8)）。同日三人又勾了 1023 套，排在她后面，她自己 4店 160 款、6店 175 款。
- 17:50 更正原因（17:19 那次写成 sunburst 单张 400–1850 秒，不对）：LiteLLM `api_call_logs` 显示上游单张大多 30–90 秒。mooya 两条管线出图出口的 `started` 在 `throttle.image_slot` 之前计时，排队等槽的时间被算成「池内重试」。10–14 点每小时 10–14 个降配额信号，大多超过 850 秒（超过代理总预算 800 秒），同期 LiteLLM 换到第二级每小时只有 1–4 次。配额因此白天天天贴底，11-17 起都是这样。真正的线路问题：07:13 起 anyaigc 账户余额耗尽，所有 key 返回 403，08 点全停；15 点起 2.5 key 的 `anyaigc25_sunburst` 变差，16 点第一级成功 65%、第二级 15%。C key 那条基本正常。用户定修：mooya 17:55 上 5175、18:08 上 5173（耗时改从拿到槽位起算），配额 8 → 13，5175 拿到 5 个槽。
- 花费（anyaigc 账单 11-19 17:40 ~ 11-20 17:40，¥2,873）：候选图 ¥806、gpt-6.1 ¥529、套图 C 线路 ¥377，三项占六成。按天约 ¥2,000–2,600，数字见 mooya progress 11-20。
- 经验：deer-flow 套图慢时，先拿 mooya `[THROTTLE]` 的耗时和 LiteLLM `api_call_logs` 的 `latency_ms` / `pool_level` 对一下，再判断是不是上游慢。配额 ≤ 10 时 5175 固定只有 2 路，加大 `scenes.max_in_flight` 没有用。

### 2026-11-19 裂变方向合理性治理：带主题的主体换成新主题里的对应物 + 出图前三道校验（21:25 引擎；`.pod-coherence-merge`，`feature-plans/pod-fission-coherence`）

- 起因：IMG38835 圣诞老人到了海滩、IMG37911 圣诞树进了万圣节背景、IMG39341 咖啡文字配一堆可乐瓶。矛盾都在 P05 写定：字典 D05–D07 要「主体身份保留」还给跨节日示例；配色被单字段规则锁住；换皮时文字能单独带走题材；二次大变化接手没检查的底图；合理性只靠 P05 自述。用户定：带主题的主体优先换成新主题里的对应物，没有才改选兼容的；只在出图前把关。
- 做了什么：P13 给单元 / 配色写 `theme_tie`；字典与 BIG / DERIVED / COVERAGE_RULE、P05 / P06 / P07 / P14 改写；主题叙事槽位挂 `theme_bound`、P05 回 `theme_fit`，不全退回一次再丢 `theme_conflict`；新 P18 每组复核（退回一次再丢 `coherence_rejected`，调用失败放行）；新 P19 二次大变化底图检查（表 `base_checks`）；`plan --dry-run [--fields]`；doctor 一项。
- 验证：合并副本 SQLite 970 / 0，PG 相关 77；42 项变异全抓到；SkillScan 与底稿同。隔离 home 真调：S434 / S445 主题与季节大改把圣诞树、雪人换成新主题对应物，P19 拦下 IMG38249。
- 部署要点：线上 `plan.coherence_review {enabled: true, kinds: 四类}`、`plan.derived.base_check: true`（备份 `podflow.yaml.bak-20261119-coherence`），回退改 false；595 张老档案没 theme_tie，按需 `seed describe --force`。
- 经验：复核提示词要写「按普通买家第一眼判、不许用『也可能是』圆」，否则 P18 / P19 会放过咖啡文字配可乐瓶。

### 2026-11-19 后台长时间重试：线路类失败按 15 分钟 / 1 / 2 / 3 小时 / 每 3 小时重做，满 24 小时放弃（20:50 引擎；`.pod-longretry-wip`）

- 起因：用户要短重试用完后再有多次长时间重试（线路常挂半小时到 3 小时）。以前拆解 / 策划只等 15 / 30 / 60 分钟三次；P06 5xx 和出图槽位失败、二次大变化、表格 / OSS 满 8 次的都没人再碰（11-05 一天 96 个任务停在 S06、22 个任务槽位全没出成）。
- 做了什么：新 `long_retry.py`（节奏、24 小时放弃、`line_failure`）；`auto_retry` 扩成 analyze / plan / job / derive / table / oss 六类；新 `maintenance.retry_jobs` + `podctl job retry`（只重做没做成的部分）；DNA 补批、套图自愈改同节奏；doctor「后台长重试」。
- 验证：SQLite 948 / 0，PG 相关 131；34 项变异全抓到；SkillScan 与底稿同；上线前只读预演 72 小时内没有待接手的。
- 部署要点：线上 `batch.auto_retry` 改 `delays_minutes [15, 60, 120, 180]` / `give_up_hours 24` / `max_running 6`（备份 `/work/backups/podflow.yaml.20261119-205023.before-longretry`）；回退 `enabled: false`。
- 经验：长重试的放弃要从第一次失败算（`created_at`），不能从最近一次；「线路类」看错误里层的状态码，LiteLLM 会把 403 / 400 包在 500 里。

### 2026-11-19 新动销规格图补漏对账 + 对话框一次要几款（17:56 引擎 / 17:58 网关 / 18:00 人设；`.pod-sizesweep-merge`，`feature-plans/pod-size-packs`、`pod-chat-lookup`）

- 起因：用户说新动销自动出规格图不稳定、要人问。查明自动那路没坏（11-12 以来底账里出现首单的 59 款都做了、推了，只剩 JUH0656 停在 `gave_up`），慢在妙手一天只从 Temu 拉两批单（约 0–1 点、6:30–8 点），白天的单晚 9–15 小时；38 次手动要图里 29 次是系统还不知道出了单。用户选不追实时。
- 做了什么：`size_packs.reconcile`（巡检每 10 分钟，首单在 `temu.listed.sizes.since` 之后：没有包的进队、新鲜的连新动销卡片补；进底账前记的失败重排一次；之后的 gave_up 隔 6 小时再排、留判定；新鲜的做好后补发）；`PgDB.json_text` 认带点的键；doctor 一行；单聊「规格图 A B C」一次几款（最多 20）。
- 验证：合并副本 SQLite 928 / 0、PG 67；引擎 22 + 网关 5 项变异全抓到；上线前只读预演只认出 JUH0656，18:05 补好，`missing` 0。
- 部署要点：17:11 别的会话先上线，三方合并 0 冲突；`podflow.yaml` 加 `since`（备份 `.bak-20261119-sizesweep`），回退删掉它。
- 经验：用户说「有时不自动」先对时间线，看自动那路的产出和上游数据什么时候到；边沿触发的推送要配按状态的对账。

### 2026-11-19 选款表缺一大半：模型漏外壳时程序补上、图案提取被拒改用原图、自动重试认这两类 + 补跑 27 张（17:11 引擎；`.pod-envretry-wip`）

- 起因：11-18 王小雪 / 盘帅 / 殷慧敏 41 张全登记上，16 张拆解失败没表（王小雪 15 张只出 6 张）；11-17 同因卡着 11 张。原因：sunburst 11-18 16:46–17:01 回 500（S01P，8 张）；gpt-6.1-sol 11-17 / 18 高峰时只写 result 本体、可选字段写 null（1300 次退回，三次重答都一样；7 + 11 张）；S574 图案提取被安全拦截。这几类自动重试都不认，精简通知也不推。
- 做了什么：`llm._check_envelope` 没外壳键时包上（status complete，记 `wrapped`）；`schemas.drop_optional_nulls`；S01P 分 `PatternUnavailable`（停下等重试）/ `PatternRefused`（新表 `seed_pattern_skips`，用原图续拆）；`auto_retry` 认「缺少公共外壳」和 `PatternUnavailable`；doctor / 卡片 / `seed show` 写原因。
- 验证：1309 份退回原文回放 1303 份直接通过；SQLite 全量 918 / 0，Postgres 相关 60 + 28；29 项变异全抓到；SkillScan 与底稿同。
- 补跑：17:13–17:20 分三批 `seed analyze` 24 张 + 自动重试接走 3 张，27 张拆解 + 策划全成（S574 再次被拒、按原图走）；18:08 有 26 张候选表、进各人 11-17 / 11-18 文件夹，S491 等下一轮表格同步；11 张起名失败的补了名字。
- 经验：自动重试的瞬时清单要跟着新失败类型走；上游换写法时程序兜底比重答可靠。

### 2026-11-17 对话框查销量不再答旧数：快捷查询多认说法 + 引擎认星期几 + 人设每次现查（20:01 引擎 / 20:02 网关 / 20:04 人设；`.pod-salesweekday-merge`，`feature-plans/pod-daily-sales`）

- 起因：18:50「11-16销量看看」快捷查询认不出（「看看」在句尾），人设没调用工具，复述了 01:14 的 42 件（实际 102 件）。
- 做了什么：
  - 引擎 `resolve_day` 认周X / 上周X。19:26 dbconn 那一轮先上线，两边都改了 `SKILL.md` / `guide.md`，三方合并 0 冲突。
  - 网关 `_QUICK_SALES_RE` 多认单量 / 订单量 / 卖了多少、星期几、句尾「看看 / 呢 / 怎么样」。
  - 人设：数字每次现查。
- 验证：合并副本 SQLite 全量 911（三组并行 11 分钟）、Postgres 18；变异 5 + 6 项全抓到；fork 223；线上 `ui sales --date=周一` 回 11-16 的 102 件。
- 经验：
  - 人设会把对话里早先查到的数当成现状，会变的数字要在人设里写明每次现查。
  - 拷入前一定再比一次线上与底稿：这次中途有别的会话上线，靠这一步拦下来改成三方合并。

### 2026-11-17 业务库连接数满修复：所有进程等模型时放下连接（19:26 引擎；`.pod-dbconn-wip`）

- **起因**：18:18 单聊「规格图 FLow0196」回卡 `too many connections for role "pod_blanket"`（18:20 / 18:25 重发成功）。17:43–18:01 进了 33 张图，每张一个 `seed analyze` 进程、不限并发；等模型时一直攥着连接，策划阶段一个进程 5 条，60 条全是 idle。PG 18 点一小时拒 901 次，11-09 / 11-11 / 11-13 / 11-15 同样。`limits.release_db` 原来只在 worker 里生效。
- **改动**（用户选只改引擎，不限并发、不调上限）：
  - `DB` / `PgDB.release()` 事务外才放；`release_db` 不再限 worker；LLM 退避、`_run_groups` 线程池与主线程、DNA 编译与 `wait()` 前都放。
  - 后台任务连库重试约 2 分钟（前台仍 15 秒）。
  - 连接数满输出 `db_busy`，说明留着 `too many connections`，网关不用改；`auto_retry` 照样重跑。
- **验证**：新增 8 个用例，底稿上全红；14 项变异全抓到；SQLite 全量 910 过；Postgres 相关 10 个文件 118 过，1 个心跳计时用例在负载下偶发失败，单跑副本 / 底稿各 4 次都过；SkillScan 与底稿相同。
- **上线**：备份 `/work/backups/pod-blanket-skill-20261117-192617.tgz`，没重启网关；worker 19:26:55 交接。19:27 新起的 `plan --derive-due` 策划中 0 条连接（老代码 5 条）。详见 `.pod-temu-NOTE.md` 同名一节。
- **经验**：省连接的做法要覆盖所有长等待的进程，不能只做在 worker 里。

### 2026-11-17 裂变 Pattern DNA 输出意图跟随识图：修单幅参考图出 2×2 四宫格（`feature-plans/pod-fission-upgrade`）

- **起因**：用户发现裂变后有的 DNA 图是四宫格重复（IMG34671 / IMG34703，都是 sunburst 图生图），单独用 mooya 工具时没有。两张的参考图 S356 / S347 都是单幅构图的毯子。
- **根因**：线上 `plan.dna.output_intent: seamless_pattern`，mooya 照着编四方连续；IMG34703 的提示词原文是「把非重复的单幅布局改成四方连续」。mooya 单独工具识图后会自动改成独立图案。11-13 起 888 个 DNA 方向 887 条带 four-way / tileable，按 S02 拆解约一半参考图是单幅（scene）、约两成是混合（mixed）。
- **改动**：
  - `dna.py`：`output_intent` 缺省 `auto`，取值校验（`ConfigError`）；`batch_record` 收拢两处批次摘要，加 `output_intent`；方向 plan 的 `dna.output_intent` 记 mooya 实际用的意图。
  - `mooya.compile_pattern_dna`：取值 `auto` 时请求不带这个键，旧版 mooya 照常回（按四方连续）。
  - 样例 yaml 改成 `auto`。mooya 侧 `/pattern-dna/compile` 缺省 `auto` = 识图后按 `pattern_organization` 定，返回体加 `output_intent`。
- **测试**：`test_fission_upgrade.py` 新增 3 个用例、另加 1 条断言；SQLite 全量 903 过、0 失败。6 项变异中 5 项单独变红；没抓到的那项是「代码里的缺省改回」，被样例 yaml 的 `auto` 兜住，线上也读样例。
- **上线**：线上 `podflow.yaml` 17:44 改成 `auto`（备份 `/work/backups/podflow.yaml.bak-20261117-dnaintent`；回退只改回这一行）。mooya 17:49 随另一会话排空后的 HUP 上 5175。真调结果：S347 / S356 → `standalone_pattern`，S476 → `other_organization`。
- **线上首批**：B910–B917 共 8 批，独立图案 4、其他 3、四方连续 1。抽看 F455 / F459 的独立图案 DNA 都是完整单幅、没有 2×2。
- **存量**：已出的 DNA 候选不动，人工不选即可。

### 2026-11-17 妙手订单授权被 Temu 撤销：重新授权、补单、补发 11-16 更正卡（运维，零代码；`feature-plans/pod-listed-monitoring`）

- 起因：14:33 用户查 11-16 仍是 42 件。只读查妙手，11-16 07:30 起一个新包裹都没建，mooya / deer-flow 都不报错。
- 原因（用户查明）：授权后 7 天内 ERP 没有「查询地址明文接口」的导入订单出货行为，Temu 撤销了 1–4 店对 ERP 的授权；他们一直在 Temu 后台买在线物流面单发货。
- 恢复：
  - 16:20–16:34 重新授权并点同步，mooya 17:34 收进 149 行，11-16 = 102 件。
  - 17:38 补发 11-16 更正卡。
  - 补单的新动销 10 款 17:36–17:41 推完；`fresh_hours` 临时 96 兜底、推完改回。
- 保活（用户定，不改代码）：每家店 7 天内在妙手 ERP 里发一单；5店 / 6店 11-19 15:56、1–4 店 11-24 到期。
- 经验：授权被撤销时没有任何报错，只是不来单。

### 2026-11-17 每日销量等单到齐再推 + 卡片写「妙手订单进到几点」+ 人设日期按北京时间（02:15 引擎 / 02:18 人设 / 02:22 网关；`.pod-salesthrough-wip`，`feature-plans/pod-daily-sales`）

- 起因：01:14 用户问「周一销量」，11-16 只有 42 件（前三天 107 / 116 / 123）。查明：
  - 归日与 mooya 拉单都没问题。
  - 慢在妙手：它一天只从 Temu 拉两批单（约 0–1 点、6:30–8 点）。
  - 0 点推送在拉单游标一过零点就发，三天只发出约 40%（11-13 48/107、11-14 约 46/116、11-16 42）。
  - 人设日期按 UTC，把 11-16 说成「今日」。
- 做了什么：
  - mooya `/temu/sales/daily` 加 `ordersThrough`，`complete` 要它也过零点（01:48 只上 5175）。
  - `daily_sales.py` 卡片写「妙手订单进到几点下的单」，`wait_until` 缺省 / 样例 / 线上改 10:00（用户定：等单到齐再推）。
  - `SOUL.md` 重装；`.env` 加 `DEER_FLOW_DATE_TIMEZONE=Asia/Shanghai` 后 pause → 重建网关 → resume。
- 验证：
  - `test_daily_sales.py` 18 个，SQLite 全量 900 / 0；Postgres 18；8 项变异全抓到；SkillScan 与底稿相同。
  - 副本代码只读查线上：11-16「只进到 11-16 07:02 下的单，这一天的数还不全」、11-15「已到齐」。
  - 注入日期读回 `2026-11-17, Tuesday`。
- 经验：游标过了零点 ≠ 上游的单到齐，要看有没有进来过零点之后的单。`.env` 改动要 recreate、重启会清空 `gateway.log`。

### 2026-11-13 5店 / 6店接入全自动上架、订单与表格（18:09 上线；11-15 22:31 补「N店已选」缺画册；`.pod-stores56-merge` / `.pod-stores56b-wip`，`feature-plans/pod-listing-autopilot`）

- 做了什么：`temu.stores` 加 s5「5店 毛毯POD 5店」WMT / s6「6店 毛毯POD 6店」LMT，`temu.auto.stores` 六家；mooya `ai_temu_deerflow` 同 key 两行、`ai_temu` 精作款 05MT / 06MT。查款 `lookup.CODE_RE` 与网关 `_QUICK_ID` / `_QUICK_CODE` 认两位店号开头；技能文档、人设改成六家店。
- 结果（11-15 读回）：381 张候选表补列、重摆完；5店上架 74 款、6店 24 款，3 款失败（1 款定制款；2 款 11-15 06:22 上游额度不足写标题失败，11-16 00:08 重试后已发布）；两店暂无订单；mooya 店铺授权、05MT0001 / 06MT0001 发布记录都认到新店。
- 11-15 发现并修：W46 的「候选表模板」建画册时超时、店铺列已记上，不再重试，从它复制的 17 张新表缺「5店已选」「6店已选」。`_candidate_behind` / `_views_pending` 各加「记下的画册没覆盖店铺列」一条，下一次同步自愈。22:50 已自愈（390 张都有）。22:59 再修仪表盘：建完的不在末尾补组件、没定稿的那天组件变了删掉重建；11-12 / 11-13 被末尾补卡叠在合计卡上的两天手动 `--recreate`。
- 验证：`test_six_stores.py` 5 个、`test_lookup.py` 1 个、网关 `TestPodQuickLookup` 1 个；SQLite 全量与底稿同失败集；变异都抓到；上线前对线上库只读预演。
- 经验：多步升级不要先记「已完成」的半截状态；补齐判断要看实际产物（画册 id），不只看版本号。

### 2026-11-13 每日销量总结：0 点后推「POD 销量｜昨天」、单聊「销量」随时查（19:04 / 19:06 上线；`.pod-sales-wip`，`feature-plans/pod-daily-sales`）

- **做了什么**：mooya 新 `GET /temu/sales/daily`（按北京日汇总订单明细，18:43 上 5175）；引擎新 `daily_sales.py`：两个客户端按妙手店铺合并成各店，合计 / 各店 / 排名前 10 / 订单同步到几点；`digest.run_schedule` 每分钟看，0 点后等订单同步过零点（`complete`）、最晚 01:00 照发给 `notify.sales.receivers`；`report sales` / `ui sales`；网关单聊「销量 / 今日销量 / 11-12 销量」与工作台「销量」按钮；人设 `report sales --to-me`。
- **验证**：新用例 15 个，SQLite 全量 894 / 0，Postgres 15；12 项变异 11 红（1 项等价）；fork 223；mooya 断言 38、9/10 变异红。线上 11-12 合计 89 件、各店与库里 SQL 一致。
- **部署要点**：mooya 排空后热拷 + HUP；引擎拷前线上与底稿 0 差异；线上 `podflow.yaml` 加 `notify.daily_sales`；第一次 tick 只记 `2026-11-12`，今晚发 11-13。
- **经验**：判断一天的订单到齐没有要看增量游标翻到的时刻（`since`），不是同步跑过（`ok_at`）；测试副本跑过 pytest 后要删 `__pycache__` 再做 SkillScan。

### 2026-11-13 裂变 50 张修复：S06 按方向出图方式、DNA 读得到提示词、DNA 与 P05 同时编、编不成补一批（16:02 / 17:30 上线；`.pod-fission-wip`，`feature-plans/pod-fission-upgrade`）

- **起因**：14:00 查库，S06 读的 `variant_view`（给 P06 的白名单）没有 `gen_mode` / `dna`：大变化 / 组合 / 二次大变化每个方向又补成 2 张（一轮约 79 张），DNA 方向 24 个全部「没有编译好的提示词」；DNA 等编译串在 P05 后面，超时整批 empty（F308）。
- **做了什么**：`step_s06` 读原始 plan（`_variant_plan`）；DNA 在 `plan_batch` 开头后台线程编译，编不成普通方向照常出、`dna_backfills` 记一行，巡检拉起单实例 `plan --dna-due` 补一批只有 DNA 的方向；DNA 计划指纹带提示词（否则第二轮撞唯一约束）；`plan.mode_ratio: null` 作回退开关。
- **验证**：新用例 7 个；SQLite 全量 875 / 0（底稿 11 个失败也好了）；Postgres 33；7 项变异全抓到；线上 16:02 后 0 次补槽位、DNA 出完 59 个；`job redo` 24 个失败 DNA。
- **部署要点**：A 单独先上 `stages/job.py`；B 拷前备份 skill tgz + `pod_blanket_20261113_172913.dump`；新表第一次 podctl 时建好。mooya 6 条并发编译 18:13 上 5175（用户选不排空，先等旧代码策划进程跑完），单次 230 → 55 秒。
- **经验**：白名单视图只给提示词用，判断出图方式等落库字段读原始 plan；计划指纹要能区分每一轮新生成的方向。

### 2026-11-13 新动销重做之前没做成的规格图 + `temu listed sizes <货号>` 先查底账（15:27 上线；`.pod-sizeretry-merge`，`feature-plans/pod-size-packs`）

- **起因**：JUH0656 新动销卡写「规格图没做成：JUH0656 不在已上架的款里」。11-12 12:11 有人手动要过它的规格图，当时没进底账，`_listed_sizes` 不查底账就建了行，后台把 StageError 直接记 `gave_up`；11-13 13:57 回填进底账、触发新动销，`enqueue()` 不动已有行，卡片读到旧失败当场发出且不补发。
- **做了什么**：`size_packs.enqueue(retry_failed=)` + `RETRY_STATES`，`digest.queue_first_sales` 用它重排 `gave_up` / `none`；`cli._require_listed` 让手动命令和对话框一样先查底账、不在底账不留记录。
- **验证**：新测试 3 例；SQLite 全量 857 过（11 个失败底稿就有）；Postgres 相关 50；变异 3 项全抓到；SkillScan 与线上一致；线上不存在货号报错不留行。
- **部署要点**：14:30 autoretry 先上线，`cli.py` / `guide.md` 以线上为底三方合并（0 冲突）；备份 `pod-blanket-skill-20261113-152741.tgz`；JUH0656 由用户在单聊发「规格图 JUH0656」重做。
- **经验**：终态（gave_up / none）只在触发它的条件不会消失时才算终；「不在底账」会因回填消失，入口就该拦住，不要留成终态。

### 2026-11-13 殷慧敏「每日选款表」缺失：重跑卡住的 20 张 + 拆解 / 策划自动重试（13:43 热修、14:30 上线；`.pod-autoretry-wip`）

- **起因**：用户说新加的殷慧敏在每日选款表里没有。人员没问题（上传人、姓名、11-09～11-11 的文件夹都在）。她 11-12 19:16–19:24 传的 15 张在 19:41 litellm 重建时 P04 / P05 断连（`LLMResultUnknown`，阶段不重试），没有方向、没有候选表，11-12 文件夹里就没有她。同类还有她 11-09 的 4 张、王小雪 S275。
- **做了什么**：
  - 分批重跑 20 个（`plan --family` 11 个、`seed analyze` 9 个）。
  - 13:43 热修：DNA 编译单独等 `plan.dna.timeout_seconds`（原来 60 秒，每次超时、整批作废），doctor 的 `from .. import dna`。
  - 14:30 新 `auto_retry.py` + 表 `auto_retries`：巡检替人重跑瞬时失败的拆解 / 策划，15 分钟起、翻倍、最多 3 次。
- **验证**：SQLite 全量 854 过（11 个失败底稿就有）；Postgres 相关 33 过；变异 18 项抓到 17；SkillScan 与底稿一致。15:1x 二十张全部策划成（每批 31–37 个方向，F301 只 10 个），都有候选表、进了各自的人员文件夹；自动重试 14:32 起接手盘帅 S336–S341，六个都成。
- **部署要点**：备份 `pod-blanket-skill-20261113-142925.tgz`、`pod_blanket_20261113_142925.dump`、`podflow.yaml.bak-20261113-autoretry`；回退把 `batch.auto_retry.enabled` 改成 false。
- **经验**：精简通知下失败不推，要靠自动恢复；调 mooya 同步长接口要单独给超时；上线后跑 doctor 和全量。

### 2026-11-13 JUH0661 查不到：妙手人工上的款补进底账 + 提示写清原因（13:26 引擎；mooya 13:56 回填，零代码；`feature-plans/pod-chat-lookup`）

- **起因**：用户发「规格图 JUH0661 / JUH0640」都回「不在已上架的款里」。
- **原因**：
  - 本机和 mooya 底账逐款对过，本机不缺。
  - 2店 JUH0617–0661 中有 41 款（10-31 / 11-01）和 JUH0720（11-05）是在妙手里人工发布的。mooya 的发布记录 `temu_publish_tasks` 里有，但没有上架单和底账行，因为 10-30 回填之后没再跑。
- **做了什么**：
  - mooya 5175 容器补跑两个回填脚本（s2 42 款，s1 dry-run 为 0），ai_temu 从 1883 款变成 1925 款；本机 13:57 拉到，精作款表写完。
  - 引擎：`lookup.missing(what=)` 对认不出的货号 / 商品 ID 多写一句底账原因，`_deliver_sizes` 的报错同口径（`.pod-notfound-wip`）。
- **验证**：`test_lookup` / `test_size_packs` 15 个通过，ruff 干净；线上 `lookup JUH0661` 出货号卡（精作款 2026-11-01）。
- **部署要点**：备份 `pod-blanket-skill-20261113-132602.tgz` 和 `mooya_temu_ledger_20261113_131856.dump`；回填脚本没改，外包一层重试（`/work/tmp/mooya_backfill_wrap.py`）。
- **经验**：已上架的款只认 mooya 底账，人工上的款要回填。查漏先看 `temu_publish_tasks`。用户定这次只补一次，不做自动扫描。

### 2026-11-13 POD 单聊只发图快速登记 + 补登记盘帅漏掉的 6 张（13:41 网关；`.gw-intake-wip`，`feature-plans/pod-image-intake`）

- **起因**：用户问传图有没有上限、一张张传「在排队」后没登记上。查实：每张图是一轮人设对话（约 25 秒）、同一会话串行，排队只在网关内存里；11-12 17:18 快捷查询上线时热重载，丢了盘帅排着的 6 张。殷慧敏 S321–S335 是 19:41 litellm 重建打断拆解，由另一路（重跑 + `batch.auto_retry`）处理。
- **补登记**：按 6 个消息编号从飞书拉回原图，`seed add --from-inbox --uploader feishu:<盘帅>` 登记为 S336–S341，分两批拆解。拆解都完成，但第一次策划撞上 Pattern DNA 编译超时（mooya 一次只编一条、约 4 分钟一条，客户端 600 秒）。用户定把 `plan.dna.timeout_seconds` 调到 1800（备份 `bak-20261113-dnatimeout`），重新策划由 `batch.auto_retry` 接上（14:43 时 S340 已出 35 个方向）。
- **做了什么**：新 fork `pod_intake.PodImageIntakeMixin`（覆盖 `_prepare_inbound`），条件是单聊、POD 人设、已绑定、只有图片。满足时逐张按各自消息编号下载 → `seed add` → `seed analyze --detach --notify` → 回编号卡；一张都没登记上就交回人设。`pod_cards._pod_persona_chat` 和快捷查询共用。
- **验证**：容器临时副本 735 通过；14 项变异全抓到；线上 221 通过；只读冒烟按消息编号取图，sha256 和 S336 一致。
- **部署**：确认没有在跑 / 排队的对话后一次拷入（一次热重载）；SOUL 重装。待真实发图手测。
- **经验**：网关热重载会丢掉同会话排队中的飞书消息；改 `backend/` 前先看 `runs` 表和日志。

### 2026-11-13 裂变一轮 50 张 + Pattern DNA（代码+5175 compile 烟测过，待裂变手测；`feature-plans/pod-fission-upgrade`）

- **做了什么**：每方向 1 张；DNA6（mooya compile）+ S9 + B22 + D13；i2i:t2i≈2:1（小变化固定 i2i）；`round_image_cap: 50`。
- **关键文件**：mooya `service_pattern_dna.py` / `service_api`；POD `dna.py`、`mooya.py`、`plan.py`、`job.py`、`podflow.yaml`（备份 `bak-20261113-fission50`）。
- **验证**：mooya `assert_service_api` 298；POD `test_fission_upgrade.py` 7 过；5175 令牌 compile 烟测 6 条（3 i2i + 3 t2i）。
- **部署**：POD `podflow.yaml` 已切（备份 `bak-20261113-fission50`）；5175 热拷 DNA 三文件 + restart。回退换回备份 yaml。待手测整轮裂变。

### 2026-11-12 对话框查款与规格图只发本人（17:17 引擎 / 17:18 网关；`.pod-lookup-wip`，`feature-plans/pod-chat-lookup`）

- **做了什么**：
  - 飞书 POD 单聊里只发一个编号（货号、IMG、S、SS、B、Temu 商品 ID，可带「查」），网关直接回一张卡：店、上架、动销、图案、规格图、套图、所在表格、候选表。
  - 发「规格图 货号」，后台单独做（kind `sizes-chat`），做好只发给本人；已有的直接发。
  - 人设走同样的命令：`podctl lookup … --to-me`、`temu listed sizes … --to-me --detach`。
- **关键文件**：
  - 引擎新 `lookup.py`；改 `size_packs.py`（每款一个租约、`deliver`）、`cli.py`、`digest.send_pack(targets=)`；
  - fork `pod_cards._pod_quick_command` 由 `feishu._intercept_card_command` 调用；
  - `SOUL.md`。
- **验证**：SQLite 全量 846；Postgres 34；变异检查引擎 11 项、fork 7 项全抓到；网关测试 380；线上只读冒烟每次约 3 秒，卡片 1–3KB。
- **部署**：备份 `pod-blanket-skill-20261112-171754.tgz`；线上和底稿 0 差异后直接拷；人设重装。
- **经验**：`--to-me` 用沙箱自带的 `DEERFLOW_CHANNEL_USER_ID`，不靠路径反查。「重置队列行」要放在拿到租约以后，否则会清掉别人做到一半的判定。

### 2026-11-11 补出 litellm 中断丢掉的 POD 图（21:30–21:52，运维，零代码）

- 做了什么：用户要把今晚几次 litellm 重启 / 中断时停掉的出图拉回来。POD 21:07 已 resume、12 条工位在跑（654 个方向排队）；中断留下 9 个「结果未知」槽位（16:11–16:12 worker 进程中断 4 个、18:02:45 litellm 被 OOM 杀 5 个，8 个任务都已 complete）+ J15353（S06 被领 21 次失败）。
- 处理：9 个调用 `podctl reconcile --not-charged`（供应商侧无法核实：当时 litellm 的 `api_call_logs` 已被启动一致性检查清空，备注写明）；J15353 `job redo`。其中 7 个任务所在批次（B473 / B478 / B482 / B487 / B490 / B500）已 done、worker 不领 → 照 `redo_jobs` 用引擎 DB 接口放回 planned（`batch_reopened`）。21:51 全部出完：11 张新图进选款并同步到候选表；批次随 S11 陆续收回 done。
- 经验：见 systemPatterns「经验教训 · 运维」reconcile 一条；`podctl status` 的 2042 个结果未知里大部分是 11-11 之前的旧调用（80 个旧槽位仍是 unknown），这次没动。

### 2026-11-11 gateway 开 `init: true` 回收僵尸进程 + 杀掉跑飞的 grep（运维；叠加文件）

- 做了什么：查 CPU（8 核约 30%，load 3.9）：最大头是 Cursor agent 会话留下的孤儿 `grep`（在 849K 对话记录上 `-o '.\{0,900\}…\.\{0,900\}'` 回溯，1 小时 44 分钟满一核、1.1G），已杀；其余是 podctl 出图（约 70%）、litellm（约 15%）。6796 个僵尸都挂在 gateway 1 号进程 `uv` 下（podctl 后台任务 `start_new_session` 拉起，父进程退出后过继给 1 号，`uv` 不回收），叠加文件给 gateway 加 `init: true`。另：swap 4G 只剩 39MB（litellm 5.2G、Cursor 服务端 node 约 5G）。
- 关键文件：`docker/docker-compose.cursor-agent.yaml`、`backend/tests/test_fork_compose_overlay.py`（新）、`DEPLOYMENT.md`「部署拓扑」、upstream-sync 补丁清单。
- 验证：合并后的 `compose config` 里 `init: True`；gateway 容器 `/app/project/backend` 下新测试 + 上游 compose 测试 9 通过（宿主机 venv 的 langgraph 1.1.9 落后，conftest 起不来）；容器里 `uv sync --locked --dry-run` 无变化；`--dry-run up` 只重建 gateway、挂载一致。
- 部署：一次性脚本 `/tmp/gateway-init-recreate.sh`（日志 `/tmp/gateway-init-recreate.log`）17:36 等到 15 个 `seed analyze` 跑完 → `podctl pause` → worker 1 分钟内停下 → 17:37 `up -d --no-build --no-deps --force-recreate gateway` → 17:38 `/health` 通过、`/proc/1/comm` = `docker-init` → `resume`。容器进程数 6979 → 33。
- 同日 mooya litellm 改 3 个 gunicorn worker（mooya `feature-plans/litellm-multiworker`）：POD 两次暂停配合排空（18:31–18:47、19:07–19:25），`scenes.max_in_flight` 6 → 0 → 6（备份 `podflow.yaml.bak-20261111-litellm`，已复原）；18:59–19:06 litellm 全断 7 分钟期间 POD 在跑，调用超时后按重试规则续上。

### 2026-11-11 巡检超时修复：选款表判断不再每份重算（18:48 上线；`.pod-sizes-wip`）

- 起因：17:13–18:41 的 10 分钟巡检多次被网关 30 秒超时掐断，拉底账（新动销）、出套图、上架的 kick 都轮不到。逐步计时：`feishu_table._has_work` 一次 98.5 秒，`temu.has_table_work` 对 15 份「选中的款」各算一遍全部行的差异（约 5 秒 × 15），`downloads.has_work` 同样（共 6 秒）。
- 做了什么：两者加可选 `memo`，`_has_work` 每轮只算一次（结果不变）；`pattern_jpg.kick` 挪到巡检段最后。
- 验证：新 `test_has_work_memo.py`、相关 15 个文件 204 通过、变异抓到；线上 `_has_work` 98.5 → 14.5 秒，18:50 巡检成功并拉起候选表巡检。
- 遗留：`listed_table._pending` 约 8 秒（每行查一次所在表的列版本）；选款表没活时 `feishu_table.kick` 还要算 `candidates.has_work`（`candidate_stores.has_work` 约 15.6 秒），两项加起来仍可能过 30 秒（19:11 超时一次）。
- 19:15 拉底账单独成后台（kind `pull`，`listed_table.kick_pull`，网关每分钟看、满 `pull_minutes` 2 分钟拉起，租约 `listed_table.pull_lease`）：以前只在 34 分钟一次的候选表巡检里拉，17:51 之后到 19:15 都没拉过；新 `test_ledger_pull.py`、111 + PG 24 通过；上线后 19:15:50、19:17:52 按 2 分钟走。
- 20:53 巡检段不再当场判断表格要不要同步：`feishu_table.kick_check` 只拉起 `table sync --if-needed`（后台先 `has_sync_work`，没活退出），`kick` 照旧；新 `test_tick_light.py`，全量 839。巡检段估计约 4 秒；`candidate_stores.has_work`（15.6 秒）没动，搬到后台算。

### 2026-11-11 动销规格图案包 + 「下载图案」改 JPG + 动销通知发给五个人（16:49 上线；`.pod-sizes-wip`，`feature-plans/pod-size-packs`）

- 做了什么：新动销的款出 3:4（30x40 / 60x80 英寸）、4:5、5:6 三张 JPG，P17（GPT 6.1）判拉伸还是裁切，打成「货号_规格图案.zip」进「已上架的款」/ 精作款新列「规格图案」并随新动销推（卡片最多等 20 分钟，晚了补「规格图案｜货号」）；三张表的「下载图案」和推的原图改 JPG（q95 4:4:4，`pattern_jpgs`，后台 `patterns jpg` 回填 3,686 张）；新动销和动销报告发给 `notify.sales.receivers` 五个人各一份。
- 关键文件：`size_packs.py`、`pattern_jpg.py`、`prompts/P17.md`、`digest.py`、`listed_table.py`、`feishu_table.py`、`notify.py`、`db.py`。
- 验证：SQLite 全量 831、PG 8 个文件 64、23 项变异全抓到、SkillScan 同底稿；线上 FLR0381 / Deer0081 `--dry-run` 都判拉伸（边框）。
- 部署：备份 `pod-blanket-skill-20261111-164822.tgz`、`pod_blanket_20261111_164823.dump`、`podflow.yaml.bak-20261111-sizes`；人设重装；`podflow.yaml` 开 `pattern_jpg` / `temu.listed.sizes`、配 receivers。回退：三处改回。
- 经验：老表升列版本时只重写「缺的列里有内容」的行（`_behind`），否则 3,000 行整行重写；SkillScan 前删 `__pycache__`。

### 2026-11-11 「N店已选」卡片也放「2D 标签」（15:40 上线，视图版本 12；`.pod-storeboard2d-wip`，`feature-plans/pod-label-2d`）

- **做了什么**：用户要「2D 标签也加到选款的画册中」，选了每家店的「N店已选」也加：卡片 = 素材 + 这家店的勾 + 2D（`views.Layout.beside` → `store_cards`）。版本 11 起的表重摆时不再重写「已选中」「待选」和已有店铺画册的筛选（`candidates._FILTERS_SINCE`），守住同日「人手改的筛选不让程序自动改回」；`_views_pending` 改成没归档的、新建的表先摆。
- **验证**：SQLite 全量 818、Postgres 相关 82，6 项变异全抓到；新用例覆盖 v11→v12 只写店铺画册卡片、手改筛选不动、补建画册照写筛选、重摆顺序。
- **部署**：线上与底稿 0 差异直接拷（备份 `/work/backups/pod-blanket-skill-20261111-153909.tgz`、`postgres/pod_blanket_20261111_153910.dump`），SIGINT 旧代码 `table sync`；15:51 起新代码重摆，16:55 247 张全部到 12（一张 12–20 秒，撞 token 过期的一批由下一次同步补上）。只读读回 S271 / S147 / S03（已归档）四个「N店已选」都是「素材、店铺列、2D 标签」，「已选中」筛选没被改。记录见 `.pod-temu-NOTE.md` 11-11 15:40。
- **经验**：升视图版本会让所有表重摆一遍，顺带的筛选重写会撞上「不改回人手改的」这类决定，升版本前先看清 `arrange_views` 会写什么。

### 2026-11-11 套图改成每套随机点缀版或浓烈版（本仓零代码，只改说明文字；mooya `508c411`，16:00 已上 5175）

- **做了什么**：用户要「以后随机的点缀版一半、浓烈版一半」，选按套随机：mooya 服务预设 `pod_blanket` / `pod_blanket_2d` 建 job 时抽一种风格，一套只用一种、仍是 9 张 + 尺码图。这边交单、拉图、压缩包、上架图位都不看风格（`scene_images.vibe` 照存），所以只改了 `SKILL.md`、`references/usage.md`、`references/guide.md`、`config/podflow.example.yaml` 里「点缀版 9 张 / 7 张点缀场景 / 4–8 其余点缀」的说法，免得机器人对用户说错。
- **没改**：`temu_assets.slot_problems` 的「点缀版应当正好 10 张」和 `candidate_stores.OLD_FORMAT_NOTE` 两句提示只在张数不对 / 老格式时出现，留着没动。
- **生效**：mooya 5175 16:00 换上 `508c411`，之后新交的款才会随机；已出的套图和 16:00 前已交的款不变。线上文档是直接改的，没有底稿副本，记在 `.pod-temu-NOTE.md` 11-11 15:50 条，下次从副本上线要三方合并。

### 2026-11-10 候选表「已选中」「N店已选」勾上立刻出现、不放套图行（19:37 上线，视图版本 11；`feature-plans/pod-listing-autopilot`）

- **起因**：用户反映勾了店铺不能马上在「已选中」和店铺画册里看到，以为筛选被改回了旧版。
  - 查下来程序给的筛选没变：11-04 那版「算已选」的公式写成 `勾选框=TRUE`，这在飞书里永远不成立，犹豫期里一直是空的（S218 三款实证）。
  - 有 40 张表被人手改成了「或：各店勾着」，套图行也被筛了进来。
- **做了什么**：
  - 公式里的勾选框直接当条件，「已选中」仍按公式筛。
  - 「N店已选」改成直接按勾选框筛：这家店勾着，且选款结果不为空（v3 `non_empty`），套图行由此排除。
  - 手改过的筛选统一改回来。
- **关键文件**：`views.py`（`pick_formula` / `store_conditions` / `set_filter` 补齐比较）、`candidates.py`（`VIEWS_VERSION = 11`）、`tests/conftest.py`（假飞书 `=TRUE` 不成立）、`tests/test_store_boards.py`。
- **验证**：
  - 先在旧选款表的临时表里实测三种公式写法和 v3 的「不为空」。
  - 测试：SQLite 815、Postgres 137，变异 7/7。
  - 线上读回：11-10 22:22 232 张全部升到 11，四张模板和抽查的表公式与筛选都对。
  - 11-11 实测：犹豫期里 4 款「算已选」都是「是」、都在「N店已选」里；S239 那款不在「已选中」，因为它的「已选中」又被人手改了（当天全扫又有 6 张被人改过）。用户定一次性改回这 6 张（15:2x 已改，复扫全对），以后不让程序自动改回。
- **部署**：SIGINT 了还在按版本 10 摆列的旧代码同步，新代码一次升完。长同步会撞上 token 过期（99991663），没升完的下一次同步接着做。
- **经验**：飞书公式里勾选框直接当条件，`=TRUE` 不报错但不成立；假飞书要照真飞书的行为算，否则测不出来。

### 2026-11-10 候选表「2D 标签」→ 套图交 mooya `pod_blanket_2d`（18:48 上线；`.pod-label2d-stage`，`feature-plans/pod-label-2d`；mooya `0915d7e`，5175 = `63b4787`）

- **做了什么**：候选表店铺列后面加勾选列「2D 标签」，选中那一刻读出记进 `selection_options`，入队时勾了的款用 `mooya.preset_2d`（缺省 `pod_blanket_2d`）；mooya 入包时 7 张点缀场景图加「2D flat printing」（07 / 08 卖点图与尺码图不加），交付清单里是 `file-N`，压缩包 / 交付包 / 上架图照清单走。口径用户定：以选中那一刻为准、交出去后再勾不补；只勾它不算选中；按钮行上勾它算点按钮。
- **关键文件**：新 `label2d.py`；`candidates.py`（列版本 6、视图版本 10、`_read_picks` 多返回 2D、`accept` / `dispatch`）、`candidate_stores.py`（`_apply` 里 `_label_choices`、`checked` / `cleared` / `layout`）、`scenes.py`、`cli.py`（`--label-2d`）、`doctor.py`、`db.py`、`maintenance.py`、`week_migration.py`；测试 `test_label_2d.py`。
- **验证**：stage 上 SQLite 全量 814、Postgres 相关 76；`doctor` 的 2D 预设检查在 mooya 换镜像后转绿。
- **部署要点**：17:51 pickfix 先上，以它为底三方合并 0 冲突；deer-flow 先拷（5175 排空中不交套图），再换 mooya；`table sync` 给 232 张候选表补列、重摆视图。记录见 `.pod-temu-NOTE.md` 11-10 18:48。
- **经验**：网关容器里跑 Postgres 测试要先后拿 `/tmp/podflow-pg-tests.lock` 和 `/tmp/pod_blanket_test.lock` 两把锁，只拿一把会和别的会话同时清测试库。

### 2026-11-10 仪表盘选中数修正：认出机器人自己的改动、换店不撤回、`review restore` 恢复 11 款（17:51 上线；`.pod-pickfix-wip`，`feature-plans/pod-daily-dashboard`）

- **起因**：用户觉得每天的选中稍微不准。只读核查：图表和库逐格一致；232 张候选表对库只差 7 款。根因是「飞书用户 …dcdc」= 应用机器人自己（`ou_` 开头），程序把自己写格子当成人取消店铺勾，11-06 撤回 9 款；换店（取消 1 店勾 2 店）也会先撤回再排队。
- **改动**：`feishu.bot_open_id`（`/bot/v3/info` → meta `feishu.bot`）；`control_event` 整批丢机器人事件、网关学到后入口就丢；回读时机器人不算人；先认新勾再认取消、镜像勾不算新勾；`chosen_at` 记勾的那一刻；`review restore`。
- **数据**：用户确认后恢复 11 款（套图重出）、改回 5 行选中人；rebuild 11-04/05/06/09/10。11-06 选中 482 → 486、没选 13 → 3，「…dcdc」消失。
- **验证**：SQLite 802、Postgres 相关 119、21 项变异、网关 376；飞书逐行读回。
- **经验**：判断「人改的」不能只看 `ou_` 前缀；Postgres 测试要先拿 `/tmp/podflow-pg-tests.lock`（另一会话用这把）。

### 2026-11-10 POD 降本上线：候选图 medium + 套图场景图 sunburst-c（本仓零代码，只改运行配置；mooya `868b041`）

- **做了什么**：`backend/.deer-flow/pod-blanket/podflow.yaml` 的 `format_profiles.blanket_preview.gpt.quality` high → medium（T01 候选图与 S01P 图案提取共用，模型仍是 `gpt-image-2.5-sunburst`）；mooya 服务 API 预设 `pod_blanket` 的场景图改走 `gpt-image-2.5-sunburst-c`（5175 16:57）；litellm c key 改名 + sunburst-c 别名（16:54 recreate）。cheap key（0.594 档）验收不过（t2i 2/9），不用。
- **验收**：mooya `test-runs/runs/2026-11/20261110-anyaigc-25-cheap-sunburstc-probe/RUN.md`；上线后 15 分钟内 2.5 key 上 21 张 1856×2304 候选图输出全是 716 token（high 是 2,938）。
- **恢复**：停摆失败的 1,183 个 job（1,146 个 P06 403、35 个领取 21 次仍未完成、2 个 P06 blocked）`podctl job redo --by cursor-agent` 后自动起 worker（`BG29037`，12 工位）。套图排空用 `scenes.max_in_flight: 0` + SIGINT `scenes sync`，完成后改回 6。
- **经验**：试运行窗口关着时巡检不会为 ready 的 job 拉 worker；`job redo` 走「已选方向」那条路径，会直接起 worker。

### 2026-11-10 新动销带图案原图和所在表格，动销报告去掉滞销和异常（16:16 上线；`.pod-salespush-wip`）

- **做了什么**：用户要新动销带上图案原图和所在的表，三次报告不要「上架 7 天还没出单」和异常。新动销改成每款一张卡：原来那一行 + 「所在表格」+ 图案缩略图，按钮「下载图案」「打开表格」（记录分享链接，直达那一行）；随后一条图案原图文件消息（就是表里「下载图案」那个文件，超过 30MB 不发）。报告只剩「新动销」「今天还有单」，异常不再推送，只在 `report todo` 里。
- **关键文件**：`digest.py`（`_first_sale_card` / `flush_first_sales` 按款记进度、文件单独重试、租约 `digest.sales_push`；删掉滞销、异常和旧状态总结函数）、`listed_table.py`（`pattern_file` / `table_link`）、`notify.py`（`send_file`）；人设 SOUL 同步改掉每小时待办 / 做完回一行的说法并重装。
- **验证**：SQLite 全量 783；Postgres 相关 4 个文件 40；7 项变异全抓到；SkillScan / fork 渠道 / 人设 302；线上只读走查 Deer0081（8.6MB）/ FLR0381（5.4MB）拿得到原图和行链接，`im/v1/files` 上传有权限。
- **部署**：备份 `pod-blanket-skill-20261110-161533.tgz`、`postgres/pod_blanket_20261110_161534.dump`；`podflow.yaml` 不用改。
- **经验**：通知里要带的图和链接都用表格同步已有的那一套（`pattern_links`、`place` / `_places`），推送不另造口径，表里点到的和消息里发的才是同一个文件。

### 2026-11-10 POD 毛毯成本分析（只读，零代码；归因脚本与报告在 mooya `scripts/cost/`、`docs/cost/anyaigc-pod-blanket-cost-20261109-20261110.md`）

- **做了什么**：用 anyaigc 近 24 小时账单（11-09 13:03 ~ 11-10 13:03，13,494 条 ¥3,661）结合 LiteLLM 与 POD 账本 `provider_calls` 逐笔归因。POD 全链路 ¥3,273（89%）= 裂变 ¥2,217 + mooya 5175 套图 ¥1,053 + 上架标题 ¥3。
  - 钱几乎全在出图：候选图 3,446 张 ¥1,886（每张 ¥0.55），gpt-6.1 各阶段只有 ¥253（93% 落在 Codex 0.05 档，缓存命中 77%）。
  - 11-10 04:14 余额耗尽，worker 空转到 10:10、没有自动恢复，实际只跑了 15.2 小时；满负荷一天约 ¥5,100。
  - 近 14 天候选图 21,011 张、选中 1,532 款（7.3%）。
- **待用户定**：候选图 medium（约 −¥1,278）、大变化只出 1 张（−¥818）、出图量按选款能力收（每天少 1,000 张 −¥643）、403 余额不足就暂停加告警、`prices` 填单价开日预算。
- **经验**：POD 与 mooya 共用一把 LiteLLM key、来源 IP 相同，又不带计费上下文，只能靠 POD 账本认（文本按 token、出图按时刻 + 尺寸）；给 POD 单独发一把 LiteLLM 虚拟 key 以后会省事得多。

### 2026-11-09 仪表盘回到按选中日 + 三张表加「下载图案」（19:16 deer-flow、19:44 mooya 5175；`feature-plans/pod-daily-dashboard`、`feature-plans/pod-pattern-download`）

- **做了什么**：
  - 仪表盘回到 11-06 的口径：选中按勾的那天、没选按点「选款完成」那天，套图和自动化上架记回选中日，裂变按发生那天；定稿后回头重算按那天选的款的动静，不限天数。文档归属不变。
  - 「选中的款」的「下载原图」原地改名「下载图案」；「已上架的款」/ 精作款加「下载图案」。
  - mooya 改过字的款下改好的那张：套图里的 `pattern` 图不进交付包指纹。精作款问 mooya `/temu/listed/<id>/pattern`。
- **关键文件**：`dashboard.py`、`feishu_table.py`、`books.py`、`listed_table.py`、`scenes.py`、`packages.py`；新表 `asset_patterns`、`pattern_links`。
- **验证**：SQLite 全量 764，另有 brief 测试 15 个；Postgres 13 个文件 147；变异 16 个全部抓到；SkillScan、渠道、人设 302 通过。
- **执行情况**：
  - `dashboard migrate` 0 错误，W45 / W46 列和 11-03～11-09 仪表盘到版本 5；读回选中 5 / 360 / 172 / 482 / 1 / 0 / 162，和库一致。
  - 选中的款全部改名，1584 行重签；已上架的款本机签 1159 行；回填拉到 47 款改过字的图案。
- **部署**：三方合并（另一会话同时在改线上），5175 排空时剩下的 6 个是自己的套图，没等就重建。
- **经验**：
  - 列名原地改（PUT 字段）比另加一列好：列 id、格子、视图位置都不变，只需成批重签。
  - 老表一次补列加回写上千行时，已有行改成 batch_update，单行 PUT 要写 3 小时。

### 2026-11-09 飞书只推动销：第一次出单马上推，每天三次动销报告，停掉任务汇报

- **做了什么**：`notify.style: brief` 下不再发每小时待办、任务完成回执和失败红卡。底账镜像时首单从空变为有、且在 36 小时内，马上发「新动销」。10:00 / 15:00 / 21:00 的报告改成新动销 / 今天还有单 / 上架超过 7 天没出单 / 异常。出图、套图、上架照常跑。
- **关键文件**：`digest.py`（`sales_view`、`flush_first_sales`）、`listed_table.pull`、`temu.notify_failed`。
- **验证**：`tests/test_brief_notify.py`、`tests/test_listed_monitor.py`。
- **部署**：技能目录挂在网关容器里，下一分钟巡检即生效，不用重建镜像。回退改 `notify.style: full`。
- **经验**：历史首单回填和「刚出单」长得一样，只推首单时间在新鲜窗口内的，避免一上线把旧款全推一遍。

### 2026-11-09 已上架款监控：妙手接口梳理 + 「已上架的款」/ 精作款 12 列 + 销量按行改由程序写（13:57 上线；`feature-plans/pod-listed-monitoring`，mooya `temu-listed-monitoring`）

- **做了什么**：
  - 读妙手 PDF（1297 页），对四家店只读实测，写出 `miaoshou-fields.md`：哪些能记、口径、示例 SQL。
  - 订单 Token 11-07 由用户授权后订单同步进妙手。
  - mooya 迁移 0070 + `monitor.py` 算底账监控列；deer-flow 把 `monitor` 写进 12 列程序列。订单同步上了的店，销量几列改由程序写；「POD 待办」加授权到期 / 订单断了的提醒。
- **关键文件**：`listed_table.py`（列版本 3、`program_owned`、`monitor_cells`、`_same_cell`）、`digest.py`（`store_alerts`）、`tests/test_listed_monitor.py`。
- **验证**：SQLite 全量 769、Postgres 相关 62、13 项变异全红、SkillScan 170。
- **部署**：按 `.pod-temu-NOTE.md` 流程拷入，备份 `pod-blanket-skill-20261109-135611.tgz` / `pod_blanket_20261109_135611.dump`。
- **16:04 补拷**：`_pending` 让老表里带监控数据的行也算待写，之前 65 张老表永远补不上新列。之后每轮表格同步补 80 行，2851 行今晚写完。
- **经验**：
  - 妙手账户级每秒限流在 1 秒间隔下几乎必触发，网关 5 秒超时也时好时坏。批量只读同步要放慢、限流原地重试、按页提交，否则回填一直翻不过去。
  - 半托订单层金额妙手全空，只能按申报价算。

### 2026-11-09 修「点了选款完成没反应」：业务库连接上限 30 → 60，表格事件失败退避重交（13:17 上线）
- 起因：用户反映在候选表点「▶ 选款完成」后表名不带「选款完成」。只读核实：表名规则没问题；11-04 03:25（S60）之后程序一次「选款完成」都没执行过。飞书事件送到了，`podctl table control` 却连不上业务库（`too many connections for role "pod_blanket"`，11-03～11-06 每天 50–100 次）；网关失败后只记日志、把这批记录丢掉。连接是阵发打满的，比如 11-06 13:48 一次登记 11 张图、11 个拆解进程同时跑。巡检兜底在连接满时自己也停摆，那几次的勾为什么没被它接住没查清。
- 做了什么：`ALTER ROLE pod_blanket CONNECTION LIMIT 60`（实例当时约 77 / 200）；fork `pod_cards._pod_bitable_flush` 遇到临时错误（连接数满 / 连接失败 / 库在启动或恢复 / 超时）就按 20 / 60 / 120 / 300 秒重交，同表新到的记录并进同一批，`_pod_bitable_stop` 一并取消；每批交出前记 info `table= records= attempt=`。
- 验证：容器里 `test_channels_fork_pod.py` / `test_channels_fork.py` / `test_fork_personas.py` 205 通过，新增 6 个用例，6 项变异全抓到，ruff 干净；`doctor` 读到上限 60。上线后日志里马上有人勾表、逐批交出成功。
- 部署要点：改 `backend/` 文件会热重载网关；这次分了几次保存，重载期间丢了 2 个事件（勾还在表里，巡检会补）。之后改网关代码先在别处拼好、一次写入。
- 待验证：用户再点一次「选款完成」，看 `[Pod] bitable control` → `accept` 后台任务 → 表名变成【…·选款完成】。

### 2026-11-07 每日仪表盘：一张图的数归上传日
- 做了什么：选中、没选、裂变、套图、自动化上架都算在参考图上传的那一天。几天后再选，上传日那一行重算（含待选），不再用 7 天截断。精作上架仍按上架日。列名「按选中日」改成「按上传日」。
- 关键文件：`dashboard.py` 的 `_upload_days` / `_due_follow`，`tests/test_dashboard.py`。
- 验证：`test_dashboard.py` 全绿。线上 W45 列版本 4，11-03～11-07 仪表盘重建为组件版本 4，0 错误；定稿时间未改。

### 2026-11-07 裂变策划改造：主题大改加码、小变化全幅换皮、合理性与大类、质检抽样、假设并入描述（01:45 上线；`feature-plans/pod-blanket-agent`）
- 起因：用户反映 IMG16273 这类二次大变化和原图几乎一样。只读回溯：S150 → 小变化 V7866（教堂换古井）→ 二次大变化 V9057 改主题只加谱册、改两块文字；根因是主题大改没下限、P04 把主题锁在原主题内（「新增主题须送审」，11-01 以来 202 个改主题方向约 45% 带这句）、二次大变化保留项过宽被 P06 照抄、小变化只动两处。用户又定：小变化要绝大部分物件都变（不改风格构图）、所有变化合理且策划时看原图、换主体不跨大类（模型判大类）、把质检抽样 / P03 并入 P13 / 三处组合同机制一并做。
- 做了什么：字典 D05 / D06 / D07 加 `big_change`（可跳出原主题），P04 / P05 / P06 / P07 文案 + `theme_scope_free` 过滤旧送审条目，二次大变化只保新主体；`plan.coverage`（槽位带其余可见单元的覆盖池，P05 每单元至少改一处，不足 70% 退回重写一次再丢 `low_coverage`，历史 / 指纹只算锚点，简述汇总「其余」行，三处组合同机制）；`plan.p05_image`（P05 附参考图 / 底图）+ `concept` / `coherence_checks`；P13 `category` / `core_appeal` / `hypotheses`，P14 不跨大类；`qc.sample` / `qc.observe_only` + `report qc` + 选款卡「质检抽检」；S03 从描述落库。
- 关键文件：pod-blanket `stages/plan.py`、`subjects.py`、`stages/common.py`、`stages/job.py`、`stages/seed.py`、`stages/profile.py`、`report.py`、`cli.py`、`doctor.py`、`ui.py`、`directions.py`，`prompts/P02 P04 P05 P06 P07 P13 P14`，`schemas/P05 P13`，`references/field_dictionary.json`，新测试 `test_coverage.py` / `test_theme_scope.py` / `test_qc_sampling.py`；文档 SKILL / guide / usage / runbook、`POD毛毯裂变维度.md`、`excel-sync-2026-11-06.md`。
- 验证：SQLite 全量 763、Postgres 相关 105（容器里跑）、20 项变异全抓到、SkillScan 同底稿、5 个场景预览新开关关着逐槽位一致；上线后 doctor 66 项（新增 2 项通过）、worker 自动交接。
- 部署要点：线上 `podflow.yaml` 新增 `plan.coverage` / `plan.p05_image`，`qc` 改 `enabled: true` + `sample: {small: 0.3}` + `observe_only: true`；备份 `pod-blanket-skill-20261107-014411.tgz`、`pod_blanket_20261107_014411.dump`、`podflow.yaml.bak-20261107-replan`。回退换回配置备份即可。
- 经验：shell 里残留的 `PODFLOW_TEST_DATABASE_URL` 会让宿主机 pytest 全部走 Postgres 而报 psycopg 缺失——变异验证先跑一次「干净代码应通过」再信结果；Postgres 子集在网关容器里跑。

### 2026-11-06「选款表」按人打开（15:47 引擎 / 15:49 网关；`feature-plans/pod-weekly-books`）
- 起因：用户要在飞书会话里点的「选款表」默认打开这周的选款表。用户定：落到这周周表格里点的人自己的候选表（他这周最近一次上传那天），这周没传过图落今天的仪表盘；工作台、已选款卡、套图出完卡、机器人回复里的链接都这样。
- 做了什么：引擎新 `table_links.selection(ctx, viewer)`（那天几张时有待选的里最早上传的优先，都选完给最晚的，带「待选」视图，已归档不算；兜底今天的「选中的款」/ 周表格）；`ui dashboard|gallery`、`table status` 加 `--viewer feishu:<open_id>`，不传读 `DEERFLOW_CHANNEL_USER_ID`；`table status` 另给 `url_for` / `selected_url`；套图卡按推送会话的人。网关 `pod_cards._viewer_args`，每次渲染带点卡的人。人设第 52 行同步。
- 关键文件：pod-blanket `table_links.py`（新）、`ui.py`、`cli.py`、`scenes.py`、`tests/test_selection_link.py`、SKILL / guide / usage；`backend/app/channels/fork/pod_cards.py`、`backend/tests/test_channels_fork_pod.py`；`deploy/fork/agents/pod-blanket/SOUL.md`。
- 验证：SQLite 全量 741、Postgres 相关 53，变异 20 + 5 全抓到，容器里 fork 渠道 / 人设 / SkillScan 369；读回：刘鸿宇 → S132、王小雪 → S173、盘帅 → S150、韦笑 → 今天仪表盘。
- 部署要点：引擎直接拷（线上 = 底稿）；网关热重载 25 秒、飞书重连。已发出去的卡片链接不变，点「刷新」换新。

### 2026-11-06 每日仪表盘：选中、套图、上架按选中那天算、算给勾的人（02:46 上线；`feature-plans/pod-daily-dashboard`）
- 起因：用户看到刘鸿宇 11-05「自动化上架 236」却没选那么多。查库：旧口径按上架那天、记在上传人名下，没算错，但 219 款是他 11-04 17:00 勾的；记在他名下的 11-05「选中 18」是盘帅勾的。用户定：当天选的款之后哪天出套图、上架都算回选中那天，扔图仍按上传时间。
- 做了什么：选中 / 套图生成完成·失败 / 自动化上架（含本周、累计）按选中日、算给 `store_listings.chosen_by`；没选算给 `decided_by`；扔图 / 裂变 / 待选仍按发生时间、算给上传人；精作上架按上架日。定稿后 `dashboard.cohort_days`（7）天内回头重算（快照不动、数没变不写飞书）。维度「上传人」→「人员」、四列加「（按选中日）」，旧表原地升级（选项带 id 改名、视图改名、库里 dim 改）。人设同步改口径。
- 关键文件：pod-blanket `dashboard.py`、`tests/test_dashboard.py`、`tests/conftest.py`、SKILL / guide / usage / 示例配置；`deploy/fork/agents/pod-blanket/SOUL.md`。
- 验证：SQLite 全量 737、Postgres 相关 48；25 项变异全抓到；读回飞书：11-05 刘鸿宇选中 37 / 已上架 36、整体 172 / 158，11-04 刘鸿宇 263 / 261、整体 360 / 357。
- 部署要点：拷 7 个文件后跑 `dashboard migrate`（W45 列版本 3、11-03～11-06 仪表盘重建，0 错误）；02:59 定时刷新已带上定稿的 11-03 / 11-04。
- 待办：「飞书用户 …dcdc」（4 款）不在通讯录权限范围，等用户说是谁再手填 `table.uploader_names`。

### 2026-11-05 按上传人分文件夹补齐 + 每人自己的「已归档」（20:06 上线；`feature-plans/pod-weekly-books`）
- 起因：用户要每天的文件夹里按上传人分子文件夹、他的候选表都在里面，归档也按人分。线上查出 11-04 的 15 张一直没挪（名字在别的日子取到后 `waiting` 返回假），老任务之前定了不挪。
- 做了什么：修 `waiting`；补登记 68 个老任务（盘帅 46、王小雪 9、韦笑 7、刘鸿宇 6）并按人放，`queue_people` / `table people` 排表；文件夹名带日期「张三 10-26」，归档进和他的文件夹并排的「张三 10-26 已归档」（用户选）。
- 关键文件：pod-blanket `uploaders.py`、`books.py`、`candidates.py`、`cli.py`、`tests/test_uploader_*`、`tests/conftest.py`。
- 验证：SQLite 全量 732、Postgres 相关 81；变异全抓到；读回 W44 / W45 各天认得出上传人的表都在人的文件夹或「已归档」里，`unplaced` 全空。
- 部署要点：线上撞上两条飞书限制——文件夹同一本里不能重名（800010106）、只能套两层（800010107），第二、三次上线就是修这两条；20:06 那次以另一会话直接改过的线上为底合并（按语法树核对函数）。
- 待办：10-28 留着一个空的「盘帅 10-28」（删要 `base:block:delete`）；S01 认不出上传人。

### 2026-11-05 每日仪表盘定稿改到第二天早上 9 点
- 做了什么：前一天不再过零点就收。零点到第二天 09:00 继续刷新（含快照），到点才定稿；过了 9 点两小时以上才跑到的，快照留最后一次。哪一天发生的事仍按零点分界。
- 关键文件：`dashboard.py` 的 `_finalize_at` / `_close_plan`，`tests/test_dashboard.py`。
- 验证：午夜用例改为 00:05 不定稿、09:00 才定稿。已定稿的 11-03、11-04 不动；11-05 在 11-06 09:00 收。

### 2026-11-05 每日仪表盘：编辑者可见 + 当天每 5 分钟刷新
- 做了什么：周表格高级权限下新建仪表盘只有可管理的人能看。建好后给编辑者和阅读者补「仅可阅读」（`grant_dashboards_read`，记 `readers_granted`）。当天刷新改为 5 分钟，`dashboard.kick` 每分钟看一眼，不跟 10 分钟总巡检。
- 关键文件：`books.py`、`dashboard.py`、`cli.py`、`tests/test_dashboard.py`、线上 `podflow.yaml` 的 `refresh_minutes`。
- 验证：`test_dashboard.py` 14 个通过。回退间隔：把 `refresh_minutes` 改回 30。
- 部署：代码在挂载的 skill 里，下一次 `podctl` 即生效；已有的 11-03～11-05 要跑一次 `dashboard sync` 才补权限。

### 2026-11-05 裂变：减小变化、四类方向加重、主题季节保底、元素增删（10:07 上线）
- 做了什么：小变化 30 → 16、大变化 24 → 38（单字段大改 22 + 三处组合 16）、二次大变化 16 → 22；配额七类（加配色 / 布局 / 主题季节 / 加元素 / 删元素），主题季节单字段大改 3 + 二次 3 保底；`plan.focus_weights` 四类 ×2；整体配色进单字段大改，按 16 种色彩基调清单分；字段字典 0.6 维度 15 元素增删（D61 / D62 加，D63 删）；画面丰富度按可见单元数分档（≤ 3 主体少：小变化 8、大变化 33、二次 21 并加元素；≥ 15 丰富：少量删元素），`plan.by_richness` 覆盖。
- 关键文件：`fields.py`、`subjects.py`、`stages/plan.py`、`doctor.py`、`field_dictionary.json`、P02 / P04 / P05 / P06 / P13；新测试 `test_element_ops.py` / `test_theme_quota.py`。
- 验证：副本 `.pod-elements-wip`；SQLite 729、Postgres 60；20 项变异全抓到；跨版本对照新开关全关逐槽位一致；线上 10 个系列只读预览数量按档位出；上线后 `doctor` 通过。
- 部署：备份 `pod-blanket-skill-20261105-100230.tgz`、`pod_blanket_20261105_100622.dump`、`podflow.yaml.bak-20261105-elements`（换回它即回退）；Excel 同步清单 `excel-sync-2026-11-05.md`。
- 经验：新功能挂在开关后，并用「同场景两版代码各出一次预览、逐槽位比对」证明开关全关不变，比只跑旧测试可靠；按比例写的配额先定个数再反推比例，注释里写出折算后的个数。

### 2026-11-05 `/work` 第三次写满 → pod-blanket 素材清理改每小时、本机只留 2 小时（10:31 / 13:53 生效）
- 事故：07:43–10:04 `/work` 100%，共享 Postgres 写 checkpoint 时 PANIC、约每 1.5 秒崩溃重启一次，mooya 5173 / 5175 / 5174 登录失败（首页与 `/api/health` 仍 200）。根因：本机素材 58G 全是 3 天内的（11-03 20.1G、11-04 30.9G），每日按 3 天清的 cron 当天删了 0 个。10:04 腾出空间后 Postgres 自动恢复（不用重启），10:05 手动 `storage prune --older-than-days 1` 删 16871 个（43.4G），10:12 5173 登录成功。
- 做了什么：新 `scripts/fork/pod_storage_prune.sh`（flock；默认 1 天，数据目录所在盘剩余不足 20G 当次 0.25 天；日志写清理前后剩余空间）；`/etc/cron.d/pod-blanket-storage-prune` 改成每小时第 15 分钟调它（10:31 crond 已重新加载）。
- 验证：dry-run 三个分支（1 天 33 个 / 0.25 天 7420 个 16.4G / 锁被占用时跳过）；正式跑删 33 个；`storage status` 44942 已传、35 待传、没有卡住的；随机抽两张已删的从 OSS 拉回 0.22 / 0.14 秒（sha256 校验）。
- 13:53 用户定图片只以 OSS 为准、本机只做写入中转：脚本改按小时（`POD_PRUNE_HOURS` 默认 2，剩余不足 20G 时 0，非数字报错退出），当场删 8496 个副本 18.6G，`/work` 余 56G、本机素材 1.3G；`storage status` 45747 已传、0 待传；8MB 原图 0.21 秒拉回。没做成完全不落本机：写入先落本机再后台上传、读取按文件路径读，直接读写 OSS 要重写存储层。10:05 清理后 1 天前的图被拉回 0 次。
- 遗留：产出为什么从每天 3–5G 涨到 20–31G 没查；没有低余量告警；根盘 `/` 只剩 2.5G（见「待办 TODO」）；明天看拉回次数与交付包 / 拼图耗时，慢了把 `POD_PRUNE_HOURS` 调到 6。

### 2026-11-04 既有角色原创化 + P06 容错（22:26 上线；`feature-plans/pod-known-characters`）
- 起因：当天 P06 失败 44 个——约 32 个是 F102（《圣诞夜惊魂》）/ F101（格林奇）方向保留原角色，和「不出现可识别的既有角色」冲突；7 个是 18:30–19:05 上游外壳少最外层 `}`（81 份补上全能解析）；1 个被「预算批准令牌」那句带偏。用户定 IP 参考图照样做、角色都换成原创。
- 做了什么：新 S02K（P16，`stages/known.py`，表 `known_characters`，`seed known`）认出 IP 单元；策划时这些单元的组合不进池，三类槽位都带强制换主体（`forced`，P14 轮流 `known_cast_count` 套），方向写 `originalize` 给 P06 / P07，二次大变化照抄；`llm` 只补顶层截断的 `}`，P06 blocked 不再为缺提示词重答；P06 删预算令牌句。回退 `plan.known_characters: false`。
- 验证：SQLite 全量 709、Postgres 相关 80 + 13、24 项变异全抓到、SkillScan 与底稿一致、backend SkillScan / 人设 / POD 渠道 295；线上 S110 / S107 都按组单元认出（U01）。
- 部署要点：以 22:2x 线上为底三方合并（另一会话改过 `guide.md`），拷前备份 `pod-blanket-skill-20261104-222556.tgz` + `pod_blanket_20261104_222556.dump`；worker 34 秒后交接新代码；先停 F102 未开始的 8 个方向，7 个失败任务 `job redo`。
- 22:58 热修：F102 的 B200 空批次——新主体名单截到 24 字，12 人群像名单残缺，P05 全跳过、系列被标耗尽；`swap_limits` 按成员数放宽、P14 组单元列全并守住原图气质，F102 在库里改回 approved 后重策划。F101 B201 收下 37 个，17 个因格林奇台词（关联文字）被 P05 跳过。
- 首轮（到 11-05 01:54）：全部系列 295 出 / 14 败（非 IP 212 / 3），P06 每任务约 1 次调用；F102 B203 50 个出 40 败 1，抽看三类都认不出原角色；F101 B201 + B205 出 43 败 10（8 个是格林奇台词 S107-E25）。
- 11-05 02:22 作品关联文字也强制改写（用户定）：P16 看文字单元（只标台词、角色名、作品名），文字单元每个方向强制 D49 整段改写（不经 P14）；全量 711、Postgres 37、9 项变异全抓到；S107 认出 U23「Stink Stank Stunk」，F101 重策划。
- 遗留：F102 已出 6 张、F101 IMG10333 仍是原角色，用户自己在候选表里处理；分组原因在全是 IP 的图上仍写「没有能换的主体」（只在批次记录 / 预览里）。

### 2026-11-04 选款模板只留根目录那一本给人改
- 做了什么：周表格不再关掉高级权限。编辑者对「模板」文件夹里三张模板表只读，其余表可编辑；候选表改名后按新表名补可编辑。封面只改根目录「POD 选款表模板（勿改）」，从下一本周表格生效。本周新表仍从本周副本复制。可管理的人仍能改副本。
- 关键文件：`books.py`（`lock_book_templates` / `grant_editor_edit`）、`candidates.py`、`listed_table.py`、`doctor.py`、`tests/test_weekly_books.py`。
- 验证：`test_weekly_books.py` 16 项过。
- 部署要点：代码在挂载目录里，下一次表格同步给已有周表格补锁。编辑者确认模板表不能改、候选表仍能勾选和下载。

### 2026-11-04 候选表「已选中」按勾筛 + 表名「选款完成 / 有新图」（17:34 上线；`feature-plans/pod-listing-autopilot`）
- 起因：用户要勾上马上在「已选中」和店铺画册里看到（之前要等 5 分钟犹豫期过了程序写「已选中」）；点了「选款完成」表名却不带它（还在出图、或点过之后又进了新图时规则不写）。
- 做了什么：实测 v1 / v3 筛选都不支持条件组，改成每张候选表加一列藏着的公式列「算已选」（已选中，或待选且勾了店铺），「已选中」筛它、「N店已选」筛它 + 这家店勾着，v3 写筛选；犹豫期里「待选」照旧也在（用户选）。表名点过就带「选款完成」，点过之后有待选是「有新图」（用户选）。视图版本 9。
- 验证：S37 临时画册 / 临时列实测；SQLite 全量 687（1 个看板用例写死了日期，底稿就挂）、Postgres 相关 106、13 项变异全抓到、SkillScan 等 322。
- 部署要点：16:45 原图案行那一路先上线、也用了版本 8，以线上为底三方合并（我这边改 9）；假飞书里的公式计算不能用 `eval`（SkillScan 拦）。105 张候选表 19:15 升完，0 错误。
- 待办：看真实飞书里勾上马上出现；`.pod-*` 别的副本上线前合并这次改动。

### 2026-11-04 候选表「待选」第一张放原图案（16:45 上线；`feature-plans/pod-listing-autopilot`）
- 起因：用户要在「待选」里把候选图和原图案放一起比，第一张就是原图、标明是原图。用户选：放提取后的平面图案（没提取过用上传原图），只放「待选」。
- 做了什么：每张候选表按钮行下面加一行原图案行「【原图】S01 名字」（类型「原图」，记在 `candidate_actions` kind = original，不是按钮），「待选」筛选改成「选款结果是待选，或类型是原图」，排序 30 排第一张；`table.original_row` 缺省开。字段版本 5、视图版本 8。
- 验证：SQLite 全量 681（看板 1 个用例底稿就挂）、Postgres 相关 91、16 项变异全抓到、SkillScan 与底稿一致；上线后只读回读 6 张表第一张都是原图。
- 部署要点：16:42 那轮同步撞 `pod_blanket` 连接满没跑完，17:06 起的自动同步约 1 小时做完（四张候选表模板、90 张表补选项改筛选、105 张表建原图案行，0 错误）；之后 viewfix 以它为底合并、视图版本改 9。
- 待办：手测见 feature progress「待手测」第一条。

### 2026-11-04 上架主图固定为无人沙发图（改在 mooya，deer-flow 不改逻辑；`feature-plans/pod-temu-listing`）
- 起因：用户要套图第一张（上架主图）一定是 05 沙发搭毯（无人沙发），不再和 04 模特盖腿读书随机。
- 做了什么：mooya `delivery_blanket_order.py` 前排对内改成 05 固定在前，只管之后新建的包（用户选定）。deer-flow 上架图位照 mooya 交付清单 `scene_files` 的顺序，`slot_problems` 只看前两张是不是这一对，所以只改了 `temu_assets.py` 文档串和 pod-temu-listing README，`test_temu.py` 补一条 05 在前也放行、`main_kind` 记「沙发搭毯」。
- 验证：`test_temu.py` 34 项过。mooya 11-04 16:32 已上 5175（排空时 `scenes.max_in_flight` 临时 0，已改回 6，备份 `/work/backups/podflow.yaml.bak-20261104-sofa-main`）；之前已拉回的清单与已上架的款不变。

### 2026-11-05 每日仪表盘口径与布局 + 上传人姓名（02:52 上线；`feature-plans/pod-daily-dashboard`）
- 起因：用户说上传人只看到编号；选中要用打勾的数量；裂变出图和套图生成、自动化上架和精作上架要分开；最前面要四家店的选中量（数字 + 图）。用户定：开 `contact:user.base:readonly` 并支持手填；整体选中按款。
- 做了什么：选中改读 `store_listings`（过了 5 分钟犹豫期的勾，整体按款、店铺按款 × 店），删掉 reviews 那套和「勾店铺」；16 列改名、本周 / 累计拆精作两列；组件最前面各店选中 + 三段说明（四家店 37 个）；已建的周表格列原地升级、旧版仪表盘重建；`uploaders` 权限名改对、`table.uploader_names` 手填优先。
- 关键文件：pod-blanket `dashboard.py`、`uploaders.py`、`tests/conftest.py`、`tests/test_dashboard.py`、`tests/test_uploader_folders.py`、文档与人设。
- 验证：SQLite 全量 712、Postgres 相关 69；22 项变异全抓到；上线后 11-04 四家店选中 19 / 121 / 102 / 119、合计 360 款，与 `store_listings` 一致；刘鸿宇、王小雪姓名已显示。
- 部署要点：02:22 另一会话先上线，三方合并 3 个文档 0 冲突；`dashboard migrate` 一次升完 W45 列与三天仪表盘。经验：只开 `contact:contact.base:readonly` 时通讯录回 200 但没有姓名。
- 待办：用户看新布局；人删知识库「POD 每日仪表盘」。

### 2026-11-04 POD 每日仪表盘挪进每周选款表那天的文件夹（21:23 上线；`feature-plans/pod-daily-dashboard`）
- 起因：用户要「把每日仪表盘放到每天的那个文件夹下面」，定放每周选款表那天的文件夹（和候选表、「选中的款」在一起）。
- 做了什么：图表只读同一本里的表，每本周表格根目录「仪表盘数据」文件夹各建「看板数据」「看板构成」；一天写进它那一周和趋势窗口盖到它的后几周，新一周第一次建表回填前 13 天（行号按本记在新表 `dashboard_records`）；仪表盘建在那天的周表格、`blocks/:id/move` 挪进那天的文件夹；`migrate` 把 11-03 / 11-04 从单独那本搬进 W45，删了那本里的仪表盘和模板表格自带的空「Dashboard」。
- 关键文件：pod-blanket `dashboard.py`、`db.py`、`books.py`、`cli.py`、`tests/conftest.py`、`tests/test_dashboard.py`。
- 验证：SQLite 全量 691、Postgres 相关 66；22 项变异全抓到；上线后 get-data 读回与业务库一致，`doctor` 通过。
- 部署要点：飞书没公开删知识库节点的接口（回 131005），单独那本「POD 每日仪表盘」已空、要人删，删完跑一次 `dashboard migrate` 清提醒；21:32 起另一会话直接改线上，补拷只拷自己的 3 个文件。
- 待办：人删单独那本；明早看「11-05 仪表盘」建进「11-05 周四」；下周一看 W46 回填。

### 2026-11-04 POD 每日仪表盘改成统计图（18:02 上线；`feature-plans/pod-daily-dashboard`）
- 起因：用户要仪表盘「通过各种统计图和图示」表示，不要数据表。只读核实飞书 Base v3 能用接口建仪表盘和图表组件（需 `base:dashboard:*`，用户当天开了）。用户定单独一本、旧表删掉。
- 做了什么：知识库「POD 每日仪表盘」：「看板数据」（一天 × 整体 / 店铺 / 上传人一行）+「看板构成」（饼图用），每天一个「MM-DD 仪表盘」22 个组件（指标卡、各店 / 各上传人柱状图、构成饼图、上架流水线、近 14 天趋势），位置写死 12 列栅格、筛选写死那一天（`ExactDate`）；`dashboard migrate` 把 11-03 / 11-04 迁过来、删 4 张旧表。
- 关键文件：pod-blanket `dashboard.py`（重写表与写入）、`books.py`（删看板表那套）、`cli.py`、`digest.py`、`doctor.py`、`tests/conftest.py`（假飞书仪表盘接口照官方规则校验）。
- 验证：18 项变异全抓到；与 original / viewfix 两次三方合并 0 冲突后 SQLite 全量 689、Postgres 相关 100；上线后 get-data 读回指标卡 / 柱状图 / 趋势 / 饼图与业务库一致。
- 部署要点：飞书存文字组件会去掉换行、栅格 h 一格约 104 像素（线上试建发现，已改）；11-03 建到第 18 个组件时飞书回 code 1，`rebuild` 接着建完。
- 待办：用户在飞书里看效果；明早看「11-05 仪表盘」自动建出。

### 2026-11-03 POD 每日看板（20:14 上线；`feature-plans/pod-daily-dashboard`）
- 起因：用户要每天一个仪表盘归纳上款 / 上架：整体、按店铺、按处理人员。用户定放飞书多维表格、人员按上传人。
- 做了什么：周表格每天文件夹一张「11-03 看板」：整体 / 每家店 / 每个上传人一行，24 个指标（当天发生的按事件时间：上传、新方向及分类、出图、选中 / 没选、勾店铺、套图、上架、精作款、本周 / 累计；快照：出图中、待出图、待选、套图在出 / 等人工、排队待上架、妙手中、要人看），视图 全部 / 整体 / 按店铺 / 按上传人。巡检每 30 分钟刷新、过零点定稿。另加上传人补登记（`seed uploaders backfill` / `seed uploader`，只给看板，不挪表）。
- 关键文件：pod-blanket 新 `dashboard.py`；`books.py`（看板模板、`ensure_dashboard`）、`uploaders.py`、`cli.py`、`digest.py`（状态总结「今日看板」链接）、`doctor.py`；只加表 `dashboard_days` / `dashboard_rows`。
- 验证：新测试 10 个，16 / 18 项变异抓到（2 项是多余保护）；与 19:40 store-boards 三方合并 0 冲突后 SQLite 全量 677、Postgres 相关 74；线上建表后只读回读 8 行逐格一致。
- 部署要点：`dashboard.enabled: true`；老任务回填用户定先不做（dry-run 对上 68 / 69）。上线时 16 个并发拆解占满 `pod_blanket` 的 30 个连接，备份改用 `PG_USER=llmproxy`。
- 待办：明早看 11-03 定稿、11-04 建表；要补老任务上传人时跑 `seed uploaders backfill`。

### 2026-11-03 候选表每家店一个画册「N店已选」+ 按店二次筛选（19:40 上线；`feature-plans/pod-listing-autopilot`）
- 起因：用户要以店为单位看每家店选了哪些款，图尽量挨在一起，并能在里面去掉已选的款。
- 做了什么：候选表视图版本 7，「待选」后面每家店一个画册（只放勾了这家店的已选中原图，卡片只有素材名和这家店的勾；主键去不掉，卡片大小 / 封面效果在模板里点）。取消店铺勾改成当场生效：网关 `_ticked_records` 勾上和取消都转发，`apply_ticks` 先跑 `_unticks`；还没建箱的去店（`queued` 已交 mooya 的先在 mooya 取消，原来漏了），已建箱的勾写回 + 备注；一家店都不剩的款 `review.withdraw` 改成没选中（用户选），停没出完的套图、候选表写没选中，「选中的款」下次同步删行。
- 验证：S37 表上实测勾选框筛选（value `"true"`）与卡片字段；新 `test_store_boards.py` 11 个，15 项变异全抓到；SQLite 全量 667、Postgres 相关 103、网关 / SkillScan / 人设 395。
- 部署要点：副本 `.pod-store-boards-wip`，线上与底稿 0 差异直接拷（备份见 `.pod-temu-NOTE.md`）；第一次 `table sync` 先升 4 张模板，再给 70 张候选表补画册（约 35 分钟）。网关那处 19:03 已热重载。
- 待办：取消勾的事件 `after_value` 实际是什么值（网关现在都放）；被撤回的款暂无恢复命令；`.pod-dashboard-wip` 上线前要合并这次改动。

### 2026-11-03 飞书一次发多张图不再丢图（19:30 上线，待真人验证）
- 起因：用户问电脑版飞书一次发很多张图 agent 能不能收全。查日志发现 11-02 有一次发了约 21 张、只登记了 10 张（S52–S61），12 张报 234003。原因在上游：同一人连发的单图消息按第一条起 0.75 秒的固定窗口合并（每批约 3 张、各跑一轮），整批又都用第一条消息的编号下载。
- 做了什么：用户选「合并成一次」和「拆解并发先不加上限」。新 `backend/app/channels/fork/inbound_batch.py`（`FeishuInboundBatchMixin`，混在 `ForkFeishuChannel` 最前面）：每张图记下自己的消息编号，停顿 ≤ 2 秒续批，最长 15 秒、最多 30 张；下载用各自的编号，失败的写「第 k 张图片没收到…请重发」。人设 SOUL「收到图片」改成逐张登记、只回一次。
- 验证：`TestFeishuInboundBatch` 8 条，6 处变异都抓到；容器里 fork / 飞书相关 246 条、渠道回归 466 条通过，ruff 干净。
- 部署要点：在 `/tmp/ff-wip` 副本里改完后一次拷入，只触发一次热重载（11:30 UTC，飞书 16 秒后重连）。SOUL 源文件里另有一行没上线的「每日看板」，所以没有整份重装，只把这两处同样改进已安装的副本。
- 待办：电脑版一次发 5–6 张图做真人验证；第一次一次发 20 张以上时看拆解日志里有没有 `too many connections`；以后给上游提 PR 修下载编号。

### 2026-11-03 候选表表名写出图进度 + 按上传人分文件夹（18:35 上线；`feature-plans/pod-weekly-books`）
- 做了什么（用户定）：表名前缀改成【未出完】/【未出完·已选N张】/【已出完】/【已出完·已选N张】/【已出完·选款完成】（取代【已选N款】【选款完成】【有新图】）；周表格每天文件夹下按上传人（飞书姓名）再分一层文件夹放候选表，只管上线后登记的任务。
- 关键文件：pod-blanket 新 `uploaders.py`，`books.py`（`move_home` / `_place_people`）、`candidates.py`（`mark_for`）、`stages/seed.py`、`cli.py`、`doctor.py`；只加表 `seed_uploaders` / `uploaders`；`SOUL.md` 已重装。
- 验证：SQLite 全量 656、Postgres 相关 93，13 项变异全抓到；上线后 `table sync` 改名 68 张、0 错误，回读飞书一致；线上实测新成员上传路径能认出 open_id。
- 部署要点：拷 18 个文件（线上与底稿 0 差异），备份 `pod-blanket-skill-20261103-183443.tgz` / `pod_blanket_20261103_183448.dump`。**飞书应用还要开 `contact:contact.base:readonly`**，开之前新表先放当天文件夹，开了 `table sync --retry` 自动挪。
- 经验：上传人不能从 DeerFlow 主库查（沙箱子进程剔掉 `DATABASE_URL`），改读 `channels/store.json` 的会话 → open_id；`cp` 在宿主机是 `cp -i`，非交互覆盖要 `command cp -f`。

### 2026-11-03 飞书默认人设改为 pod-blanket（17:19 热重载生效）
- 起因：新成员 `131***@qq.com` 当天 14:57 绑定，16:43 在单聊连发 3 张圣诞参考图。单聊没切过人设，图都进了通用助手（豆包），每张都被 `ask_clarification` 追问「想做什么」。扔图直接裂变只写在 pod-blanket 的 SOUL 里。
- 做了什么：用户选「飞书默认人设改成 pod-blanket」。`deploy/fork/config.yaml` 加 `channels.feishu.session.assistant_id: pod-blanket`（上游渠道级会话配置，不改代码）；`test_fork_personas.py` 加用例守住它。3 张图用 podctl 补登记为 S62 / S63 / S64 并后台拆解（会自动策划、出图）。
- 验证：容器里 2 条用例通过，两种变异（`lead_agent` / 写错的人设名）都变红，ruff 干净；用新配置模拟路由，没钉人设的线程得到 `agent_name=pod-blanket`，`/agent default` 的线程仍是通用助手。
- 部署要点：`config.yaml` 不在 reload 监听范围，靠保存测试 `.py` 触发热重载（09:19 UTC 两次，飞书 09:19:45 重连），没有 `docker restart`；出图 worker 和套图进程的父进程是 PID 1，热重载不会动到它们。真人验证要等新成员 `/new` 之后再发图。
- 经验：`/agent default` 会清掉 store 人设，之后 `/new` 又回到渠道默认（pod-blanket）。

### 2026-11-03 待选不设上限，昨晚裂变接着出
- 做了什么：`batch.review_backlog_limit: false`（备份 `podflow.yaml.bak-20261103-backlog`）。`stages/job.review_backlog_limit`：`false` 不挡出图，`0` 仍是全部停。出图、巡检、恢复、告警、选款卡片都走它。
- 验证：`test_unlimited_backlog_keeps_generating` 与原「0 全部停」用例通过。线上 tick 拉起工位 BG10255，12 条工位在 T01（含昨晚 B085–B087）；S48–S53 重拆已过接入，在图案提取。
- 部署要点：下一条 podctl 生效，不用重启。待审列表仍最多 2000 条。

### 2026-11-02 换 3店 / 4店上架样板（`feature-plans/pod-listing-autopilot`）
- 做了什么：mooya `ai_temu_deerflow` 的 s3 / s4 样板换成 `3499857214` / `3496590444`（旧 3476402596 / 3476332173）。本机 `podflow.yaml` 同步了样板号。克隆在 mooya，已建箱的款不改。
- 验证：mooya 先 dry-run 再写库；两家样板探测无问题，四家「样板可用」。不用重启 gateway。

### 2026-11-02 SQLite 回滚文件提前删（`feature-plans/deerflow-postgres`）
- 做了什么：用户以为 SQLite 早下线了，核查是运行上早已全用 Postgres（pod_blanket 10-13、deerflow 10-29），只剩回滚文件。用户定提前删（`/work` 满了）。切换后一条 run 都没有，先做飞书真人验证：09:18 旧线程 `f3b752e1`（10-11 建）上的 run 成功、`/pod` 正常、网关日志无错。
- 删了：`data/deerflow.db*`、`backups/sqlite-to-pg-*` 两份快照、`backups/migrate-default-20261009-183312/`、pod-blanket `podflow.db*` 与 `.bak-20261013*`（约 610MB，`/work` 933M → 1.6G）。
- 保险：先拍 `deerflow_20261102_091948.dump`（29 张表），正式快照 gzip 到根盘 `/root/deerflow-sqlite-archive/`（sha256 核对一致，11-12 后删）；删前扫宿主机和容器确认没有进程打开。
- 部署要点：从此不能再回滚到 SQLite（`deploy/fork/config.yaml` 注释、DEPLOYMENT.md 三处已改），恢复只靠 Postgres 备份；定时备份 cron 仍没加（等磁盘清理）。

### 2026-11-02 1店 / 2店进 POD 全自动上架（00:41 上线；`feature-plans/pod-listing-autopilot`）
- 做了什么：用户要候选表也能勾 1店 / 2店、其余状态列跟着同步。自动化款货号用 FLRP / JUHP（mooya 按租户续号，沿用 FLR / JUH 会从 0001 起号撞上人工精作款），mooya `ai_temu_deerflow` 只加 s1 / s2 两行（`rules=pod10`、`ui=0`、自动发布）；上架后进「已上架的款」，精作款照旧按客户端分。配置顺序 s1 → s4，四家都全自动。
- 关键文件：`books.py`（周表格「候选表模板」店铺列少了也补）、`listed_table.py`（`local_columns`、`status` 按「客户端/店铺」）、`crafted.py`（`_store_views` 不删本机店视图）、`mooya_listing.py`（doctor 比对店名）、新 `test_four_stores.py`；人设 SOUL 已重装。
- 验证：SQLite 全量 646、Postgres 相关 107，5 项变异全抓到；四家样板 SKU / 申报价 / 类目逐项一致，2店 SKU 预览图不碰第 3 张尺码图；`doctor`「店铺配置两边一致」；第一次 `table sync` 35 张候选表补列并按 1 → 4 重摆、两张「候选表模板」补列。
- 部署要点：mooya 先配店、这边再改配置；改前紧挨着查过 s1 / s2 没有任何记录；备份 `pod-blanket-skill-20261102-003950.tgz`、`pod_blanket_20261102_003950.dump`、`podflow.yaml.bak-20261102-stores12`。
- 经验：同一家店跨租户配两行时前缀必须不同（mooya 按租户续号与查重，这里 `listed_rows` 以货号为主键）。

### 2026-10-31 精作款周表格（12:29 上线；`feature-plans/pod-weekly-books` 精作款一节）
- 做了什么：用户要 mooya 上做的款（1店 / 2店）单独按周登记：知识库「精作款」节点下锁住的「精作款模板（勿改）」+ 每周一本「精作款 W44（10.26–11.01）」，每天一张表「10-26 周一」，按上架日期；「已上架的款」只放 3店 / 4店。历史全部按周迁（W30–W44 共 15 本、60 天）。
- 关键文件：新 `crafted.py`；`listed_table.py`（`place` 给 `crafted:<day>`、店铺列分两套、模板锁上前不写、`sync --batch`）；`books.lock_tables`；`db.py`（`crafted_books` / `crafted_days` / `crafted_places`）；`cli.py`（`temu listed crafted template|lock|status|migrate`）；`test_crafted.py`。
- 验证：SQLite 全量 641、Postgres 相关 100，11 项变异全抓到；线上迁移 0 失败（删 1561 行、旧表格那张整张删、W44 删 1店 / 2店视图、建 60 天），12:39–14:15 重写完 1561 行，60 张天表逐张和业务库一致，`temu listed check` 通过。
- 部署要点：模板「看图」的封面效果只能人在飞书里设，要在复制周表格之前设好再锁；迁移前先回读一遍（人刚填的值不丢）；备份 `pod-blanket-skill-20261031-122903.tgz`、`pod_blanket_20261031_122903.dump`。
- 经验：假飞书整本复制会换视图 id（线上不换），`_ensure_views` 改成以表里现在有的视图为准，两边都对。

### 2026-10-31 套图并发 2 → 6、前端默认停、新成员脚本开通（02:12–02:46）
- 做了什么：约 200 款排队、每小时只出 9 套，用户不扩服务器、要直接到 6。停 deer-flow 前端（Next.js 开发服务器 4.7G + 2.2G swap）腾内存；`podflow.yaml` 新加 `scenes: {max_in_flight: 6, poll_seconds: 60}`；mooya 5175 配套（8G、生图名额前 8 个让给 5173、本地中断不砍配额、僵尸判定 8 分钟，`c9fc487`）。前端归 `web` profile、nginx 只依赖 gateway、gateway 6G；`rebuild-dev.sh` 加 `DEER_FLOW_FRONTEND=1`。新增 `scripts/fork/onboard_member.py`（add / code / list），自助注册关掉。
- 关键文件：`docker/docker-compose.cursor-agent.yaml`、`scripts/fork/{rebuild-dev.sh,onboard_member.py}`、`backend/tests/test_fork_onboard_member.py`、`deploy/fork/config.yaml`、`backend/.deer-flow/pod-blanket/podflow.yaml`（备份 `.bak-20261031-scenes6`）。
- 验证：网关容器里 7 条测试过（3 处变异都红），ruff 干净；`list` 连线上主库列出 3 个账号；`/register` 回 403；`/health` 200、网页 502；02:45 下一个套图进程交满 6 套（5175 RUNNING 6）。
- 经验：`scenes sync` 进程启动时就读好了配置，改并发要等下一个进程或发 SIGINT（容器里没有 `kill`，用 python `os.kill`）；宿主机 `backend/.venv` 已落后于代码（缺 `deerflow_extension_api`、langgraph 无 `DeltaChannel`），单测在网关容器里跑。

### 2026-10-31 Temu 上架统一到 mooya（00:26 / 00:30 上线，01:22 补丁；mooya `feature-plans/temu-listing-unify`）
- 做了什么：上架引擎只留 mooya 一份。`temu.listed.source: mooya`：「已上架的款」按客户端增量拉 mooya 四家店底账进 `listed_rows`（1店 / 2店回填 1467 + 交付工作台 94 款，本机 98 款推过去），人填列 / 改标题写回 mooya；`temu.engine: mooya`：确认上架的交单给 mooya，状态拉回 `store_listings`、轨迹进 `trace_events`（stage `mooya`），本机不再碰妙手。
- 关键文件：新 `mooya_listing.py`；`listed_table.py`、`temu.py`、`db.py`（只加表 `listed_rows` / `mooya_listings`）、`mooya.py`、`title_sync.py`、`trace.py`、`doctor.py`、`cli.py`；`test_mooya_listing.py`。
- 验证：SQLite 全量 634、Postgres 相关 94，9 项变异全抓到；切换前对拍 3店 / 4店 43 款（图序、图位、载荷、站点、价格）43/43 一致；第一批 FLow0063 / Deer0048 两分钟内已上架。
- 部署要点：线上与底稿 0 差异直接拷；备份 `pod-blanket-skill-20261031-002556.tgz`、`pod_blanket_20261031_002556.dump`、`podflow.yaml.bak-20261031-ledger`；`secrets.env` 加 `MOOYA_TOKEN_AI_TEMU`。回退：mooya s3 / s4 `enabled=0` + `temu.engine: local`。细节见 `.pod-temu-NOTE.md` 10-31 一节。
- 经验：人工款的妙手图链接大多已失效，取不到主图要能不带主图建行；`cp` 在这台机器上是 `cp -i`，拷线上一律 `command cp -f`。

### 2026-10-30 pod-blanket「上架状态」进妙手才算上架中 + 放行 6 套白底图等人工（20:41 上线）
- 做了什么：用户定等套图、出套图都算待上架，进了妙手（建箱起）才是上架中。之前全自动一确认就是 queued，被算成上架中（10-29 那张 164 款，多数在等套图）。另查「套图等人工」：mooya 白底图兜底只对 13:20 后建的任务生效，之前建的 6 个停在门控（含 4店 Deer0017），在 mooya 生产库按兜底口径放行。
- 关键文件：`temu.py`（`MIAOSHOU_STATES`、`aggregate`）、`feishu_table.py`（`LISTING_HELP_TEMU`、`ensure_options` 记号带说明、`add_options(rewrite_help=)`）、`test_temu.py`。
- 验证：SQLite 全量 627、Postgres 相关 105，5 项变异全抓到；`table sync` 5 张表说明换新、10-29 重写 157 行，读回 待上架 157 / 上架中 1 / 已上架 65，与业务库一致；6 套 20:37 前全部出完，Deer0017 20:38 已上架，「POD 待办」不再有套图等人工。
- 部署要点：备份 `pod-blanket-skill-20261030-204139.tgz`、`pod_blanket_20261030_204140.dump`；mooya 放行备份 `/work/backups/mooya-baseline-gate-release-20261030-202450.json`。用户决定不另加保险。

### 2026-10-30 pod-blanket「选中的款」按上架状态分视图（19:41 上线，视图版本 2）
- 做了什么：用户要每天的「选中的款」按上架情况分视图：从左到右 表格「全部」/ 画册「看图」（保留）/ 表格「待上架」（待上架、上架失败、空，用户定失败归待上架）/「上架中」/「已上架」，「不上了」只在「全部」，链接仍打开「待上架」。之前「待上架」视图连上架中、上架失败一起看（10-29 那张 165 款上架中都在里面）。
- 关键文件：`views.py`（`ensure_selected_views` 五视图 + 就地升级、删 `filter_to_list`）、`feishu_table.py`（`SELECTED_VIEWS_VERSION = 2`、`add_options` / `build_selected_views`、`_views_work` 看 `views_version`）、`books.py`（`upgrade_selected_templates`、`ensure_day` 带版本）、`temu.py`。
- 验证：在 `.pod-selected-views-wip` 做，和 19:04 的「全部画册」三方合并（3 处文档冲突）；SQLite 全量 625、Postgres 相关 125，13 项变异全抓到；`table sync` 旧表格 + 4 张天表 + 2 张模板 0 错误；读回 10-29：待上架 0 / 上架中 164 / 已上架 59。
- 部署要点：备份 `pod-blanket-skill-20261030-194141.tgz`、`pod_blanket_20261030_194141.dump`；`.pod-temu-NOTE.md` 记了 `.pod-temu-wip` 下次上线要合并。经验：这个 shell 的 `cp` 带 `-i`，脚本里用 `command cp -f`；飞书列视图接口不返回筛选，核对要逐个读视图详情。

### 2026-10-30 pod-blanket 候选表「全部画册」（19:04 上线，视图版本 6）
- 做了什么：用户要在表格「全部」后面加一个全部的画册、不放套图：从左到右 全部 / 全部画册（待选、已选中、没选中、已修改、已清出）/ 已选中 / 待选。飞书接口不能调视图先后，已有画册按先后依次改名改筛选、缺的最后补建（人拖乱了先改临时名字），封面效果跟着视图走。
- 关键文件：`views.py`（`CANDIDATE_BOARDS`、`_candidate_boards`、`_rename_boards`、`Layout.whole` / `boards()`）、`candidates.py`（`VIEWS_VERSION = 6`、`ALL_GALLERY_OPTIONS`、`WHOLE_FIELDS`）、`candidate_stores.py`、`books.py`、`table_template.py`，测试三个文件（新增 v5 挪名字、拖乱顺序、v4 一步到 v6、「全部画册」不含套图）。
- 验证：SQLite 全量 622、Postgres 相关 89；先在旧表格模板上实测；`table sync` 35 张 + 2 张周表格模板 0 错误；S36「全部画册」102 张（已选中 68 + 待选 34，没有套图行）。
- 部署要点：线上从 18:32 没变，直接拷 13 个文件；备份 `pod-blanket-skill-20261030-190345.tgz`、`pod_blanket_20261030_190346.dump`；SOUL 重装。最后新建的「待选」封面效果是默认「填充」，要用户在三张模板里设「适应」。

### 2026-10-30 pod-blanket 候选表三个视图（18:07 上线）
- 起因：用户两次说原图行的店铺勾「不见了」（S33、S36）；接口逐行核对 35 张表，勾都在，是选中后离开了默认的「待选」表格视图。用户定：表格「全部」、画册「已选中」、画册「待选」。
- 做了什么：视图版本 5，旧表就地改（删最后的「全部」、第一个表格改名去筛选、「看图」改名「已选中」保留封面效果、建「待选」画册）；去掉「看图跟着选款进度」；三张候选表模板（旧表格、模板表格、W44）一起升级；`table galleries` 列两个画册。
- 关键文件：`views.py`、`candidates.py`、`candidate_stores.py`、`books.py`、`table_template.py`、`doctor.py`、`cli.py`，测试 `conftest.py`（删视图、清筛选）/ `test_candidate_views.py` / `test_table_template.py` / `test_weekly_books.py`。
- 验证：SQLite 全量 619、Postgres 相关 86；先在旧表格模板上实测；`table sync` 35 张 + 2 张周表格模板 0 错误；S36「已选中」68 张都勾着店铺、「待选」34 张。
- 部署要点：线上从 17:30 没变，直接拷 14 个文件；备份 `pod-blanket-skill-20261030-180541.tgz`、`pod_blanket_20261030_180541.dump`；SOUL 重装。新「待选」画册封面效果默认「填充」，要用户在三张模板里设「适应」。
- 经验：飞书 PATCH 视图时 `filter_info: null` 被忽略，要给空条件才能去掉筛选。

### 2026-10-30 pod-blanket 候选表流程改造 + 策划连接修复（15:45 上线）
- 起因：S34 候选只有 10 张、S32 / S35 / S37 少一大半——10-29 17:46–17:51 Postgres 单测与线上共用 `pod_blanket` 角色 30 个连接，并行策划报「too many connections for role」；S33 选款后店铺勾「不见了」是选中的行离开了「待选」视图（数据没丢）。
- 做了什么：测试库改归独立角色 `pod_blanket_test`；`db.py` 连接重试、`plan.py` 失败组串行重试；犹豫期 5 分钟；删「▶ 选中的先出套图」行与任务列表按钮；「选款完成」随时能点（标记，清掉犹豫期记录再领号）；表名【已选N款】/【选款完成】/【有新图】；列说明跟上；选中的款都定了店铺时看上架归档；套图进程每一轮写表、拉起上架。
- 关键文件：`candidates.py` / `candidate_stores.py` / `shelf.py` / `temu.py` / `scenes.py` / `db.py` / `stages/plan.py` / `ui.py` / `cli.py` / `doctor.py` / `views.py`，测试 6 个（新 `test_db_retry.py`）。
- 验证：SQLite 全量 617、Postgres 相关 135；线上表格同步删 34 行、改名 27 张、0 错误；`doctor`「勾店铺后等 5 分钟」。
- 部署要点：线上从 14:50 没变，直接拷 22 个文件；备份 `pod-blanket-skill-20261030-154456.tgz`、`pod_blanket_20261030_154456.dump`、`podflow.yaml.bak-20261030-grace5`；SOUL 重装；16:31 S32 / S34 / S35 / S37 依次补完策划（B057 / B058 / B059 / B061，各 52–54 个方向，没有失败的组）。
- 经验：测试和线上不要共用一个数据库角色（连接上限按角色算）；改行为的开关前先普查会被影响的任务（这次没有任务会被新归档规则当场收起）。

### 2026-10-30 pod-blanket 全自动上架 + 全链路留痕 + 飞书改值同步（06:32 上线，`temu.auto` 关着）
- 做了什么：全自动的店勾店铺 = 选中 + 上架（2 分钟撤销窗口），程序确认、建箱、写品牌、发布；取消「确认上架」= 暂停（进了采集箱的也不发布）；货号只对 4xx 计次、没号不交 mooya；套图自愈；`publish_unknown` 防重发；品牌慢速复查、在箱 20 天重签链接；人改格子全落库、程序写的上架列改回；标题两张表随时改、按环节同步；「当前环节」等四列、`asset --timeline`；「上架要你看」与红卡；Temu Partner 接口客户端（关着）。
- 关键文件：新 `trace.py` / `cells.py` / `title_sync.py` / `temu_open.py`，改 `temu.py` / `candidate_stores.py` / `stores.py` / `scenes.py` / `listed_table.py` 等 34 个；13 张新表。mooya：`service_showcase.py`（`baseline_fallback` / `baseline_info`）、管线白底图兜底、`service_api.py` `/actions`。
- 验证：SQLite / Postgres 全量各 608（新 34 条），之后的改动相关 88；mooya 断言 215 / 246 / 226 / 68，dev `/actions` 路由在。
- 部署要点：线上自 10-29 21:13 没人改过，直接拷；备份 skill tgz、`pod_blanket_20261030_063155.dump`、`podflow.yaml.bak-20261030-autopilot`；`table sync` 补了 5 张「选中的款」四列；SOUL 重装。13:2x 开 3店全自动（13:09 第一次开时存量数错、超范围发布 13 款，见 feature 事故记录）、13:43 开 4店（99 款一起走：发布 11、排队 88），mooya 配套 13:20 上 5175（`0ce7c38`）；Temu 授权等用户。
- 经验：等货号的套图会让 `scenes sync` 空转到 40 分钟（只剩等货号就退出）；暂停要连自动发布一起停，否则进了采集箱的照样发出去。

### 2026-10-29 pod-blanket 历史款勾店铺即上架 + 68 套旧任务挪 mooya 租户（21:13 上线）
- 做了什么：已选中的款（含当时没分店的历史款）在候选表原图行或「套图」行勾店铺，事件到了就记店铺、领号、准备上架，两行和「选中的款」同步，巡检每 30 分钟兜底；最近一套出完、图位校验不过的（老格式 / 旧包没有前排钉序）取消勾写原因。旧租户能上的 68 套在 mooya 挪到 ai_temu_deerflow（新脚本，含尺码图单例、父目录、服务客户端），业务库 `scenes set-client` 记成 `deerflow`，上架就绪 6 → 74 款。
- 关键文件：`candidate_stores.py`（`tick_targets` / `apply_ticks` / `poll`、套图行镜像 `candidate_scene_codes`）、`candidates.control_event`、`scenes.set_clients`、`temu_assets.slot_check`；mooya `scripts/move_service_jobs_tenant.py` + 断言。
- 验证：6 条新用例、3 处变异变红，SQLite 574、Postgres 相关 148；mooya dev 断言 29 项、2 处变异变红；实测 IMG03738 勾 3店 → FLow0008、26 秒备好带字标的图，IMG02158 被拒。
- 部署要点：mooya 先 dry-run 给用户看、pg_dump 后执行，报告带回滚；第一次没改服务客户端（服务接口按 `serviceRequest.client` 认 job），`--retag` 补改。
- 经验：mooya 服务接口认 job 要租户和客户端都对上；共享单例（尺码图）不能跟着挪，要换成目标租户的。

### 2026-10-29 DeerFlow 主库 SQLite → Postgres（18:57 切换，含旧对话上下文）
- 做了什么：用户问 SQLite 还要不要，选「迁到 Postgres 并把旧对话上下文一起搬」。mooya Postgres 新建库 `deerflow`（角色 `deerflow`，连接上限 30）与测试库 `deerflow_test`（单独角色，连不上正式库），`.env` 加 `DATABASE_URL`，`database.backend: postgres`。DeerMem 检索索引仍是 SQLite（上游写死）。
- 关键文件：新脚本 `scripts/fork/migrate_sqlite_to_postgres.py`（上游 bootstrap 建到 head、ORM 表按外键顺序复制、检查点经 `AsyncPostgresSaver.aput`、writes 原样、逐行逐检查点核对）、`backend/tests/test_fork_migrate_sqlite_to_postgres.py`（15 个，6 处变异变红）；`backup_pod_blanket.sh` 加 `PG_USER`；`deploy/fork/config.yaml` 的 `database`。
- 验证：演练与正式各迁 493 行 + 3137 个检查点 + 3917 条 writes，0 差异，约 34 秒；以两个所有者身份走 HTTP 接口，10 个会话的消息数与快照一致；3 条飞书绑定经仓库层解析正确。
- 部署要点：`podctl pause` 等 worker 退出 → 停网关 → 一次性容器（`compose run --rm --no-deps`）迁移 → 网关停着时改 config → `--force-recreate`；飞书离线约 1.5 分钟；回滚只把 `backend` 改回 `sqlite`。首份备份 `deerflow_20261029_190224.dump`。
- 经验：config 会热加载，引用新环境变量要在旧容器停掉后再改；Postgres saver 不存 metadata 的 `writes`（57 个检查点）；宿主机 `cp` 是 `cp -i`，变异测试还原要用 `command cp`。详见 `feature-plans/deerflow-postgres/`。

### 2026-10-29 pod-blanket Temu 采集箱商品补写品牌 MIANDUDU（17:52 上线）
- 做了什么：第一款 FLow0006 进箱后用户发现「品牌名」是空的——样板里本来就没有品牌，品牌只在妙手店铺模式详情的 `brandId` 里，站点模式建箱接口没有这个字段。用户在妙手里选好后读回定了写法和编号（1000000793013；前端下拉栏旁的 98575110 不是它）。进箱后 `_ensure_brand` 读店铺模式详情，只改 brandId 整份存回去再读回核对，人选过的只记一笔；没写上不自动发布、每轮补写、满 6 次停。
- 关键文件：`temu.py`（品牌一节）、`miaoshou.py`（`shop_detail` / `save_shop_detail`）、`stores.py`（`brand` / `brand_id`）、`db.py`（新表 `temu_brands`）、`doctor.py`、`maintenance.py`；测试 5 条。
- 验证：以每周选款表 16:55 的线上为底三方合并 4 个文件（无冲突），SQLite 568、Postgres 相关 115；线上 FLow0006 记成已有品牌（没重写）。
- 部署要点：备份 `pod-blanket-skill-20261029-175231.tgz`、`pod_blanket_20261029_175231.dump`、`podflow.yaml.bak-20261029-brand`。程序第一次真写品牌在 4店 Deer0006，要读回核对。
- 经验：接口文档没写清的字段（品牌存在哪、编号是哪个），让人在界面上操作一次再读回来，比猜省事；测试里不要用秒级时间戳区分「这一轮」。

### 2026-10-29 pod-blanket 选款表链接导向这一周、去掉「场景图」、看图跟着选款进度（16:55 上线）
- 做了什么：对话里人设给的「选款表」改成这一周的周表格（`table status` 的 `url`，旧表格在 `legacy_url`）；「选中的款」不再生成、也不再保留十来张套图缩略图（「场景图」列从 6 张表里删掉），候选表套图行的 1 张缩略图保留；候选表「看图」选完前看待选 / 已选中 / 没选中，【已选】后只看已选中。
- 关键文件：`feishu_table.py`（status、SCENE_FIELDS）、`scenes.py`、`maintenance.drop_scene_images`、`views.any_option`、`candidates._sync_galleries`；SOUL 重装。
- 验证：新用例 + 8 项变异；SQLite / Postgres 各 563；读回 25 张表的「看图」筛选都对。
- 经验：改视图筛选只用 v1 更新视图，封面效果不受影响；破坏性的删列先 dry-run 给用户看。

### 2026-10-29 pod-blanket Temu 上架打开（box 模式，15:36），第一款备好待确认
- 做了什么：订正店铺 ↔ 前缀（3店 CozWeave H = FLow、4店 LoomNest J = Deer），mooya `ai_temu_deerflow` 补 FLow / Deer 0001–0005 预留，下一个 0006；建箱超时对账改按标题 + 店铺 + 时间找候选、读详情核对货号（妙手采集箱列表没有货号）；线上 `podflow.yaml` 打开 `temu`（两家店、样板 3476402596 / 3476332173）。第一款 IMG03683 定 3店、领 FLow0006，10 张图和标题已写进 W44「10-28 选中的款」。
- 关键文件：`temu.py`（`_find_created` / `_miaoshou_time`）、`tests/conftest.py`（假妙手列表 `itemNum: None`）、`test_temu.py` 两条对账用例；文档前缀例子。
- 验证：以线上为底三方合并 10 个文件（无冲突），SQLite 全量 561；`temu probe` 能看到两家店、样板都能用（类目 11901 标题上限 250）；`doctor` 通过；表格同步补列 0 失败；`temu preview` 核对图序、SKU 预览图位 1 / 2 / 2 / 1、价格、货号，10 个 OSS 链接都能取。
- 部署要点：等每周选款表那一路的 `migrate-week` 跑完才拷；备份 `pod-blanket-skill-20261029-153346.tgz`、`pod_blanket_20261029_153349.dump`、`podflow.yaml.bak-20261029-temu`。
- 经验：shell 里 `cp` 是 `cp -i`，无人值守时拷文件用 `command cp`，否则不会覆盖、也不报错；同步前先核对线上在合并之后有没有被别人热修。

### 2026-10-29 pod-blanket 每周选款表 + 锁住的模板（14:10 上线，15:07 W44 迁移完）
- 做了什么：知识库根目录放一本「POD 选款表模板（勿改）」（高级权限开着、编辑者只读，「看图」封面效果在里面设）。每周从它复制一本「POD 选款表 W44（10.26–11.01）」，每天一个文件夹：当天上传的任务的候选表、「10-26 选中的款」、「10-26 已归档」子文件夹；「已上架的款」每本一张。任务按上传日期归到那一天；10-26 起的 S16–S27 搬进 W44，旧表格里它们的 11 张候选表和 76 行「选中的款」删掉。
- 关键文件：新模块 `books.py` / `table_registry.py` / `week_migration.py`；`feishu_table` / `candidates` / `downloads` / `listing` / `temu` / `scenes` / `listed_table` / `table_template` / `doctor` / `cli` 按份分流；新表 `table_books` / `table_days` / `seed_places` / `table_places` / `listed_books`；CLI `table books [--lock]`、`maintenance migrate-week`；开关 `table.weekly`。
- 验证：12 个新用例，12 项变异变红；SQLite / Postgres 各 558；迁移逐格核对通过才删旧表，只读复核新旧行数、选款结果一致。
- 部署要点：用户开了 `wiki:node:create`、`base:app:read / update`、`base:role:read / update`；线上 `table.weekly: true`；备份 tgz、dump 和迁移 JSON 在 `/work/backups`。待事件实测和新一周手测（见 feature progress）。
- 经验：飞书单条写一行 3–4 秒，成批写要用 batch（第一版逐行建，两个多小时，中途改成一批 50 行）；整本复制是异步的（1254036），高级权限也跟着复制；v3 角色接口返回双重 JSON 字符串，改 Editor 要把三条规则带全。迁移要能断点续做，核对不过就不删旧表。

### 2026-10-28 pod-blanket「看图」封面效果默认适应：新候选表从模板表复制（20:13 上线）
- 做了什么：用户要选款表「看图」卡片的封面效果默认是「适应」，但开放接口改不了这一项（卡片接口只认 `cover_field`）。新候选表改为从「模板」文件夹里的「候选表模板（勿删）」复制结构（Base v3 复制数据表，只复制结构），只能在飞书里设的视图设置跟着走；旧的 24 个「看图」由用户照 `table galleries` 的链接手动改。
- 关键文件：新模块 `podflow/table_template.py`（ensure / copy / status / galleries）；`candidates.py` 拆出 `create_fresh` / `prepare_new` / `default_views` / `upgrade_fields` / `add_package_column`；CLI `table galleries`；doctor 一项；开关 `table.template`。
- 验证：先在线上做临时表实测，用户确认复制件的封面效果是适应、我们的视图写入冲不掉它；新增 11 个用例，16 处变异变红；以 temu 那一路的线上为底三方合并（店铺列挪进 `prepare_new`），SQLite / Postgres 各 547。
- 部署要点：模板 `tblNoNiOjOs6w7au` 已建，等用户设适应；模板被删会重建，要再设一次；temu 那一路下次上线要三方合并（`.pod-template-NOTE.md`）。
- 经验：接口改不了的视图设置，就让人在模板里设一次、程序照着复制；复制件落在源表的文件夹里，要挪回来。

### 2026-10-29 pod-blanket 新套图改走 mooya ai_temu_deerflow 租户、mooya 配套上生产（03:43）

- 做了什么：mooya 侧（字标租户、`variant`、`/codes`、迁移 0064）从干净 worktree（`cb75449`）构建上 5175 / 5173，建租户与 Keycloak 账号、加服务客户端；线上 `podflow.yaml` 加 `mooya.clients.deerflow`、`submit_client: deerflow`，doctor 套图检查改探交套图的客户端，`scenes show` 带 `mooya_client`。
- 验证：新旧令牌 health 各回各的租户，job 565 / 566 建在 `ai_temu_deerflow`；SQLite 全量通过（含另一会话的候选表模板）。
- 部署要点：为等在出的套图跑完，`scenes.max_in_flight` 临时设 0 约 5.5 小时；长跑的 `scenes sync` 进程只在启动时读配置，改配置后要停掉旧进程（等租约过期再拉）。
- 运维：`pod_blanket` 角色密码轮换（SCRAM 预哈希经 stdin）；`/work` 清掉 MinIO 旧卷与旧镜像，余约 21GB。

### 2026-10-28 pod-blanket Temu 半托上架（妙手开放平台）引擎上线、开关关着（19:00）

- 做了什么：候选表每家店一列勾选框（勾哪列上哪家店、选完当场向 mooya 领货号，货号也是套图交付包名）；套图出完自动准备 10 张带字标上架图（原 Windows 转换逐字节一致、尺码图第 3）和 P15 标题；「选中的款」加店铺 / 货号 / 上架标题 / 确认上架，人勾确认后以每店样板商品克隆建进妙手采集箱、发布（box / auto），已上架记进 `listed_products` 与飞书「已上架的款」（双向同步）。
- 关键文件：`podflow/{miaoshou,stores,candidate_stores,temu,temu_assets,temu_title,listed_table}.py`、`prompts/P15.md`、`references/temu_title_rules.json`；mooya 多客户端（`mooya.clients` / `submit_client`、`scene_set_clients`）。
- 验证：SQLite 全量 536 通过；Postgres 相关 14 个文件 187 通过；线上 `status` / `doctor` 正常，生产库新建 7 张空表。
- 部署：`.pod-temu-wip` 整体覆盖线上（备份 `/work/backups/pod-blanket-skill-20261028_185812.tgz`、`postgres/pod_blanket_20261028_185802.dump`），人设 SOUL 更新；`temu.enabled` 未开，等 mooya 生产上线、店铺权限与样板。
- 事故：18:32 `/work` 写满（Postgres 容器测试的 pytest 临时目录 248MB 压垮了本已 99% 的盘），共享 Postgres 一次 PANIC 重启、约 5 分钟写入失败；清 Docker 构建缓存 1.55GB 恢复，剩约 1.8GB。

### 2026-10-27 pod-blanket 去掉构图判断、设计建议不锁、动态字段与换画法配额（23:59 上线）
- 做了什么：用户审查全部限制后要「尽量有丰富的变化」：P02 只看能不能改出看得见的变化（去掉「挤动构图判不能变」）；P04 锁定只认用户 / 修订意见 / 印制要求（写 `source`，没写的程序放回变化域）；动作 / 朝向 / 互动 / 承托 / 陪衬五个动态字段进单字段大改；大变化按配额出动态与换画法（线上单字段大改 0.34 / 0.34、三处组合 0.5 / 0.25、二次大变化 0.25 / 0.4），换画法按 23 种画法大类各分一种不重复的。重拆老系列用户说先不做。
- 关键文件：`fields.py`（`slot_kinds` 写了 slots 就按它、`is_dynamic`）、字典五个字段 `slots` / `big_change`、`stages/plan.py`（`big_applicable`、`quota_split` / `big_split` / `combo_split`、`assign_techniques` / `technique_guard`）、`stages/seed.py`（`LOCK_SOURCES`）、P02 / P04 / P05、doctor。
- 验证：新增 12 个用例，15 处变异严格口径变红；SQLite / Postgres 各 497（临时库）；skill / 人设 / SkillScan 198、`tests/skills` 85；预览 22 个系列。上线后发现 F03 换画法上限随调用变、计数与槽位对不上，改成按 `big_single_count` 算的固定上限，00:03 补上。
- 部署要点：回退只改 `podflow.yaml`（quota 改 0）；老系列被判不能变的动态字段靠 `combo_layout_fields` 放进大变化。
- 经验：并发执行者会让变异验证互相还原错代码、引用不存在的用例也会被当成「变红」：变异前先确认目标用例存在且是绿的，变红只认退出码 1。

### 2026-10-27 pod-blanket「选中的款」下载确认 + 排序（21:44 上线）
- 做了什么：用户要在「选中的款」也加下载确认，下图只看这一张表：勾了这一行沉到最底，新出来的套图在顶上；选「和交付包打通」「迁移旧标记」。一款一个勾「下载确认」，表按隐藏「排序」列排三组（待下载 → 还不能下 → 已下载）；一个批次的款都确认了自动标交付包已下载（能自动归档），交付包标了已下载包里的款自动打勾；重出 / 重生过图作废。
- 关键文件：新模块 `podflow/downloads.py`（表 `selected_downloads` / `selected_rows`、写入租约）、`feishu_table.py`（两列、`LAYOUT_VERSION` 3、`views_sorted`）、`packages.py`（`set_fingerprints`、双向打通）、`candidates.py`（事件按表分流、巡检拉起）、CLI `table downloaded` / `maintenance import-downloads`。
- 验证：新增 14 个用例，15 处变异变红，SQLite / Postgres 全量各 483；上线后只读复核 70 行排序与勾、4 个视图的排序。
- 部署要点：开关 `table.download_confirm`（缺省开、线上直接生效）；旧标记迁移先 dry-run（10 款、不自动标包、不归档），用户确认后 21:59 正式跑，10 款打勾沉底。
- 经验：列表接口带 `field_names` 返回文本形式（数字是字符串）；跨进程写同一组格子要把「算 → 写 → 记」放进同一把租约；程序写过的旧勾要和人新打的勾分开。

### 2026-10-27 pod-blanket 只用 sunburst、小变化以换主体为主、二次大变化（19:37 上线）
- 做了什么：用户说小变化很多但图都非常相似（颜色 / 装饰不明显，主体变化最明显），要小变化里大量是换主体，再基于换过主体的小变化做一轮大变化；同日要求只用 sunburst 出图、小 / 大变化都多一些、小变化 80% 换主体。生图只剩 `gpt-image-2.5-sunburst`（17:26 只改配置）；每轮小变化 30（八成至少一处换主体 D09，P14 给每个分不同的新主体）+ 大变化 24（单字段大改 12，同一大字段最多 2 次）+ 二次大变化 16（小变化出完图后程序自动挑换了主体的当底图，图生图输入也换成底图），一轮约 110 张。
- 关键文件：`subjects.py`（must / forbid）、`stages/plan.py`（`small_split` / `assign_swaps` / `plan_derived`）、新模块 `derive.py`（表 `derived_rounds`）、`stages/common.py` / `job.py`（`input_image_bytes`）、`ui.py`（`CARD_TEXT_BUDGET`）、P05 / P06 / 新增 P14。
- 验证：新增 17 个用例，9 处变异变红；和候选表看图那一路两次上线三方合并（0 冲突），SQLite / Postgres 各 471（Postgres 用临时独立库，避开同时在跑的另一路）。
- 部署要点：回退只改 `podflow.yaml`（`small_swap_ratio: 0`、`derived.enabled: false`、数量）；旧批次不会被自动派生；F08 / F10 旧拆解判主体不能换，19:57 按用户要求改 P02 / P04 判断（换外形不算挤动构图、主体可换时不锁不限定，不加例子），两张旧图先不重拆。
- 经验：两路同时开发要用不同的 Postgres 测试库；`--preview` 一类只读参数要在每个分支先判断，加用例断言不落库。

### 2026-10-27 pod-blanket 候选表「看图」卡片与下载列前移（18:49 全部摆好）
- 做了什么：用户要「看图」建表时就有改了什么 / 类型 / 出图方式和「选中」，下载原图、下载套图挪到前面；选「只要这四个字段」「候选表和『选中的款』都改、21 张旧表一起改」。用 Base v3 `visible_fields` / `card`（`base:view:*` 已开）摆视图：候选表表格视图开头 素材 · 缩略图 · 选中 · 三个下载链接，「看图」卡片四个字段、封面缩略图；「选中的款」开头 素材 · 缩略图 · 下载原图 · 下载套图。人藏的列照旧藏，人加的列跟着左边那一列走。
- 关键文件：`podflow/views.py`（`Layout` / `arrange` / `apply_layout` / `_v3_put`，去掉 `hide_field`）、`candidates.py`（`LAYOUT`、视图版本 4、旧表只摆列）、`feishu_table.py`（`SELECTED_FRONT`、`views_layout` 2）、假飞书。
- 验证：新增 5 个用例，6 项变异变红，SQLite / Postgres 各 453；上线后只读复核 21 张表 × 3 视图 + 选中的款 3 视图全对。
- 经验：v3 可见列接口收发的是列名（封面是字段 id）；第一版假飞书写成 id，18:19 上线后表格视图没动、只摆了画册，18:49 修正并升版本重摆。上线后要回读真实接口。

### 2026-10-27 pod-blanket 飞书消息精简：每小时待办 + 每天 3 次状态总结（13:26 上线）
- 做了什么：用户说飞书里推的太多，只要提醒待办（待挑选的裂变结果、待下载的套图）和每天几次总结；选「有待办每小时提醒一次、可配」「10:00 / 15:00 / 21:00」「自动推进的停发，人发起的回一行，出错两行红卡」。开关 `notify.style`（代码 / 样例 full，线上 brief）。
- 关键文件：新模块 `podflow/digest.py`（待办、状态总结、回执与红卡、`run_schedule`）；挂接 `notify`（`bg_finished` / `fix_finished` / `notify_tick`）、`scenes`（套图出完不发、没出成红卡、等人工进待办）、`shelf.announce`、`cli`（`_auto_tick`、`report digest|todo`、brief 时 `report daily` / `ui daily` 给总结）、`doctor`；渠道不改。
- 验证：新增 `test_brief_notify.py` 15 个（9 项变异各自变红）；和多工位那一路三方合并后 SQLite / Postgres 各 448；SkillScan / bundled / 人设 198、`tests/skills` 85。顺带给 `test_feishu_table` 3 个会和真实子进程抢租约的用例加 `spawned`。
- 部署：备份 `pod-blanket-skill-20261027_124941.tgz` / `postgres/pod_blanket_20261027_124941.dump` / `podflow.yaml.bak-20261027-brief`；13:01 按文件拷入，用户看过线上数据预览后 13:25 写 `notify.*` / `schedule.digest_at`，13:26 第一张「POD 待办」；SOUL 重装。回退只改 `notify.style: full`。
- 经验：别的会话会整份覆盖共用文件，新功能的开关判断放在新模块，挂接点只依赖新文件；测试里真拉起的后台子进程会和用例抢租约，副本里没有字节码缓存时必挂。

### 2026-10-26 pod-blanket 多工位出图 worker（19:09 上线）
- 做了什么：用户说后面大量出图、worker 不够、队列要没有空等；选「一个调度进程里开多条并行工位」「生图同时 8 张、P06 同时 3 个」。worker 不再 9 分钟一轮：8 条工位同时推进 8 个方向，共用进程内名额（`limits.py`），有活一直跑，运行中接新确认的方向和刚点的修改（修改优先、其余按任务轮流），没活 60 秒退，跑满 120 分钟或配置 / 代码变化先拉起接班的再退；回收只碰租约过期的任务；批次反馈放单独线程；修改卡片做完一个发一个。
- 关键文件：`worker.py`（重写）、`limits.py`（新）、`state.py`（`claim_job` fair、`recover_stale`、心跳）、`imagegen.py` / `llm.py` / `stages/job.py`（名额与放连接）、`directions.start_runs` / `fixes.start`（不带 `--job`）、`notify` / `bg` / `ui` / `doctor` / `store` / `feishu_table`、渠道 `pod_cards.py` 两句排队文案。
- 验证：新增 `test_worker_lanes.py`（16，连跑 3 遍稳定、6 项变异各自变红），改 4 个旧用例文件；和同日「候选表重排」那一路三方合并后 SQLite / Postgres 各 433，渠道 189。
- 部署：备份 skill / 渠道 / `podflow.yaml.bak-20261026-lanes` / `postgres/pod_blanket_20261026_184604.dump`；暂停后按文件拷入；线上加 `batch.workers: 8`、`image_concurrency: 8`、`llm_concurrency: 3`、`queue_order: fair`、`worker_idle_seconds: 60`、`worker_lifetime_minutes: 120`，删 `worker_max_minutes`；doctor 连接估算 22 / 30。上线 6 分钟完成 8 个方向（约 75 / 小时，原约 24），生图峰值 7 / 8，LLM 3 / 3 占满（P06 平均约 90 秒）是新瓶颈。
- 经验：回收在途工作要按租约过期判断；并发放在「工位 × 全局名额」，等名额时放下数据库连接。
- 2026-10-27 调名额：10-26 晚剩下 37 个方向 33 分钟出完（约 67 / 小时），LLM 3/3 一直占满、P06 中位 130 秒，上游 3 并发时每秒出 token 和串行一样；用户选「LLM 名额 6、工位 12」「只调名额」，线上改 `llm_concurrency: 6`、`workers: 12`（备份 `podflow.yaml.bak-20261027-llm6`），doctor 连接估算 26 / 30；下一批出图时核对，429 / 5xx 或每秒输出低于约 50 token 时降到 4–5。

### 2026-10-26 pod-blanket P06 容错（17:34 上线）
- 做了什么：当天 76 次 P06 有 27 次因漏写 5 个只做记录的字段被退回、6 次一段输出里有两个 JSON，J0361 / J0366 / J0375（及 J0398 / J0399）判失败。`llm.run_stage` 加 `normalize`：P06 只做记录的字段归位 / 补默认值；`json_objects` 解出多个 JSON 取能通过校验的；退回原文写 `logs/llm-rejects/`；S06 几次重答都没过放回队列重写一次（`llm.s06_job_retries`）。
- 验证：`test_p06_tolerance.py`（9，3 项变异各自变红），SQLite / Postgres 各 402。上线后 J0366 那次模型把 8 个字段写在 result 外面、程序挪回；J0361 / J0375 / J0403 是两个 JSON；5 个失败方向 `job redo` 后都出完。

### 2026-10-26 pod-blanket 候选表重排、预留行、先出套图与下载后归档（已上线）

- **用户要求：** 套图出完、交付包下载过才归档，任务多「套图完成」「套图已下载」两档；标了已下载的行沉底；方向一确认就在候选表预留「未生成」的行；出图中能先把选中的出套图（不算选款完成），全部出完才能选款完成，没出图的不算没选中；派发按钮放表顶。选人工标、只认批次交付包、按钮全放表顶，开了 `base:view:*`。
- **做法：** 视图按隐藏「排序」列排（v3 排序，`candidate_orders`），去掉表尾整块重建、旧控制行搬到表顶（`candidate_actions`：dispatch / accept / package）；预留行 `candidate_slots`；`table dispatch`，`accept` 要全部出完（积压挡住的不算）；`package_downloads` + `scenes downloaded [--undo]`、候选表交付包行打勾、卡片「B… 已下载」，标完只扫这个任务；任务 stage 与「下载 a/b」；`shelf.auto_block` 要全部标完。渠道 `pod_dispatch` / `pod_downloaded`。
- **验证：** 引擎 SQLite 417 / Postgres 408，渠道 188，SkillScan 同基线，人设 1、`tests/skills` 85。
- **上线：** 18:07 备份后拷入；首次同步 8 分钟（15 表补列、140 预留行、2424 行排序），画册不认 `hidden_fields`（1254019）、v3 排序有频率限制（800004135）各修一次后视图全部做完；渠道 18:23 写入。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-26 pod-blanket 字段字典 0.5（已上线）

- **用户要求：** 按已出的款看字段够不够、合不合现在的策划方式。复盘（已审 1329、选中 56）：组合 6.5% > 大改 4.4% > 小变化 2.6%，D41 在小变化里 1/168；构图锁挡住组合用动作 / 互动 / 陪衬等字段；物件、装饰几乎只有一个字段；配色只能整套换；有字的图缺文案；没选的图没原因。选 7 项、不选大变化构图降权。
- **做法：** 字典 0.5：单元类型 `object`、D59 单元配色 / D60 表面纹样（`since`，旧拆解按可变）、`slots`（D41 只进大改与组合）、region surface、整幅互斥对整槽生效；`field_pools` 出 small / big / combo 三池，组合另收 `variation.not_variable`（`layout_change`，`plan.combo_layout_fields`）；`style_scope` 只认整幅字段；文案库 `references/text_bank.json`；候选表「没选原因」多选列（`FIELDS_VERSION` 3）+ 新模块 `reasons.py` / 表 `selection_reasons`，P11 与 `table reasons` 用；P13 / P04–P07 / P11 措辞。
- **验证：** 新增 12 个用例；SQLite / Postgres 各 393；SkillScan / bundled / 人设 198、`tests/skills` 85。
- **上线：** 03:10 暂停、备份（skill tgz、库 dump、`podflow.yaml.bak-20261026-f05`）、按文件拷入、写 `plan.combo_layout_fields: true`、doctor、03:12 恢复、SOUL 重装；13 张候选表补列；`seed describe --all --force` 重写 14 张描述（约 19 分钟，0 失败）：33 个物件单元（控制器、太阳、海星贝壳、圣诞袜…），预览里物件挂上主体 / 轮廓 / 加五官 / 单元配色 / 表面纹样。还没真实策划过一轮。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-25 pod-blanket 只跑 GPT 两个模型、每轮 40 个方向（已上线，只改配置）

- **用户要求：** 出图时模型太多，去掉 Nano Banana 和 Edit 模型，只跑 GPT 的两个模型；小变化、大变化都一次性多出方向。选「小变化 24 + 大变化 16（单字段大改 8 + 三处组合 8），一轮约 112 张」「选款里已有的 nano / Edit 图保留」。
- **做法：** 只改线上 `podflow.yaml`（备份 `.bak-20261025-gptonly`）：`fanout` 只留 flare / sunburst、`i2i_edit: false`、`replaced_models` 把 nano 2.1 与 pro 指到 flare、`gen_concurrency: 4`、`plan` 24 / 16 / 8、删 nano 单价。引擎代码、样例配置和测试不动（槽位、卡片张数、P06 的模型家族都按配置算）。
- **验证：** 切换时没有在出图的任务；`doctor` 通过（一轮约 112 张）；`plan --family F01 --preview` 40 个槽位；小变化 2 槽位、大变化 4 槽位，P06 只要 gpt；SkillScan / bundled / 人设 198、`tests/skills` 85。
- **部署要点：** SKILL / guide / usage / runbook 按文件拷入，SOUL 重装；DEPLOYMENT「配置文件」与 Excel 同步（`excel-sync-2026-10-25.md` 同日追加）已更新。单字段大改按系列可变大字段数封顶（5–8 个）；实测旧任务 p50 约 5 分钟，一轮 40 个方向约 3 小时；40 个方向时挑选卡与任务明细卡约 24KB，再多要先给卡片分页。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-25 pod-blanket 任务归档、历史任务与上架状态（已上线，自动归档已开）

- **用户要求：** 候选表越积越多、不知道选过没有；选中的款越来越多、不知道上过没有；做完的任务要归档，又能随时调出继续裂变。选「选款完成 + 套图出完自动归档、卡片带调出」「上架状态三态单选」「两期一起做」，改成「不重传缩略图，同一本表格里挪进『已归档』文件夹」。
- **做法：** 新表 `seed_shelf` / `listing_marks`；新模块 `shelf.py`（归档 / 调出 / 有新动静自动调出 / sweep，候选表经 Base v3 块接口挪进挪出文件夹）、`views.py`（候选表「待选 / 看图 / 全部」、选中的款「待上架 / 看图 / 已上架 / 全部」，链接带 `view=`）、`listing.py`（三列、旧行补「待上架」、`table poll` 回读、`listing set`）；表名前缀【已选】【有新图】；任务列表「归档」按钮与「历史任务（n）」、历史任务卡（搜索 / 调出 / 继续裂变）；渠道 `pod_shelf / pod_archive / pod_restore`；S10 改叫「已入库」。
- **验证：** 新增 22 个引擎用例、渠道 `TestPodShelf`；和「可变单元」那一路三方合并后 SQLite / Postgres 各 378，含补上线修正的终版 SQLite 381，渠道 170，SkillScan 与基线一致。
- **上线：** 19:37 备份（库 `pod_blanket_20261025_193728.dump`、skill / SOUL / 渠道 tgz）后按文件拷入；`table sync` 补三列、56 行补「待上架」、7 表【已选】1 表【有新图】；13 张候选表建「全部」撞 1254020，改成先筛画册、最后建并重试后补上线修好；渠道 19:51 热重载；S03 手动归档 → 调出 → 再归档，候选表跟着挪；20:00 用户确认后 `shelf.auto: true`（备份 `.bak-20261025-shelf`），20:09 第一轮自动收起 S08 / S09 / S12 并发卡。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-25 pod-blanket 小变化按可变单元改（已上线）

- **用户要求：** 单主体图上改一个字段只动一个主体，两个字段也看不出；字段再多多主体图又改太多。要在反推时识别可以变化的主体（成组的同类元素算一个），小变化改两个「主体 - 字段」组合、三字段组合改三个；选「两类一起改」「直接全量切换」。
- **做法：** P13 另出可变单元清单（组 / 成员两层、类型、显著度、不成立的字段、英文点名），字段字典 0.4 加挂在哪 / 适用类型 / 部位 / 依赖 / 互斥 / 档位；新模块 `subjects.py` 配「单元 × 字段」组合（小档不出、脸部降档、同单元两处要大档且部位不同、整幅最多一处；单元均分、组内成员合占一份、同族衰减）；`plan.py` 按 `plan.unit` 与有没有清单分模式，指纹无单元时与旧算法一致、去单元签名拦旧方向；P05 / P06 / P07 / P04 按「处」写，P06 用 `unit_en` 点名；三字段组合改名三处组合；`plan --preview`。
- **验证：** 新增 `test_subject_pairs.py` 15 个、14 项变异变红；引擎 SQLite / Postgres 各 360；SkillScan / bundled / 人设 198、`tests/skills` 85。
- **上线：** 19:09 暂停，按文件拷入线上与 `.pod-wip`，`plan.unit: pairs`（备份 `podflow.yaml.bak-20261025-pairs`），`seed describe --all --force` 补 14 张清单（0 次退回）；抽查后补「按主体数判组」「成员合占一份」再拷入；19:27 恢复，SOUL 重装。另一路 `.pod-shelf-*` 改了其中 8 个文件，试合并干净。还没真实策划过一轮。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-25 pod-blanket 套图只出点缀版、文件名跟 mooya 交付包（已上线，mooya 走 5175）

- **用户要求：** 套图一套 16 张，只要点缀版；图片像 mooya 交付工具一样按数字编号方便上架，建议直接调交付包的功能让两边统一。选「设计图 + mooya 交付包（001–009 场景 + 010 尺码图），不放白底图」。
- **做法：** mooya 侧 `pod_blanket` 只出点缀版（9 张），出完的 job 带 `delivery` 交付清单（mooya 交付工作台「下载交付包」同一个函数）。这边 `_collect` 按清单拉图（清单外的尺码图走 `file-N`，存 role `delivery`），存表 `scene_files`；`zip_entries` 有清单就按它命名，没有退回旧命名；缩略图按清单、不放尺码图；交付包指纹算上清单；新命令 `scenes refresh --all [--seed] [--detach]`。
- **验证：** 引擎 345 SQLite / Postgres（新增 7 个，5 项变异各自变红），ruff；SkillScan / 人设 / 渠道 353、`tests/skills` 85；mooya dev job 257 与 5175 上 prod job 454 的真实清单都是 001–017（尾部适用场景 / 机洗 / 尺码图）。
- **上线：** 用户选「只重建 mooya 5175、deer-flow 指过去」「旧套图不重打」。引擎按文件拷入线上（备份 `pod-blanket-skill-20261025_173027.tgz`），`scene_files` 自动建表；5175 重建（回滚点 `mooya-internal-*:pre-delivery-20261025`）；`podflow.yaml` 的 `mooya.base_url` 5173 → 5175（备份 `.bak-20261025-mooya5175`），doctor 通过；SKILL / references / SOUL 随后上线。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-23 pod-blanket 套图批次交付包（已上线）

- **用户要求：** 问套图出完交付包在哪下载，要把交付包链接放到任务列表和选款表的开头，并考虑同一任务后续的裂变批次与套图；选「每个裂变批次一个包」「放在每个任务自己的候选表里」「已有的表新列加在最后、人手动拖一次」。
- **做法：** 新模块 `podflow/packages.py`（表 `scene_packages`）：批次里没有在出的套图就打包（等人工不挡），每款一个文件夹，内容变了重打、删旧对象，`oss.put_file` 流式上传；`scenes sync` 收尾打包、`kick` 只有包要打时拉起 `scenes pack`。链接放任务列表第一行与最前按钮、候选表「套图交付包」列（新表第 2 列，旧表补在最后；候选行整批改，套图行算进 `state_key`）、任务明细批次标题、套图出完卡片。CLI `scenes packages / pack / repack`。
- **验证：** 新增 `test_packages.py` 16 个，9 个变异变红；和控制行那一路合并后引擎 338 SQLite / Postgres；SkillScan / 人设 / 渠道 326、`tests/skills` 85。
- **上线：** 19:32，以控制行那一路的线上为底三方合并（`candidates.py` 重加）；首轮巡检约 30 秒打出 8 个包（73–520MB），13 张候选表补列、链接写入，下载 206、中文文件名。待用户把旧表的列拖到前面。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-23 pod-blanket 候选表里直接选款完成 + 套图行（已上线，实时待开放平台配置）

- **用户要求：** 选款完成不回聊天框、在候选表里直接做；问验收会不会扣积压（会，刚进表 / 表里删掉 / 没进表的不扣）；选「表最底下加控制行」「实时：事件订阅」，又要套图下载链接列在控制行下面。
- **做法：** 每张候选表最底下「▶ 选款完成」控制行（表 `candidate_controls`），勾上 → 飞书事件 `drive.file.bitable_record_changed_v1` → 渠道过滤 + 按表防抖 2 秒 → `table control`（引擎回读确认）→ 后台 `table accept --source table`，结果写回控制行；事件丢了巡检回读兜底。下面每个选中款一行套图（表 `candidate_scene_rows`，候选表补三列）。验收后当场 `directions.start_runs`，卡片写积压变化。新命令 `table control` / `table subscribe`，开关 `table.control_row`。
- **验证：** 新增 `test_candidate_control.py` 13 个、渠道 4 个；引擎 322 SQLite / Postgres；SkillScan / 人设 / 渠道 / bundled 353、技能审查 91。
- **上线：** 17:02（备份业务库与 skill）；首次同步发现飞书对没变的字段更新报 `1254606 DataNotChange`，13 张表补列失败，修好后 13 张表都有控制行、8 个任务 56 行套图；巡检里同步回读控制行要 14 秒（网关等 podctl 最多 30 秒），改成巡检点拉起后台 `table poll`。订阅等用户在开放平台开 `docs:event:subscribe` 等。另一路「套图批次交付包」19:32 以这一路为底合并后上线（见上）。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-22 pod-blanket 方向自动确认：图进聊天框后一路自动出图（已上线）

- **用户要求：** 图扔进聊天框之后的步骤都不需要人确认（选方向、选裂变方向都不要），一路自动到生图；选「全部自动确认（每轮 12 + 8，约 144 张）」「所有人发起的策划都算」。
- **做法：** 开关 `batch.auto_confirm_directions`（代码与样例缺省 false）。`cli._auto_plan` / `cmd_plan` 在 `plan_batch` 后调 `directions.auto_confirm` → `confirm(by="system:auto", pick=["all"], start=True)`，系列一并认可、后台出到出完；worker 补充规划不挂。确认出错只记 `auto_confirm_error`，批次留在待挑选。完成卡片改「已开始出图」（几张图、开始还是排队、积压满了何时接上、怎么停掉），按钮「任务明细」；策划按钮写「…并出图」；`doctor` warn；抢不到 worker 租约的后台 worker 不再发空卡。
- **验证：** 新增 `test_auto_confirm.py` 10 个（4 个变异各自变红）；引擎 306 SQLite / Postgres，和另一路合并后 309；SkillScan / 人设 / 渠道 257、`tests/skills` 85；线上 `doctor` 通过，工作台与任务列表实测「策划 20 个方向并出图」。
- **上线：** 另一路同时改「候选表两列」，在独立副本做、`git merge-file` 合进 `.pod-wip`（0 冲突），对方 00:16 上线一并带上；线上 `podflow.yaml` 备份 `.bak-20261022-autoconfirm` 后开 true。B016 不追认；开关打开时选款积压 1428 / 1500，新图会被积压挡住。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-22 pod-blanket 候选表两列分清、选款完成不误判新图（已上线）

- **起因：** 用户分不清候选表的「选中」和「状态」哪个用来选款。查代码发现「选款完成」先把新图补进表、紧接着读勾选，人没见过的新图会被直接算不要。
- **做法：** `candidates.py`：「状态」改名「选款结果」（程序写的结论，程序不读），两列加飞书字段说明；旧表在 `table sync` 第一步用「更新字段」改名补说明（带回原 `type` / `property`），按表记 meta `candidates.fields`，没改成照旧写「状态」，失败满 8 次停。`accept` 没勾的行只有验收前就在表里、进选款满 10 分钟才算不要，其余记 `fresh` 留到下次，验收卡片写明。
- **验证：** 引擎 299 SQLite / Postgres（新增 3 个），ruff；SkillScan / 人设 / 渠道 257、`tests/skills` 85。线上 10 张候选表改名 0 失败，飞书读回选项 id 与格子值都在；之前 S03 / S07 验收的 298 张不要里没有不到 10 分钟的。
- **上线：** `.pod-wip` 改测，按文件拷入 10 个文件，备份 `/work/backups/pod-blanket-skill-20261023-001608.tgz`，doctor 通过，SOUL 重装。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-21 pod-blanket 飞书卡片与 POD 对话里的编号带名字（已上线）

- **起因：** 用户说飞书里所有对话里的任务和图片只有编号，没有交付表格里加上的名字（任务短名字、「编号_方向短语」），分不清编号属于哪张图。
- **做法：** 新模块 `podflow/labels.py`（`ref` / `task` / `asset` / `assets` 批量 / `direction` / `job(s)` / `reviews`）：任务「S01 名字」、系列 / 批次「S01 名字 · B008」、图片「IMG…_短语」、方向 / 出图任务「V0012 标题」。卡片：待审项标题与图下的字、工作台系列 / 最近批次 / 进度 / 下一步、最近动态、已选款、挑选卡 / 任务明细首行、失败 / 修改 / 出图一轮结束 / 拆解未完成 / 图案 / 画面描述 / 套图 / 等人工卡、巡检结论。POD 对话：`status`、`review list`（批量）/ `decide`、`asset`、`job`、`directions show|history`、`scenes status|show`、拼图 `tiles` 带 `label` / `task`，SOUL / SKILL 加称呼规则。渠道审核与发原图提示读 `label`。回调参数、命令参数、mooya 任务名仍是编号。
- **验证：** 引擎 296 SQLite / Postgres（新增 `test_display_labels.py` 11 个），ruff；渠道 86 + 回归 679，上线后 SkillScan / 人设 / 渠道 257、`tests/skills` 85；线上 doctor 通过，选款卡、工作台、动态、已选款、`review list`（1098 条全带 label，1.25 秒）、`status`、`scenes status` 实数据核对。
- **上线：** 与「小变化两字段」并行，在独立副本做，等它上线后逐文件 `git merge-file` 三方合并（0 冲突），按文件拷入线上并同步回 `.pod-wip`；`pod_cards.py` 一次写入（热重载、飞书重连），SOUL 合并后重装。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-21 pod-blanket 小变化两字段、大变化三字段、绘制技法合并（已上线）

- **起因：** 用户觉得小变化只改一个字段变化太小；技法里的描边、渐变上色、纹理单独改在复杂图案上看不出来。选「小变化随机两个小变化字段；大变化要么一个主题 / 构图 / 技法字段，要么三个小变化字段」「每轮固定 12 + 8」。
- **做法：** 字段字典 0.3：D42–D44 并进 D41「绘制技法」，配技法变化清单 `change_forms`，旧拆解 / 系列 / 方向读取时归并；`plan.py` 改成程序随机挑字段（`field_pools` / `pool_counts` / `_pick_sets` / `plan_slots`，种子「系列:批次」，少改过的字段优先、同批不重复，池不够不凑数），P05 按类型分块，`_fit_task` 要求槽位字段全改；两轴组合取消；P05 重写槽位规则，P02 / P04 / P06 / P07 改口径并写明系列规则里「只改一个字段」以槽位为准。
- **验证：** 引擎 285 SQLite / Postgres，ruff；SkillScan / 人设 280；线上 doctor 通过，只读核对 11 个系列槽位（10 个 12 + 4 + 4，F03 3 + 1 + 1）。
- **上线：** 线上 `plan.*` 换五项、`default_positioning` 改「改两个字段」（备份 `podflow.yaml.bak-20261021-plan`）；B016–B018 是旧规则策划的，照常挑或「换一批」。现有 11 个系列规则都写着「小变化只改一个字段」，第一轮新规则策划要看 `slot_mismatch` 多不多。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-21 pod-blanket 画面描述与画风统一（已上线）

- **起因：** S03「奇幻恐龙卡通」的「金叶湖岸群像」背景画成写实暮色薄雾，和高饱和撞色卡通恐龙打架；「水潭环岸群像」文生图和原图脱钩——J0077 的 P06 看不到图、不知道 E01–E09 是什么，返回「COMPILATION BLOCKED」诊断文字，被原样发去出图。用户要拆解后对参考图做完整反推，换背景要守原画风；选「大变化保留文生图但按描述写」「先暂停，上线后这两个方向重出」。
- **做法：** 新步骤 S02D / P13 画面档案（`stages/profile.py`，表 `seed_descriptions`，`seed describe`）；P04–P07 带 `reference_profile`，统一画风规则（只有配色 / 技法方向整幅换画风），P05 加 `style_fit`，方向带 `style_scope`；P06 附参考图，`_validate_p06` 拦诊断文字与对象编号，blocked / failed 时任务停在 S06；`job redo` 作废已出的图重出。
- **验证：** 引擎 281 SQLite / Postgres（新增 `test_reference_profile.py` 13 个、`test_job_redo.py` 3 个），ruff；线上 `doctor` 通过。
- **上线：** 先 `pause`；部署后 `seed describe --all` 给 11 张参考图补写（17 分钟，每张 71–515 秒、3k–11k 输出 token，全部一次过校验；S03 还补出拆解漏记的第 10 只翼龙）；`job redo J0076 J0077`（18 张撤出选款、候选表删 18 行、B009 重开）；`resume` 后 J0076 / J0077 与 B015 剩下的任务按新规则出。实测新图背景与恐龙同一画法、文生图的动物与原图一致（旧 IMG00541 画的是「COMPILATION BLOCKED」监控墙）。P06 两次首版被校验退回后补了事件 `stage_output_rejected`。
- **注意：** worker 启动时 `recover_stale` 会把别的存活进程（如 describe）正在进行的调用标成 unknown，调用完成后会被改回成功（error 字段留着「进程中断」）。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-21 pod-blanket 待审积压上限调到 1000，再到 1500（已上线）

- **用户要求：** 把选图待审拉到 1000 个为上限；随后要求排队的任务全部出完再审（158 个任务还要出约 1229 张，积压会到约 1400），选了 1500。
- **做法：** 线上 `batch.review_backlog_limit` 200 → 1000 → 1500（备份 `podflow.yaml.bak-20261021-backlog` / `-backlog1500`）；`review.LIST_LIMIT = 2000` 作为 `list_reviews` 缺省（原 200，`review list` 与 xlsx 导出会截断），工作台待审页也用它（原 1000）。
- **验证：** 引擎 264 SQLite / Postgres（新增 `test_review_backlog.py` 2 个）、SkillScan / 人设 171、ruff；线上 `status` 显示积压 180 / 上限 1000，列表与工作台都是 180 条；调到 1500 后为积压 186 / 上限 1500、没有被挡住的任务，`doctor` 通过。
- **注意：** 当时 worker 在出 B009、B010–B015 排了 157 个任务（早上新传的 S04–S09），没等空闲就按文件上线（在跑进程不受影响）。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-21 pod-blanket 参考图接入确认冻结（已上线）

- **用户要求：** 参考图确认接入的过程暂时不需要（上传的图都要用），直接进入第一轮策划，先冷冻掉。
- **做法：** 开关 `intake.review`（缺省 true，线上 false，代码保留）：S01 看不清、模型拿不准都不开「参考图接入」待审，直接图案提取 → 拆解 → 自动策划，疑点记在接入记录 `intake_review`；授权受限照旧停。`analyze()` 开头放行冻结前停住的图（关掉接入待审、改回 `ingested`，S01 不重跑）；`doctor` warn。
- **验证：** 引擎 262 SQLite / Postgres（新增 `test_intake_freeze.py` 7 个）、SkillScan / 人设 / skills 280、`tests/skills` 85、ruff；线上 S03 放行（RV0371 关掉），16 分钟拆完并策划出 B009（F02 v1）27 个方向，卡片已发。
- **部署要点：** 按文件拷入 6 个文件；线上 `podflow.yaml` 备份 `.bak-20261021-intake` 后加 `intake: {review: false}`。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 素材名加方向短语（已上线）

- **用户要求：** 每张素材图的命名和候选表「素材」列加上方向短语（「方向」列那句）。选格式「IMG00123_三伙伴开怀大笑」，下载名、缩略图附件名、发原图、选款表「素材」列、套图设计图都改。
- **做法：** `stages/plan.asset_label` 从方向标题现算名字；两张表的「素材」列、缩略图上传名、下载链接、`ui.originals`、套图设计图都用它，存储路径不变。中文下载名用 RFC 5987 `filename*` 写进 OSS 签名链接（`oss.content_disposition`，ASCII 兜底是存储里的文件名）。旧行用新命令 `maintenance relabel-assets` 补改（重传缩略图、重签链接）。
- **验证：** 引擎 255 SQLite / Postgres（新增 `test_asset_label.py` 5 个，改 5 处旧断言）、SkillScan / 人设 / skills 280、`tests/skills` 85、ruff；线上 S01 候选 120 行补改完、0 失败（约 65 秒），飞书接口读回名字正确，签名链接 206 且浏览器文件名为「IMG00327_羊驼河马小熊猫.png」。
- **注意：** 飞书内置浏览器是否认 `filename*` 待用户手测；不认时退回 `IMG00327.png`。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 任务短名字（已上线）

- **用户要求：** 图片上传、创建任务之后，在对图片进行分析的同时给任务做一个短的名字：参考图的简短描述 + 当天的日期。选格式「森林三伙伴水彩 1020」，显示在任务列表 / 任务明细 / 人设汇报、这张图相关的卡片标题、候选表表名。
- **做法：** 新提示词 P12「任务命名」；`seed analyze` 没有名字时另起线程和 S01 同时跑（`stages/seed.py::name_seed`），描述去掉空格标点后 2–10 字、接上登记那天的月日，存新表 `seed_names`；失败只记事件，拆解照常。`task_label` / `subject_label` 统一显示「S01 名字（· F01 / B008）」；候选表建表带名字，已建的表由 `table sync` 调飞书「更新数据表」改名。新命令 `seed name [--set]`，开关 `task_name.enabled`。
- **验证：** 引擎 250 SQLite / Postgres（新增 `test_task_name.py` 13 个，含「P01 等 P12 到了才回」的并行用例）、SkillScan / 人设 / skills 280、`tests/skills` 85、ruff。
- **部署要点：** 另一路的套图修复同时在 `.pod-wip` 里改 `scenes.py`，等它先上线、再在其上补标题，最后按文件拷入（拷完线上与 `.pod-wip` 一致）；S01「动物三伙伴水彩 1008」、S03「奇幻恐龙卡通 1020」已补名，「S01 候选」已改名。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 套图接 mooya（已上线，接 mooya 生产）

- **用户要求：** 选款完成后一般不直接下载，删掉压缩包；接着出场景图，复用 mooya 的 pattern showcase blanket，直接调 mooya 的代码，那边代码和提示词更新这边自动生效。选「mooya 加机器调用接口、内部建图案管线 skip_dna 毛毯任务」「选款完成后自动出」。
- **做法：** mooya 新增 `/api/service/v1`（服务令牌、fail-closed，见 mooya 仓库 `feature-plans/service-api/`）；引擎新模块 `mooya.py` / `scenes.py`（表 `scene_sets` / `scene_images`，后台 `scenes sync` 交图、查进度、按版本拉原图、每款套图压缩包、选款表补 4 列、按任务发卡片）；`table accept` 去掉压缩包、末尾自动入队；任务列表第六步「套图」与「出套图」（渠道 `pod_scenes`）。
- **验证：** 引擎 233 SQLite / Postgres（新增 15）、渠道 / SkillScan / 人设 255、渠道回归 804、skills 85；沙箱对 mooya dev 复用 job 257 跑通（17 张图、18 个文件的压缩包，没有新建 mooya 任务）。
- **注意：** 用户确认后 mooya 生产已上接口（只叠接口文件，没带 mooya 工作区里未上线的毯子模板改动），线上 `mooya.base_url` 已切 5173；幂等键带库编号（联调时发现只带 SS 号会撞）。当晚审查后补修：等人工 / 已暂停的套图不占名额并发「套图等人工」卡片、入队在写事务里复查防重复、「套图出完」卡片写剩余款数（引擎 236 双后端；只装了 `scenes.py` 与测试、文档，`.pod-wip` 里另一路的 P12 任务命名没带上）。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 参考图 2D 化（已上线）

- **用户要求：** 把 Pattern DNA 上传参考图后先做的 2D 化（提取参考图里的图案）完整移植过来，放在上传之后马上做，图案提取出来再做方向分析。选「提取完自动接着分析、不加确认」「S01 只补提取，拆解不重做」。
- **做法：** 新步骤 S01P：原图压到 1536，照抄 Pattern DNA 的 `flatten_textile` 提示词图生图（模型同日按用户要求从 gpt-image-2 优先改成 2.5-flare → 2.5-sunburst），图案记在新表 `seed_patterns`；读图统一走 `reference_path` / `seed_bytes`，S02（图案 + 原图）、T01 图生图、S07 小变化质检、缩略图、拼图、选款表都换成图案，接入与授权仍看原图。新命令 `seed extract [--hint]`，卡片并排原图与图案（`im/v1/images`）。P02 输入改写，见 `excel-sync-2026-10-20.md`。
- **验证：** 引擎 214 SQLite / Postgres（新增 8 个）、SkillScan / 人设 171、skills 85 通过；线上 S01 用 gpt-image-2 一次提取成功（约 2 分钟，1856x2304），「图案已提取」卡片已发。
- **注意：** S01 的图案是改模型前 gpt-image-2 提的，没重提；B008 已出完、用的是原图，下一轮裂变起才用图案；提取会让画面放大铺满、留白变少，要人看卡片核对。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 多维表格选款（已上线）

- **用户要求：** 聊天框里选款不舒服：图放进飞书多维表格（缩略图）、打钩选中、有原图下载链接；在工作台针对任务选款完成验收，回读表格拿选中的款、下载压缩包。选「每个任务一张候选表」「表格和聊天框两边都能选」。
- **做法：** 新模块 `candidates.py`：每张参考图一张「S01 候选」（与选中的款同一个多维表格），进选款的图自动进表，聊天框的决定同步成勾和状态；`table accept`：勾上的选中、没勾的不要，再把这个任务选中的原图打成压缩包上 OSS、发签名链接。任务列表加「候选表 / 选款完成 / 下载压缩包」，渠道新动作 `pod_accept`。
- **验证：** 引擎 206 SQLite / Postgres、渠道 141 + 渠道 / 飞书回归 1059、SkillScan / 人设 171、skills 85 通过；线上 B008 的 120 张待选图进了「S01 候选」。
- **注意：** 「选款完成」会把待选里没勾的都记成不要，定了就不能改。压缩包同日被套图取代（见上一条）。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket 旧候选清出选款（已执行）

- **用户要求：** 把旧规则出的候选图都清掉，选款时直接看最新的图。
- **做法：** 新命令 `podctl maintenance dismiss-selection`：关掉指定批次开着的选款待审（不算人工没选，图和记录留着）；已选方向里因积压 / 预算阻断的任务，条件恢复后 `start_runs` 自动接上（原来只接 ready 的，积压清掉也会一直停着）。
- **验证：** 引擎 198 SQLite / Postgres、SkillScan / 人设 171、skills 85 通过；线上 B006 的 177 张清出，积压 201 → 24，选款只剩 B008 的 24 张；`podctl tick` 拉起 BG0378 接着出 B008 的 14 个任务。
- **注意：** 每轮出图约 100 张，积压上限 200，两轮不选款就会挡住出图。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-20 pod-blanket F01 修订成 v7（已执行）

- **用户要求：** 放开 v6 按旧口径写的小变化限制，现在就修订；选「B007 直接作废」「修订后只策划小变化 + 两轴组合」。
- **做法：** 程序补 `family revise --kinds`、「换一批」带 `--kinds`、P05 槽位现状读拆解完整取值（`CURRENT_CHARS 400`，原来截到 60 字）、`analysis_variation` 把拆解后改成只记录的字段挪进不能变；修订意见 8 条：D09 整组换动物、D14 头身比例、D18 动作、表情幅度、C01 / C07 / P06 口径、C06 整套换色、options 重写、其余不变。
- **验证：** 引擎 195 SQLite / Postgres、SkillScan / 人设 171、skills 85 通过；v7 逐条落实；B007 作废，B008 18 个方向（小 14 · 组合 4），D09 / D14 / D18 / D44 都出了方向，只跳过 D21；挑选卡 9.8KB。
- **经验：** 修订 + 策划约 15 分钟（P04 长）；系列规则要跟上字段字典的口径，否则 P05 照系列规则跳槽位。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-19 pod-blanket 小变化改得一眼看得出（已上线）

- **用户要求：** 小变化太小、几乎看不出：表情动作要几个主体一起变、服饰道具不能只改一个物体、小改动也要有构思、配色整套换成另一组和谐颜色。选「配色合并成整体配色」「B006 已出完的小变化保留、停掉没开始的组合」。
- **做法：** 字典每个小变化字段加 `small_change`（同类元素一起改），D37 改名整体配色，D24 / D36 / D39 改只记录（小变化字段 23 → 20）；P04–P07 按它改写，默认定位去掉「只改一处」。新命令 `directions cancel`（只停没开始的任务，方向记「已停掉」）与 `plan --kinds`。
- **验证：** 引擎 191 SQLite / Postgres、SkillScan / 人设 171、skills 85 通过；线上停掉 B006 的 4 个组合（J0040–J0043），`plan --kinds small,combo` → B007 15 个方向（小 11 · 组合 4），挑选卡 8.0KB。
- **经验：** 4 个组合全照抄了 P05 示例里的「薄荷珊瑚」，已改成抽象说法、组合之间不共用改动；F01 v6 系列规则（只换一个主体、表情平静、固定坐姿）挡住了 D09 / D14 / D18，修订系列待用户决定。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-19 pod-blanket 淘汰图放回选款（已执行）

- **做法：** 新命令 `podctl maintenance restore-rejected`：淘汰的图改回质检通过、标「未经质检」（原判定留在 `previous`），已结束任务当场预检、归档、开选款。
- **验证：** 引擎 186 SQLite / Postgres 通过；线上 B006 的 19 张（J0015–J0018）放回，选款待审 41 张。

### 2026-10-19 pod-blanket 质检暂停（已上线）

- **起因：** B006 前两个小变化方向 12 张终稿淘汰 11 张：质检把图生图对非目标细节的重绘判成「改了别处」，参考图又模糊。
- **用户决定：** 保留质检代码、暂时封存、先不跑，以后有需要再启用。
- **做法：** `qc.enabled`（缺省 true）；关掉时 S07 只做文件检查、标「未经质检」进选款，T01R 不再修质检判定的图，人工修改照常，doctor 警告。线上已关（备份 `podflow.yaml.bak-20261019-qc`）。
- **验证：** 引擎 184 SQLite / Postgres 通过。

### 2026-10-19 pod-blanket 清空旧任务（已执行）

- **用户要求：** 除了正在进行的任务，把老任务都删掉（以前的规则不用了）；选「S01 旧批次 + S02」「全部彻底删掉，含已选款和选款表」。
- **做法：** 新命令 `podctl maintenance purge-old`（`maintenance.purge_old` + `feishu_table.delete_rows` + `store.delete_tree`）：先 dry-run 列清单，再删选款表记录、一个事务按外键顺序删库、按目录删 OSS 与本机文件。
- **验证：** 引擎 182 SQLite / Postgres 通过；线上先备份 `pod_blanket_20261019_203543.dump`，删了 5 个批次 / 14 个方向 / 104 张图（已选 7）/ 待审 65 / 表格 7 行 / OSS 258 个对象 / F01 v1–v5 / S01-A01 / S02，没有失败；只剩 F01 v6 / B006，再跑 dry-run 为 0。
- **注意：** 不可恢复（数据库有备份，OSS 图没有）；调用账本与编号计数器保留。

### 2026-10-19 pod-blanket 挑选卡「全选 / 全不选」（已上线）

- **用户要求：** 方向太多，挑选卡要有全选和全不选。
- **做法：** 勾选框只在飞书本地切换，按钮走回调：引擎 `_resolve` 认 `all`、`pick` 按集合勾 / 取消，视图给 `pick_actions`；渠道新动作 `pod_plan_pick_all` → `directions pick B all [--off]` 后原地刷新，按钮放在表单外的清单上面。
- **验证：** 引擎 179 SQLite / Postgres、渠道 134、渠道 / 飞书回归 749 通过；线上 B006 卡片 14.3KB、按钮在清单上面，勾选未动。
- **部署要点：** 先覆盖引擎再写渠道文件，一次热重载、飞书自动重连。

### 2026-10-19 pod-blanket 取消原创性排除项 + 绘制技法小 / 大变化各一个（已上线）

- **用户要求：** X01 / X02（不复现参考图组合 / 布局）对大变化也不一定适用，大变化可以参考原图；X10 / X11（纯技法不算独立款 / 轴覆盖）也有问题，纯技法有时算小变化、有时算大变化。选「大变化没改的部分不要求也不禁止」「技法字段每轮小 / 大变化各一个」。
- **做法：** 字典小变化层级加 11 绘制技法 + `fields.kinds`，`plan_slots` 按 kinds 出槽位（技法同号分两组，按 `(kind, slot_id)` 排序），方向记录带类型；P04–P07 / G00 / `default_positioning` / 授权说明去掉原创性限制，P06 大变化没改的部分可沿用可调整。
- **验证：** 引擎 178 个 SQLite / Postgres 全过，SkillScan / 人设 171、skills 85 通过；线上 F01 v6（排除项只剩既有角色 / 非印花 / 文字等）→ B006 29 / 32 个方向（小 15、大 10、组合 4，技法 4 个字段小 / 大各一），P05 10 组 5.5 分钟，挑选卡 13.9KB。
- **部署要点：** 不动渠道；`podflow.yaml` 备份 `.bak-20261019`；SOUL 重装；B005 作废。
- **待办：** 用户挑 B006；Excel 按 `excel-sync-2026-10-19.md` 同步。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-16 pod-blanket 裂变改小变化 / 大变化 + 字段梳理（已上线）

- **用户要求：** 小变化只改一个字段（8 个维度）、构图不动；大变化改主题叙事 / 整体构图 / 绘制技法的一个字段或两轴组合；每轮往每个可行字段各出一个；梳理重复含糊的字段。选「每个可变字段 1 个 + 4 个组合」「小变化只做图生图 6 张」。
- **做法：** 字段字典 0.2（停用 17 个，`fields.py`）；P02 可变判断 + 门控；P04 变化域只放可变字段；P05 按槽位分组并发；小变化 i2i 6 张、P07 对照原图；挑选卡分段；`--reanalyze`。上线实测后补：LLM 流式（`llm.stream`）、流内报错重试、重拆接着做、「不照搬原构图」只约束大变化（`default_positioning` 同步）。
- **验证：** 引擎 175 个 SQLite / Postgres 全过，渠道 128、skills 85、SkillScan 245 通过；线上 S01 重拆 → F01 v5，B005 16 个方向（小 12 / 大 4），P02 290 秒、P05 9 组 4.8 分钟、挑选卡 8.9KB。
- **部署要点：** 先拷渠道文件（一次热重载）再覆盖引擎；`podflow.yaml` 备份 `.bak-20261016`；SOUL 重装。
- **待办：** 用户挑 B005；下一轮看技法 / 组合槽位是否补齐（B005 时被旧排除项挡掉）；Excel 按 `excel-sync-2026-10-16.md` 同步。详见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-15 pod-blanket 换模型：GPT 6.1 Sol + Nano Banana 2.1 + 图生图加 Edit（已上线）

- **用户要求：** GPT 5.6 全换成 GPT 6.1 Sol；生图去掉 Nano Banana Pro、换 Nano Banana 2.1，全部加上 Edit 模型（图生图除原模型外再用 Edit 模型跑一遍）。先说明了代理里 `X` + 参考图与 `X-edit` 同路由（Edit 那张只是多一次采样），用户仍选「照做」；旧 pro 图修复选「改用 2.1」。
- **做法：** P 阶段 `gpt-6.1-sol-high`；`fanout` 换 `gemini-nano-banana-2.1`；`image_generation.i2i_edit`（每个模型多一个 `model-edit#k@i2i`，共 9 路，`gen_concurrency: 9`）；`replaced_models` + `imagegen.current_model`（T01 与修复换接替模型）；`sync_slots` 改按配置对齐（原来按已有槽位推导，换模型不生效）；P06 只看原模型名。
- **验证：** 引擎 161 个（新增 7 个）SQLite 与 Postgres 各一遍全过；线上 doctor 通过、`doctor --probe` 6.1 一次 7 秒；nano-banana 2.1 文生图与 `-edit` 带参考图实测 4:5 / 2K 都出 1856×2304。
- **部署要点：** 确认没有后台任务后整体覆盖引擎，再改线上 `podflow.yaml`（备份 `.bak-20261015`）；SOUL / 人设 config 重装。
- **待办：** 用户在飞书点 B002「开始出图」看 9 路新模型；S02 拆解（BG0110，gpt-5.6 输出解析失败）要不要用 6.1 重跑由用户定。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-15 pod-blanket 选款表（已上线）

- **用户要求：** 做完的款用飞书表格呈现：看审核通过、要用的图，它的变化方向、原图是哪一张；只放缩略图免得塞满飞书空间；给下载链接。选了「多维表格」「程序自动建」。
- **做法：** 新增 `podflow/feishu_table.py`：程序以应用身份建多维表格（20 个字段 + 画册视图，加最近选款的人为 full_access），选中的款每行上传 512px 缩略图（约 40KB；原图平均 4.85MB），参考图缩略图复用，原图用 OSS V1 签名链接（下载成原文件名，90 天、剩 15 天续签）；改判删行、逐行失败上限 8、建表失败一小时退避；`review.decide` 选中后与巡检时 kick。抽出 `feishu.py`（通知共用）与 `lease.py`（存储上传共用）；新表 `table_rows`；CLI `podctl table init|sync|status`；已选款卡片「打开选款表」链接按钮。
- **验证：** 引擎 154 个测试 SQLite 与 Postgres 各一遍全过；渠道 64 个 + 回归 657 个（容器内）全过。用户开 `bitable:app` 后（只需这一项，加协作者接口也认它）线上建表、5 行写入：缩略图 25–42KB，参考图缩略图跨行复用、人员字段、单选新选项都被飞书接受；下载链接 206 + `attachment; filename="IMG00002.jpg"`，有效到 2027-01-13。
- **部署要点：** 先渠道后引擎；`table init` 也持同步租约（防止和巡检拉起的同步同时建出两张表）；线上 `podflow.yaml` 的 `table.enabled: true`；SOUL 重装。
- **待办：** 用户在飞书里看表。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-14 pod-blanket 任务列表与任务明细

- **用户要求：** 看不到详尽的任务明细（状态、完成到哪一步），要清晰罗列当前任务；完成的任务能点，继续生成裂变方向再继续裂变。选了「按参考图」「出完图就算完成」。
- **做法：** 新增 `podflow/tasks.py`（聚合查询按参考图给五步进度 拆解 / 策划 / 挑选 / 出图 x/y / 选款、状态分组、「现在」一行；方向细步骤用从 `next_step` 拆出的 `step_for` 现推）；`ui tasks` + 渠道 `pod_tasks` / `build_pod_tasks_card`（已完成任务带「继续裂变」表单，`pod_plan` 带 `back=tasks` 回到列表）；方向记录卡升级为任务明细卡（动作仍 `pod_history`）；工作台固定按钮「方向记录」→「任务列表」；CLI `podctl tasks [--family]`。
- **验证：** 引擎 147 个测试 SQLite 与 Postgres 各一遍全过；渠道 64 个 + 渠道 / 飞书 / slash / 人设回归 657 个（容器内隔离副本）全过；线上 `ui tasks` 显示 F01「等你开始出图」、出图 11/14、选款待选 44 · 选中 5。
- **部署要点：** 先覆盖引擎（新命令是新增的），再一次拷入渠道文件与测试（一次热重载）；SOUL 重装。改版前的旧批次排队且没开连续运行时算「等你开始出图」。
- **待办：** 用户在飞书看任务列表 / 任务明细，B002 出完后试「继续裂变」。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-14 pod-blanket 选款卡原图在前、写明裂变方向与模型

- **用户要求：** 选款时第一个看到任务的原图，也要看到这个任务的裂变方向、生成的模型和文生图 / 图生图。选了「每张一项」（每页仍 3 张）、「拼图也改」。
- **做法：** `ui.review_view` 选款项图片固定 `[原图 Sxx, 候选]`，说明为方向（编号、标题、组合 / 对照、批次）/ 每处改动 / 不变 / 出图（`model_label` · 文生图或图生图）；`stages/plan.direction_summary`（老变体按字段补）与方向记录共用；渠道 `_review_elements` 多图时「标题 → 图片并排 → 说明」。拼图按参考图分组、第一格原图，标签写方向标题与出图方式，中文字体走 `review.sheet_font`（线上 = mooya `NotoSansSC-Medium.ttf`，读不到退回 ASCII，`doctor` warn），返回 `originals` / `tiles`。
- **验证：** 引擎 132 个测试 SQLite 与 Postgres 各一遍全过；渠道 61 个 + 回归 654 个（容器内）全过；线上选款页与 B003 拼图人工看过（中文标签清楚）。
- **部署要点：** 先渠道后引擎（没有后台任务时）；线上 `podflow.yaml` 加 `review.sheet_font`；SOUL 重装。
- **待办：** 用户在飞书「待审 → 选款」看新布局。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-14 pod-blanket 挑选卡勾选清单 + 方向记录 + 带要求再策划

- **用户要求：** 勾选不要一次发一个请求，勾完统一提交；每张图做过的方向要记下来，再策划时作为不能重复的款放进上下文；能看到已有的方向再接着出。选了「勾选清单」「要可选输入框」。
- **做法：** 挑选卡改根节点 form + `checker`（`pick_V…`，本地切换），提交时 `form_value` → `directions confirm --pick --start`；`direction_records` 汇总系列全部变体与状态，精简后作为 P05 `completed_plan_index`，P05 改写不重复规则、加 `user_direction_request`；程序兜底 `duplicate_direction`；`plan --hint`（≤100 字，存 `plan_json.hint`，带要求的一轮不标耗尽）；`directions history` / `ui history` + 飞书方向记录卡（`pod_history`，输入框 `hint_F…`）。
- **验证：** 引擎 128 个测试 SQLite 与 Postgres 各一遍全过；渠道 60 个 + 渠道 / 飞书 / slash / 人设回归 653 个（容器内隔离副本）全过；线上 `ui history` 列出 F01 的 14 个方向，P05 方向记录约 8.5K 字符。
- **部署要点：** 先拷渠道文件（一次热重载），再覆盖引擎（只有出图 worker 在跑时）；SOUL 重装；`--hint` 一律写成单个参数 `--hint=…`。
- **待办：** 用户在飞书看方向记录卡、下一批验证勾选清单（V7.9+）；按 `excel-sync-2026-10-14.md`「同日追加」同步 Excel。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-14 pod-blanket 裂变方向先审后出图

- **用户要求：** 新图进来就开始策划；审核时简洁明了地说清每个方向往哪改、从哪些方位改；选了方向才往这几个方向出图。选了「只审一次」（系列随方向一起认可）、「每轮 8 个」。
- **做法：** P05 加 `title` / `brief`（方位枚举，from → to）/ `keep`，程序按改动字段推算方位并对齐；S05 只出候选（批次 `proposed`、`plan_selection` 待审，系列待审并入）；新 `podflow/directions.py` 勾选 / 确认（建任务、没选的进排除项、认可待认可系列）/ 换一批，选中的方向在 worker 结束、巡检、恢复时接着出，出完才发卡片；拆解 / 修订后自动策划；飞书挑选卡（`pod_plan_*` 动作，每个方向一个切换按钮）。
- **验证：** 引擎 122 个测试 SQLite 与 Postgres 各一遍全过；渠道 122 个、渠道 / 飞书 / slash 回归 781 个全过（容器内）；线上真实策划 F01 一次（P05 约 6 分钟一次通过，8 个方向简述与字段全部对得上），卡片已发飞书。
- **部署要点：** 渠道文件先在 `/tmp` 改好一次拷入，引擎在 `.pod-wip/` 改测后整体覆盖；线上 `podflow.yaml` 加 `batch.candidates` / `auto_plan_after_analyze`；SOUL 重装。改版前的批次（B002）不自动接着出。
- **待办：** ~~用户在飞书挑选 B003~~（10-14 已选 8 个方向）；按 `excel-sync-2026-10-14.md` 同步 Excel。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-14 修好 POD 对话无响应

- **现象：** POD 对话里上传图片，卡片只显示「(No response from agent)」。
- **原因：** 上游 #5077：`sandbox.allow_host_bash: true` 时 `LocalSandboxProvider` 不支持按人设隔离 skill，`SandboxMiddleware.before_agent` 拒绝运行带 `skills` 白名单的 Custom Agent；pod-blanket 配了 `skills: [pod-blanket]`，所有消息都失败（不只图片）。
- **做法：** 用户选「去掉白名单」（不给上游打补丁）：人设 config 去掉 `skills`，SOUL 写明只用 pod-blanket、只发图片也直接登记并拆解；新增 `backend/tests/test_fork_personas.py`（开着 host bash 时 `deploy/fork/agents/*` 不能设 `skills`），加回白名单时变红。
- **待办：** 用户在飞书验证 POD 对话。

### 2026-10-13 pod-blanket 质检待审并入选款 + 选款卡片内修改

- **用户要求：** 让人尽量少参与中间环节；选款里加「修改」，改完直接回到选款审；去掉素材授权待审；用卡片输入框写意见。
- **做法：** 质检存疑 / 调用失败记 `qc_pass` + 标记直接进选款，不再开 `asset_qc` / `seed_rights`；选款 `needs_changes` + 意见 → 后台 `worker --job`（新 `fixes.py`，kind `fix`）只改这一张，修改版跳过自动质检回选款，失败原图退回选款；绕过积压上限；worker 结束 / `resume` / `tick` 时接上排队或被打断的修改。渠道 `CardActionContext.form_value` + 根节点 form。
- **验证：** 引擎 109 个测试 SQLite 与 Postgres 各一遍全过；渠道 fork 测试 110 个（容器内）；线上 doctor 通过，网关热重载后飞书自动重连。
- **部署要点：** 引擎在 `.pod-wip/` 副本改测后覆盖回去；渠道文件先在 `/tmp` 改好再一次拷入（只触发一次热重载）；SOUL 已重装。线上没有未处理的旧类型待审，不需要迁移。
- **待办：** 用户在飞书手测修改流程（要 V6.8+）；按 `excel-sync-2026-10-13.md`「同日追加」同步 Excel。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-13 pod-blanket 去掉近重复判定 + 文生图 / 图生图同时跑

- **用户要求：** 检测重复的步骤全部去掉（相近的候选反倒好挑）；像 Pattern DNA 一样文生图、图生图一起跑。选了「除授权受限外都开图生图」「只保留计划去重」。
- **做法：** 删 S08 / P08 / `asset_dup` / `calibrate dedup` / pHash / Q10 / CFG18，`qc_pass` 直接进 S09；`image_generation.modes: [t2i, i2i]`、并发 6，槽位 `model#k` / `model#k@i2i`，S06 按配置与授权补齐或撤掉图生图槽位，P06 一次写 `prompts` + `i2i_prompts`，T01 图生图用原款模型名 + 参考图原图（不用 `-edit` 别名，修复也一样）；选款标出图方式，图生图并排参考图。新增 `podctl maintenance retire-dedup`。
- **验证：** 引擎 102 个测试在 SQLite 与 Postgres 各跑一遍全过；线上 doctor 全过；迁移把 5 张疑似重复当场归档进选款（选款 2 → 7），重跑无改动。
- **部署要点：** 在 `.pod-wip/` 副本里改和测，再整体覆盖回 `skills/public/pod-blanket/`（线上定时器每分钟调 podctl）；人设 SOUL 已重装。
- **待办：** 用户按 `feature-plans/pod-blanket-agent/excel-sync-2026-10-13.md` 同步 Excel；整体测试时看文生图 / 图生图哪种更常被选中、图生图是否太像参考图。详情见 `feature-plans/pod-blanket-agent/progress.md`。

### 2026-10-13 deer-flow 容器完全直连 + pod OSS 切内网

- **用户要求：** 暂不考虑海外工具，让 deer-flow 完全不走代理。范围只限 deer-flow 容器，cursor-agent 仍显式走 7890。
- **做法：** 根因是 `clashrestart` 不合并 mixin，运行中的 `runtime.yaml` 还在排除旧网桥。备份后用 `systemd-run` 后台执行 `_merge_config_restart`，只变了 `exclude-interface` 一行；再把 pod `podflow.yaml` 的 OSS endpoint 改为内网，`upload_rate_kbps: 0`。
- **验证：** 容器 DNS 拿到真实 IP（OSS 内网 `100.118.x`），飞书自动重连，cursor-agent 经代理能列出模型，Tailscale / Mooya 正常；pod doctor 全过，4MB 上传 0.26 秒、下载 0.15 秒。
- **代价：** DuckDuckGo / Jina 直连不通，`web_search` / `web_fetch` 失效（用户已接受）；Tavily / Serper / GitHub 可用。
- **回滚：** 把 `resources/runtime.yaml.bak-20261013` 换回并重启 mihomo；pod 切回公网 endpoint 并限速 300。

### 2026-10-13 pod-blanket 复用 mooya 的 Postgres 与 OSS

- **用户要求：** 图片存阿里云 OSS、数据库用 mooya 的 Postgres。用户选「POD 业务库独立库」+「OSS 为准、本机缓存」。
- **基础设施：** mooya Postgres 实例上建 `pod_blanket` / `pod_blanket_test` 两个库和同名角色；连接串和 OSS 凭证写进 pod `secrets.env`（不打印）；overlay 设 `UV_EXTRAS=postgres` 后重建网关（飞书离线约 2 分钟）。
- **引擎：** `db.PgDB` 适配 SQLite 写法的 SQL（advisory lock 单写者）、`podctl db migrate-from-sqlite`；`oss.py`（httpx V1 签名）+ `store.py` 以 OSS 为准（待上传表、后台单进程限速上传、缺失拉回并校验）、`podctl storage status / sync / prune`、doctor 新增检查。
- **验证：** 引擎 101 个测试在 SQLite 与 Postgres 各跑一遍全过；真实 OSS + Postgres 端到端通过；03:30–03:45 正式迁移，18 张表行数一致，32 个文件（63MB）全部上传，冒烟包括删除本机副本后自动拉回。
- **遗留：** OSS 内网 endpoint 当时因 clash 名单过期不通，先走公网并限速，当天已切内网（见上一条）；备份脚本 `scripts/fork/backup_pod_blanket.sh` 待加 cron。详情见 `feature-plans/pod-blanket-agent/`。

### 2026-10-12 POD 流程清晰化与工作台增强

- **起因（用户）：** 使用流程不清晰；用户选了全部五项改进，定时改用网关定时器。
- **引擎：** `podflow/bg.py` + `bg_tasks`（后台任务登记、步骤、摘要、死进程回收、完成 / 失败卡片）；`ui dashboard` 加 `progress` / `next_steps`；`ui timeline / gallery / originals`；采纳提案自动 `family revise`；`tick --auto`（`schedule` 配置，日报每天一次）；`plan --limit` 限制在 `batch.size` 内，后台裂变 / 出图防重复提交。
- **渠道：** `pod_cards.py` 画「进度 / 下一步」与新固定按钮，新增 7 个动作（裂变、出图、连续运行开关、动态、已选款、发原图）；`ForkFeishuChannel.start / stop` 挂定时器。
- **文档：** 新增 `references/usage.md`；SKILL / SOUL（已重装）/ DEPLOYMENT / 补丁清单同步；数据目录 `podflow.yaml` 加 `schedule`。
- **验证：** 引擎 92 个、渠道 41 个测试通过，ruff 通过；线上视图实数据正确，定时器首跳巡检正常（窗口未开 → stop、不发通知）。
- **详情：** `feature-plans/pod-blanket-agent/`；按钮待用户手测。

### 2026-10-10 pod-blanket P05 / P06 改写（参考 Pattern DNA）

- **前提（用户）：** 对一张底图做幅度更大、种类更多的变形。
- **只借拉大变化的写法：** 从 Mooya 纹样爆改借了「目标写成品、纯文生图不提参考图、分模型写法、同批互不雷同」；它守住原图的保守规则一律不借（明细见 `skills/public/pod-blanket/references/SOURCE.md`）。
- **P05：**
  - 每批约 3/4 组合变形（2–3 个视觉维度）+ 约 1/4 单轴对照；
  - 程序按视觉维度判定类型，执行对照配额（`batch.control_ratio`），丢弃无视觉改动的任务；
  - 覆盖统计拆分组合轴。
- **P06：**
  - gemini / gpt 各一份英文提示词 + 中文摘要；只保留明确列出的保留项；
  - 缺家族或出现参考图措辞就重答；
  - T01 按家族取用，旧任务回落。
- **验证：** 引擎测试 80 个通过。
- **待办：** 用户把新全文同步回 Excel（`feature-plans/pod-blanket-agent/excel-sync-2026-10-10.md`）；整体测试时观察疑似重复率。

### 2026-10-10 飞书 POD 工作台 + LiteLLM 语言模型接入

- **LiteLLM 模型：**
  - 用 `scripts/fork/probe_litellm_models.py` 探测 15 个候选（对话 / 流式 / 两步工具 / 识图），接入 13 个（gpt-5.6 terra / sol 各四档、luna 两档、deepseek-v4 三个）进 `deploy/fork/config.yaml`。
  - `LITELLM_API_KEY` 先进 `.env` 并 recreate，再改 config（缺变量会让整份配置加载失败）。
  - 用 `create_chat_model` 两步工具调用、流式输出、内嵌客户端完整对话做了验证。
- **POD 工作台：**
  - `/pod` 卡片：状态、带缩略图的待审页、按钮直接裁决、巡检、暂停、日报、进出 POD 专属对话。
  - 引擎：`podflow/ui.py` 提供视图 JSON；通知改成带按钮的卡片。
  - 渠道：`fork/pod_bridge.py` 与 `fork/pod_cards.py`。
  - 顺带修复：已绑定账号新建线程时，会话快照的人设记错（指针镜像到 store）。
- **验证：** 引擎测试 71 个、POD 渠道测试 23 个、渠道 / slash 回归 513 个、根目录 skill 测试 85 个，全部通过；卡片过飞书真实接口（上传、发送、patch）。
- **详情：** `feature-plans/pod-blanket-agent/`；按钮点击待用户手测。

### 2026-10-08 pod-blanket 长任务 agent（POD 毛毯设计流水线）M1

- 依据用户方案 xlsx（14 维拆解 / G00+P00–P11 / S00–S11 / Q01–Q18）在 `skills/public/pod-blanket/` 建引擎 `podflow`（SQLite 业务库、调用账本、状态机与单 worker 租约、三路生图、质检去重、审核、飞书通知）+ `pod-blanket` 人设（`deploy/fork/agents/`）。
- 模型：gpt-5.6-sol-high（P 阶段）+ nano-banana pro / gpt-image-2.5 flare / sunburst，经 mooya LiteLLM；用户决定暂不设预算、不计费（`budget.enforce: false`）。
- 验证：59 个 mock 单测 + 6 个安全性质变异全红；容器内 doctor / probe / 飞书通知 / 人设真实对话均通过；M1 用 S01 跑通（系列经人工更正「小象 ≠ 考拉」后批准，B001 3 任务 × 3 路）。
- 实跑修掉两处：2.5 `-edit` 不认 `format`（LiteLLM 包成 500 被误重试）、质检把系统性未验证项判待审。
- M1 结果：最终 3 张自动归档、5 张疑似重复待人工、1 张淘汰；首检 5/9、独立候选 3/4；48 次调用。M3 接线完成（scheduler 生效、通知去重、日报入口）；用户决定先不裁决 / 不跑 M2，搭完后整体测试。
- 详情：`feature-plans/pod-blanket-agent/`。

### 2026-10-08 主目录切换到 main 并重建 dev 容器

- 自建 `local-uv:0.11.1`，先在 worktree 预构建镜像，再停栈 → detach worktree → `git switch main` → `rebuild-dev.sh --reset-venv`；飞书离线约 3 分钟，gateway 启动与飞书长连接正常。
- `.env` 删 `UV_INDEX_URL`（已备份）；`docker/.env` 写 `BIND_HOST` / `DEER_FLOW_DEV_ALLOWED_ORIGINS`；去掉 `extensions_config.json` 的示例占位 interceptor。
- 待办：`/setup` → 迁移 → `/connect` → 手测（见 upstream-sync progress）。

### 2026-10-07 飞书账号绑定与旧数据迁移演练

- `/sessions` 当前指针改走绑定库；删除当前会话会改指向或新开；绑定后第一次查找沿用旧指针。飞书卡片按绑定身份构建，未绑定只回提示，合成命令附身份。
- `scripts/fork/migrate_default_owner.py`：预览默认，`--apply` 先备份再改库、复制线程目录与 `memory.json`（不覆盖）。
- 验证：fork 与渠道相关测试通过；全量单测 21,223 通过 / 3 个 `.xhtml` 环境性失败。副本上演练：旧库升到 `0026`，管理员可见 7 个旧线程和 7 条记忆。线上数据未动。
- 详情：`feature-plans/upstream-sync-2026-09/`。切换、`/setup`、正式迁移待确认。

### 2026-09-29 上游同步重建（sync/upstream-2026-09）

- 以 `upstream/main`（PR #5990）为基线重建 fork，逐项移植：cursor-agent overlay、子代理 thinking 开关、飞书功能包（`app/channels/fork/`）、`/status` 子任务 token、config.yaml 迁移到 `config_version 50`。
- 决策：`flatten_p2p` 废弃（上游原生）；人设改走上游线程钉住机制；不移植 harness 层的子任务 token 增量上报。
- 验证：ruff 全量通过；全量单测 21,202 通过 / 3 失败（均为宿主机缺 `/etc/mime.types` 导致的 `.xhtml` 环境性失败）；`config.yaml` 经 `AppConfig` 加载校验。
- 已推送：origin `main` `60270043` → `3759de00`（force-with-lease）；主目录切换与容器重建待执行。
- 详情：`feature-plans/upstream-sync-2026-09/`。

### 2026-09-29 Cursor Rules 与 Memory Bank 多人模式

- `.cursor/rules` 7 条（Memory Bank / Feature Planning / DEPLOYMENT 联动 / 开发环境 / 上游同步 / 回复风格 / 模块文档）+ `memory-bank-merge` skill。
- memory-bank 纳入 git：OWNERS、个人分片模板、预算脚本、pre-commit 拦截、CI owner 校验 + gitleaks、CODEOWNERS。

### 2026-09-28 宿主机 DNS 修复

- 根因：Tailscale `ts-input` 链丢弃 `100.64.0.0/10` 的非 tailscale0 流量，误伤阿里内网 DNS。
- 修复：`ts-input` 首位放行 eth0 的 `100.100.0.0/16`，`tailscale-aliyun-allow.timer` 每 30 秒补回。

### 2026-06-23 fork 定制整理

- 提交飞书交互卡片与会话级设置、子代理 thinking 开关、容器内 cursor-agent、追踪 `config.yaml`；随后的 `/sessions` 多会话、进度卡片、子任务实时 token 以 WIP 形式留在 `legacy/fork-2026-06`。

### 2026-06-11 ~ 06-16 飞书指挥 Cursor 远程编程

- `/repo` 工作目录卡片、机器人自定义菜单（bot.menu_v6）、单聊扁平化、多项目根目录（`/projects` + `/prod_data`）。
- cursor-agent 定向代理 wrapper（走 clash 可见约 120 个模型）；角色模型固定 Opus 4.8 Thinking。

### 2026-06-09 ~ 06-10 基础配置与首次启动

- 豆包 Seed 2.0 Pro 为默认模型；飞书 + 个人微信渠道；国内镜像构建（自建 `local-uv`、阿里云 PyPI / apt、npmmirror）；inotify 调大修复前端 500。

## 待办 TODO

- （2026-12-08）fork CI 的 Unit Tests 除 `test_fork_personas` 外还有失败（4 个分片都红），日志要登录 GitHub 才能看：看 Actions 里各分片失败的用例，分清 fork 引入还是环境问题；Replay E2E 渲染层挂在 `npx playwright install chromium --with-deps`，下次同步上游后复核。
- （2026-12-07 从 activeContext 外迁）11-19 后台长重试（20:50 上线）：盯第一次真实接手（doctor「后台长重试」、`auto_retries`、事件 `job_retry` / `auto_retry_gave_up`）和出图任务重开后的出图量；S574 改用原图的图生图会不会被拒（见 progress.md 11-19 两条）。
- （2026-12-07 从 activeContext 外迁）周表格续本（11-23 16:05 上线，18:17 改成批建行）：3,640 条候选约 19:15 写完（每小时约 3,300 行），之后核对 W47 续 2 的「11-20 周五（续）」/ 11-21 / 11-22 张数、`table sync` 回到十几分钟；W48 约周四续本时看 `doctor` 用量（见 `feature-plans/pod-weekly-books/progress.md`）。
- pod-blanket 二次大变化：2026-11-19 起后台长重试（`batch.auto_retry` 的 derive 一类）会接手 72 小时内线路类失败的；窗口外的存量（11-12 王小雪 S296 / S302 / S305 的 B565 / B553 / B581，连接断开失败）仍要手动 `podctl plan --derive-from B547 / B538 / B545`，用户没要求补。
- ~~业务库连接（待用户定）：一次传十几张图时 `seed analyze` 打满 60 个连接~~ → 2026-11-30 起同时最多拆 8 张且按网关容器内存实占放行（`batch.analyze_max_running` / `batch.memory_guard`），连接与内存一起压住；再满再看。
- pod-blanket 巡检段（10 分钟一次）常超过网关调用 podctl 的 30 秒被杀：`shelf.sweep` 扫 1092 个任务约 24 秒（11-30 实测），排在它后面的「下载图案转 JPG」kick 和那一分钟的出包队列 / 底账 / 排队补拉会被跳过（下一分钟补上）。可选：`shelf.sweep` 挪到后台或加缓存、巡检段单独超时。 2026-12-07 复查：网关日志自 11-29 起每天约 150 条 `auto tick failed … 超时（30 秒）`；`ui tasks`（1428 个任务、待审 66277）也要 30 秒上下，飞书工作台「任务列表」同样会撞 30 秒（网页插件已放到 90 秒）。要查 tick / ui 的慢查询。
- POD 网页端（2026-12-07）：把 `backend/.deer-flow/member_web_credentials.txt` 里 4 位成员的初始密码发给本人（发完删行）；成员在家用网页要先把出口 IP 加进安全组（见 `feature-plans/pod-web-console/progress.md`）。
- 飞书手测（管理员与 `default` 数据迁移已于 2026-10-09 完成；同日飞书应用换到用户新企业并已 `/connect` 绑定，见 `feature-plans/upstream-sync-2026-09/progress.md`）。
- pod-blanket：整体测试 → 开 24 小时连续运行前重新评估预算（见 `feature-plans/pod-blanket-agent/progress.md`）；巡检 / 日报已由网关定时器驱动，不再建定时任务。
- pod-blanket 方案 Excel 同步：`excel-sync-2026-10-10.md`（P05 / P06）与 `excel-sync-2026-10-13.md`（删 S08 / P08 / Q10 / CFG18、P06 双模式新全文），由用户执行；2026-10-21 新增 `excel-sync-2026-10-21.md`（S02D / P13 全文、P04–P07 画风统一改动）。
- pod-blanket：`state.recover_stale` 只看调用 owner 不是自己，会把别的存活进程（describe / analyze / plan 后台任务）正在进行的 LLM 调用标成 unknown（完成后被改回成功，`error` 留着「进程中断」）；可改成只回收 owner 进程已不在的调用。
- 给 `scripts/fork/backup_pod_blanket.sh` 加 cron（03:00 `pod_blanket`、03:10 `PG_DATABASE=deerflow`，脚本注释里有写法）；mooya 自己的 `backup_postgres.sh` 也没有定时任务，需要提醒用户。
- `/work` 防写满（2026-11-05 第三次写满后）：查 pod-blanket 本机素材产出为什么从每天 3–5G 涨到 20–31G（11-05 清理前裂变出图 `assets/families` 50G、套图 `assets/scenes` 7.2G）；`/work` 剩余空间过低时发飞书告警（现在只有每小时清理日志）；根盘 `/` 只剩约 2.5G。
- ~~2026-11-12 后删除 SQLite 回滚文件~~：2026-11-02 飞书真人验证通过后已提前删（见「已完成里程碑」同日条目）；剩根盘 `/root/deerflow-sqlite-archive/`（正式快照 gzip，约 45MB）11-12 后删。
- 飞书 POD 工作台手测（菜单加 `POD` / `POD_CHAT`；清单见 `feature-plans/pod-blanket-agent/progress.md`「待手测」）。
- 宿主机 `backend/.venv` 仍是切换前的旧环境：需要时按 DEPLOYMENT.md 的镜像流程重建，目前测试在容器里跑。
- 绑定后的飞书手测清单（同上）。
- 飞书开放平台：回调订阅为长连接方式；事件订阅含 `application.bot.menu_v6`；菜单项 event_key 按 `productContext.md` 配置。
- 微信拿到真实 iLink 凭证后启用。
- inotify 配置持久化到 `/etc/sysctl.d/`。
- mihomo 合并重启后，公网 2026 入口待用户从外网确认一次（本机与 eth0 地址已返回 200；2026-10-23 从 activeContext 外迁）。

## 已知问题 / 风险

- 妙手停单（2026-11-16、11-22 两次）：妙手不从 Temu 拉单时 mooya 同步照常成功、只是没有新单，开放接口也不能替妙手去拉，只能人在妙手 ERP 点「同步订单」或重授订单授权。11-27 起 `notify.orders_watch` 会在推送群提醒并在单回来后补发（`feature-plans/pod-orders-watch`）；11-22 那次到 11-27 18:11 还没回来（11-24 重授后也没有）；11-30 03:xx 复查仍停着（`orders_watch` stalled、只到 11-22 06:58，mooya `temu_order_lines` 3 天 0 条），新动销与自动出规格图都因此没有触发。
- ~~`podctl temu retry`（`temu.engine: mooya`）会被正在跑的那一轮 `temu sync` 刷回 failed（2026-11-26）~~：2026-11-27 19:08 已修（`mooya_listing._reconfirmed`，见已完成同日条目）。
- pod-blanket `feishu.Client` 只在进入时取一次 tenant token、不重取：一次同步跑得久（升两百多张候选表的视图）会在后半段撞上 99991663，剩下的表各记一次失败、由下一次同步补上（11-10 两次）。失败满 8 次就不再试；以后大批量升级前可以先给 Client 加撞 99991663 时重取 token。
- 候选表的「已选中」等画册筛选是共用的，有人在飞书里改了，所有人看到的都跟着变（11-11 又有 6 张被改）；用户 11-11 定程序不自动改回，视图版本 12 起升版本也不重写版本 11 起的表的筛选，要改回只能运维一次性处理。
- 2026-11-09 18:09–18:36 一次登记 S236–S253 共 18 张图：每个拆解进程占 5 个业务库连接，60 个上限 19:1x–19:3x 一直满，S253 的拆解因此失败，巡检和表格同步也间歇连不上。同一时段 P02 / P05 / P06 的输出大量被截断（「Unterminated string」，从 18:40 起每 10 分钟 20–55 次），S249–S251 因此拆解失败。这四个要重跑；连接上限或拆解并发要不要再调，等用户定。11-11 15:4x 一次进了 15 张（S272–S286），又占满（16:27 查：这些拆解占 56 个，`table status` 从 16:15 起报 too many connections；已经在跑的表格同步不受影响）。11-29 20:31 一次 26 张更把网关容器 6G 吃满、网关 worker 被 OOM 杀掉；11-30 起同时最多拆 8 张、按内存放行，容器 7G（`batch.analyze_max_running` / `batch.memory_guard`，见已完成同日两条）。
- 上游会为 p2p 的每条回复记录话题映射，`store.json` 会随消息量缓慢增长（旧 fork 曾跳过）。
- 启用绑定后，未在 Web 连接飞书的用户无法使用机器人，直到单聊发送 `/connect`。
- 2026-10-14 起自助注册临时打开（给团队成员）：打开期间能访问 2026 端口的人都能注册，账号可经 agent 执行 host bash、读写 `/prod_data`；成员注册完要改回 `false`。POD 通知只发 `podflow.yaml` 的 `notify.feishu.receive_id`（管理员单聊），成员点的后台任务完成卡片不会发给成员本人。
- 群聊话题下 `/sessions` 仍是 chat 级登记。
- pod-blanket 预算控制关闭期间，付费调用只受批次大小、worker 时限、试运行窗口与审核积压上限约束；2026-10-15 到 10-25 每个任务出 9 张（图生图另加 Edit），2026-10-25 起大变化 4 张、小变化 2 张，每轮 40 个方向约 112 张。
- pod-blanket 去掉近重复判定后，没有自动检查拦「照抄参考图」；图生图把参考图原图发给模型（授权未知也做，用户决定），只靠选款时并排看参考图把关。
- pod-blanket 套图依赖 mooya：mooya 宕机、令牌轮换、预设下线时套图停住（`doctor` 报错、全局退避，恢复后自动接上）；套图的模型费用在 mooya 租户 `platform_internal`，不进 pod 的调用账本和预算。
- deer-flow 容器直连后，`web_search`（DuckDuckGo）和 `web_fetch`（Jina）不通；需要海外搜索时换成 Tavily 这类直连能用的工具。
- 大跨度同步后的第一次推送会触发上游全套 CI：agent-guidance（上游 `middlewares/AGENTS.md` 继承链超限）、Skill Review、E2E 书签插件失败与 fork 无关；单测 / Blocking IO 失败已通过把部署配置移到 `deploy/fork/` 解决。
- 2026-11-06 14:07–14:24 业务库角色 `pod_blanket` 的 30 个连接打满（`too many connections for role`）：96 次候选表记录变更（`table control`）、4 次巡检失败；漏掉的勾靠候选表巡检回读（每 30 分钟，按 `last_modified_by` 记人）补上，15:23 已回读过。谁占满的没查；再出现时查 `pg_stat_activity` 里 `pod_blanket` 的连接来源。
