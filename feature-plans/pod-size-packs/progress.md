# 动销规格图案包 · 进度

[Last Updated: 2026-12-04]

## 2026-12-04 15:27 设计出血（`.pod-bleed-wip`）

- **起因**：用户要在自动拉伸 / 裁切出的规格图交付前加设计出血（四边各 4 cm），在 mooya 侧四张样图（豹纹鞋、睡帽小熊、圣诞可可、圣诞毛衣）对比「边框沿法线拉开」和「镜像外扩」后选前者；皇冠图试跑（mooya dev 真判档 + 四个尺寸）确认后接入。
- **改动**：新 `scripts/podflow/bleed.py`；`size_packs.make_pack`（`TARGET_INCHES`、按成品排序后写 zip、`bleed_of` / `pack_label`、`method_text` 末尾）；`custom_orders.fit_size`（按订单尺寸加，`result.print.bleed`）；`digest._pack_lines` 用 `pack_label`；`doctor._size_bleed_check`；样例 `bleed_cm: 0`；SKILL / usage / guide；人设「规格图案」一句。
- **测试**：新 `tests/test_bleed.py` 6 个，`test_size_packs.py` 3 个、`test_custom_orders.py` 1 个；SQLite 全量 1141 过（405 / 348 / 388）；Postgres（网关容器，两把锁）bleed / size_packs / custom_orders / lookup / brief_notify 87 过；13 项变异全抓到（`/work/tmp/bleed-tests/mutate.py`、`mutate2.py`；第一轮漏的「doctor 不挂这一行」补了用例）；ruff check 干净，新文件整份 format，老文件没有新增格式差异。
- **上线**：底稿 `.pod-bleed-base` = 14:11 的线上（= 11-30 13:29 那版），期间线上没变；15:27:04 拷入 12 个文件（先临时名再 `command mv -f`），拷后线上 = `.pod-bleed-wip`。备份 `/work/backups/pod-blanket-skill-20261204-152704-before-bleed.tgz`。`podflow.yaml` 的 `temu.listed.sizes` 加 `bleed_cm: 4`（备份 `podflow.yaml.bak-20261204-bleed`）。人设源文件与已安装的一致，15:27:16 整份重装（旧的 `/work/backups/pod-blanket-SOUL-installed-20261204-152716-bleed.md`）。
- **读回**：doctor 0 错误，「设计出血」一行正常。FLR0381 `--dry-run` 走叠线判档时 mooya 超时（litellm `gpt-5.6-sol-high` 上游 Connection error，mooya 591 秒后判档失败，别的管线步骤同样失败，和这次无关）；改 `--method stretch --dry-run`：四张 1912x2488 / 1991x2452 / 2042x2426 / 1820x2396，四边 92 / 74 / 61 / 46 px，成品 83x108 / 108x133 / 133x158 / 158x208 cm，包 6.9MB。
- **回退**：`bleed_cm` 改成 0 或删掉那行，下一分钟生效（新包回到三张）；或解开上面的备份。
- **待看**：下一款真实新动销的四张图和卡片那行；litellm 上游恢复后叠线判档 + 出血一起走一遍。小尾巴：doctor「规格图案」那行仍写「出 3:4 / 4:5 / 5:6」，下次改这块时顺手改。

## 2026-11-30 12:19 对话框规格图并发收口（`.pod-memguard-wip`，和拆解按内存放行一起上线）

- **起因**（复查 OOM 方案）：对话框一条消息几款时每款起一个 `sizes-chat` 后台，一条 20 款就是 20 个进程约 3.4G，全局也不限个数；是拆解之外第二个能一下把网关容器内存冲高的入口（历史峰值 6 个同时）。
- **改动**：`cli._deliver_sizes` 带 `--detach` 时一条消息只起一个 `sizes-chat`（argv 带全部在底账的货号、不带 `--detach`；subject 一款时是货号、几款时 `首款+N`；每款照旧记 `size_pack_requested`，带同一个 `task_id`）；后台里走 `size_packs.deliver_many`：先等对话框规格图的空位（同时最多 `CHAT_MAX_RUNNING = 3` 个，按拉起先后，每 10 秒看一次、最多等 20 分钟照做），再一款一款做、每款出包前按 `batch.memory_guard.chat_ratio`（80%）看内存（最多等 5 分钟照做），做好一款发一款。满 3 个时回话末尾加「（现在有 N 个规格图在做，排在它们后面，轮到就开始）」。命令行不转后台一次给几款也走 `deliver_many`（不等空位）。去掉旧报错「一次要几款规格图要转后台（--detach）」。
- **没改**：网关（只读输出的 `message`）、人设（「照 `message` 一款一行转告」照旧）、自动出包队列（新动销 / 对账，kind `sizes`）。
- **测试 / 上线**：见 `feature-plans/pod-image-intake/progress.md` 11-30 补强一节；线上读回用两个不在底账的货号走多款路径：回「这几款都做不了规格图」、没起后台。
- **待观察**：下一次有人一条消息要几款时，`bg_tasks` 里只多一条 `sizes-chat`；同时有 4 个以上的人要时第 4 个回话带排队说明。

## 2026-11-30 「对话框喊规格图没用、也不自动出」：网关被 OOM 杀掉 + 妙手停单（规格图本身没坏）

- **对话框没反应**：11-29 20:36 起网关 worker 被容器内存上限 OOM 杀掉（20:31 一次收 26 张图，26 个拆解同时跑），uvicorn `--reload` 不重拉，飞书消息没人收、每分钟巡检也停了。11-30 03:14 重启恢复，03:18 按对话框同样的命令给韦笑发 FLRP0999（`sizes-chat` `sent: true`）。OOM 之前（11-29 16:52–19:01）对话框要的 21 款都做好发出，FLR0296 / FLR0118 是没有图案才被要了两次。防复发见 `feature-plans/pod-image-intake/progress.md` 11-30（拆解排队、podctl 先挨杀、网关看门狗）。
- **不自动出**：自动出包只在「首单从无到有」时触发；妙手 11-22 06:58 起没从 Temu 拉到单（`orders_watch` stalled，mooya `temu_order_lines` 最近 3 天 0 条），11-20 以来记了 208 次手动要规格图（`size_pack_requested`，几乎都是对话框），自动出的极少。`size_packs` 243 ok / 9 没图案、没有积压，对账 0.4 秒、没有缺的。要人在妙手 ERP 点「同步订单」或重授订单授权；单回来后停单提醒补发，对账会补出停单期间首单的包。
- 顺带看到：巡检段（10 分钟一次）重启后每次都超过网关的 30 秒被杀，慢在排在规格图对账后面的 `shelf.sweep`（1092 个任务约 24 秒），规格图对账和每分钟的出包队列不受影响，先记下不动。

## 2026-11-23 改比例改用 mooya「叠线逐档裁切适配」（21:03 引擎 / 21:05 配置 / 21:07 人设；`.pod-cropfit-wip`）

- **起因**：用户要把出单后规格图的生产逻辑升级成 mooya 已写好的「叠线逐档裁切适配」（`backend/services/crop_line_fit.py`，地毯管线贴图在用），只需接进这条链路。用户选「mooya 出接口、逻辑只留一份」+「三张都精确比例」。
- **mooya**（20:21 只热拷 5175，见 mooya `feature-plans/service-api/progress.md`）：新端点 `POST /api/service/v1/crop-line-fit`（scope `crop_fit`），只回决定与每个比例的 plan。
- **这边的改动**（见 README 关键决策 11-23）：
  - `mooya.Client.crop_line_fit`；新表 `size_pack_fits`；
  - `size_packs`：`engine` / `fit_timeout`、`decide_lines` / `check_fit` / `apply_plan` / `fit_reason`、`stored_fit` / `_save_fit` / `_kept_decision`、`METHOD_LABELS`，`_build` 按引擎判定，`make_pack` 对 lines 照 plan 出图，`show` / `status` / dry-run 带 plan；
  - `doctor`「规格图做法」一行；样例 `sizes.engine: p17`、`fit_timeout_seconds: 180`；CLI 帮助；SKILL / usage / guide、人设「规格图案」一段。
- **测试**：`test_size_packs.py` 新 18 个（几何对齐线上真调 mooya 的 plan、`apply_plan` 两端裁法、`check_fit` 12 种坏回包、新动销照 plan 出精确比例 + 卡片 + show / status / 人工指定 / `--force` / 精作款 dry-run、判档失败 / 503 重试后兜底拉伸、出包失败沿用 plan、原图换了重判、改回 p17、坏 plan 不用、等 mooya 时放下连接、引擎配置与 doctor）；conftest 假 mooya `/crop-line-fit`（`crop_fit_reply` 与 mooya 同几何）。副本 SQLite 全量 1036 过（350 / 313 / 97 / 98 / 82 / 96）；Postgres（网关容器，两把锁）size_packs / lookup / pattern_jpg / maintenance_purge / push_group 56 过；24 项变异全抓到（`/work/tmp/cropfit-mutate.py`，第一轮漏的「上下裁两端互换」「缺省引擎」补了用例）；ruff check 干净，新写的行无新增 format 差异（`/work/tmp/cropfit-fmtcheck.py`）；SkillScan 与底稿相同（8 项）；网关人设测试 2 过。
- **上线**：底稿 `.pod-cropfit-base` = 20:25:49 的线上（含 20:11 fairqueue），期间线上没变，21:03:20 直接拷 11 个文件（`/work/tmp/cropfit-deploy.sh`，备份 `/work/backups/pod-blanket-skill-20261123-210319-before-cropfit.tgz`），拷后线上 = 副本；新表由第一个新进程建出。21:05:58 线上 `podflow.yaml` 的 `temu.listed.sizes` 加 `engine: crop_line_fit`（`/work/tmp/cropfit-config.py` 按行改，备份 `podflow.yaml.bak-20261123-cropfit`）。21:07:40 人设整份重装（装前只差这一段，旧的备份 `/work/backups/pod-blanket-SOUL-installed-20261123-210740-cropfit.md`）。
- **读回**：`temu listed sizes` 的 `engine` = crop_line_fit；doctor「规格图做法」ok。线上 dry-run（不写库）：JUHP1446 3:4 取 100 档纯裁，WMT0726（1843×2304）3:4 取 50 档、4:5 不用改，各约 30 秒。真做一款只发给韦笑：JUHP1446 21:08 做好（这次 3:4 取 75 档，比 2 分钟前的 dry-run 浅一档，模型判档有一档左右的波动），`size_pack_fits` 有记录。本地对比图（FLR0381 / JUH0656 旧做法 vs 新做法）在 `/work/tmp/cropfit-svc-5175/compare.jpg`。
- **回退**：`podflow.yaml` 的 `engine` 改回 `p17`（或删掉那两行），下一分钟生效，做好的包不动；mooya 端点不用撤。
- **待手测 / 观察**：下一款真实新动销的卡片「规格图（3:4 / 4:5 / 5:6）：叠线逐档裁切：…」和三张 JPG；抽看带边框的款是不是少裁、满版纹样是不是多裁；`podctl temu listed sizes` 的 `methods` 里 `stretch/fallback` 应该变少（旧做法 134 个包里 18 个是 P17 判不出来兜底的）。


## 2026-11-19 规格图补漏对账 + 对话框一次要几款（`.pod-sizesweep-wip`）

- **现象**：用户说新动销自动出规格图不稳定，有时不自动出，要人在对话框里问。
- **查明**（业务库 / mooya 库 / 日志只读查）：
  - 自动那路没坏：11-12 以来底账里出现首单的 59 款都自动出了规格图、推给了五个人（11-17 重新授权后一拨推了 60 份）；只有 JUH0656 还停在 11-12 留下的 `gave_up`。
  - 慢在订单来源：自动进队全挤在北京时间 00 点多和 07 点多。mooya `temu_order_lines.first_seen_at` 也只有这两个时段（11-17 17 点那批是重新授权后的补拉），妙手一天只从 Temu 拉两批单，白天 7 点后出的单要到第二天 0 点多才进来，晚 9–15 小时。
  - 38 次手动要图（全是王小雪、殷慧敏）：29 次是系统当时还不知道出了单（18 款首单还没进 mooya，11 款 mooya 里至今一条单都没有），9 次是包已经做好推过了。
  - 隐患：`listed_table.pull()` 中途出错会永久漏判新动销；首单进底账已超过 36 小时的不出包；读图 / 传 OSS 连续 3 次失败（约 10 分钟）就停在 `gave_up`。
- **用户定**：不追实时（不接 Temu 官方接口、不加妙手「同步订单」快通道、不做上架就出包），只补漏对账 + 对话框一次要几款。
- **改动**（见 README 关键决策 11-19）：
  - `size_packs.reconcile` / `missing` / `reconcile_since` / `_notify_asked`，`enqueue(keep_decision=)`，`build()` 做完处理补发标记，`run()` 结果带 `notified`，`status` 加 `reconcile_since` / `missing` / `missing_codes`；
  - `db.PgDB.json_text` 认带点的键；`cli._auto_tick` 10 分钟巡检段对账；`temu listed sizes --reconcile [--dry-run]`、一次几款（`_deliver_many`）；`doctor` 加「规格图对账」；
  - 网关 `pod_cards` 认几款（见 `feature-plans/pod-chat-lookup/progress.md` 同日一节）；人设 SOUL「规格图案」「查一款」两段。
- **测试**：`test_size_packs.py` 新 7 个（几款；丢了的新动销连卡片补、首单晚到只出包；已在待推送的只补包；三条重排规则 + 补发；补发失败清掉；since 写法 / doctor / CLI；巡检段挂接），20 个通过。合并副本 SQLite 全量 928、Postgres 相关 7 个文件 67 过；引擎 22 项、网关 5 项变异全抓到，`PgDB.json_text` 改坏在 PG 上抓到；ruff 干净，SkillScan 与底稿相同（8 项）。
- **上线**（详见根目录 `.pod-temu-NOTE.md` 11-19 17:56 一节）：
  - 17:11 `.pod-envretry-wip` 先上线，以线上为底三方合并（0 冲突）；17:56:56 引擎拷入（备份 `/work/backups/pod-blanket-skill-20261119-175649.tgz`），17:58:51 网关（17:59:03 热重载、17:59:11 飞书重连），18:00:06 人设整份重装。
  - `podflow.yaml` 加 `temu.listed.sizes.since: "2026-11-11T08:49:00Z"`（备份 `podflow.yaml.bak-20261119-sizesweep`）。
  - 读回：上线前只读预演只认出 JUH0656；18:04:15 巡检对账，JUH0656 18:05:28 做好（拉伸），首单早过 36 小时、不推；`missing` 0，doctor「规格图对账」ok。
- **待手测**：
  - 单聊发「规格图 A B C」只回一张卡（一款一行），每款做好各发一个压缩包、只有本人收到；夹一个不在底账的货号，其余照做。
  - 下一次真出现「首单进来却没进队」时，10 分钟内对账连新动销卡片补上（`sizes_reconcile` 在巡检输出里）。
  - 向王小雪、殷慧敏说明：白天出的单当晚 0 点后才自动推；急用一次发几款。

## 2026-11-13 JUH0656 新动销卡写「规格图没做成」：复用了回填前的旧失败（15:27 修复上线）

- **现象**：13:57 推出 JUH0656 的新动销，卡片写「规格图没做成：JUH0656 不在已上架的款里」。
- **时间线**（北京时间，业务库 `size_packs` / `events` / `listed_rows` 只读查过）：
  - 11-12 10:52 首单（2店，11-01 在妙手人工上架，当时不在 mooya 底账）。
  - 11-12 12:11:08 有人手动跑 `temu listed sizes JUH0656`（`size_pack_requested`，`by` 为空，看不出是谁）：`_listed_sizes` 没查底账就 `enqueue(force=True)`，`build` 报「不在已上架的款里」；12:11:19 后台 BG35522（kind `sizes`）的 `run()` 把这个 StageError 按 `max_attempts` 记成 `gave_up`（attempts 3）。
  - 11-13 13:56 mooya 回填 42 款，13:57:00 本机镜像到 `listed_rows`（mooya_id 4143）。首单距今约 27 小时，在 36 小时内，当成新动销。
  - `queue_first_sales` 的 `enqueue()` 只建没有的行，旧的 `gave_up` 原样留着；`_pack_waiting` 对终态不等，卡片当场发出、按「已带规格图结果」记完，不再补发。
- **修复**（`.pod-sizeretry-merge`，5 个文件，见 README 关键决策 11-13 与根目录 `.pod-temu-NOTE.md` 同日 15:27 一节）：
  - `enqueue(retry_failed=True)`：新动销进队时 `gave_up` / `none` 重置成 queued，卡片等这一次的结果。
  - `cli._require_listed`：`temu listed sizes <货号>` 先查底账，不在底账报错、不建行、不记事件（对话框那一路本来就查）。
- **验证**：新测试 3 例（gave_up / none 重做后卡片带规格图和压缩包；不在底账的货号 5 种参数都报错且不留记录）；合并副本 SQLite 全量 857 过 + 11 个和底稿相同的旧失败；Postgres 相关 5 个文件 50；3 项变异全抓到；ruff、SkillScan 与线上一致。线上 `temu listed sizes XYZ0001` 报错、没留记录。
- **部署**：15:27:42 拷入（备份 `/work/backups/pod-blanket-skill-20261113-152741.tgz`）；podctl 每分钟新起进程，不用重启网关、不用重装人设。
- **没动的**：JUH0656 那条 `gave_up` 留着，用户自己在 POD 单聊发「规格图 JUH0656」重做（只发给他）。全库非 ok 的只有它和 FLR0132（真没有图案）。

## 当前阶段

2026-11-23 21:05 起线上改比例用 mooya 叠线逐档裁切（`temu.listed.sizes.engine: crop_line_fit`），P17 留作回退；等下一款真实新动销看卡片和 JPG。

### 2026-11-11 首次上线

2026-11-11 16:49 上线（线上和 `.pod-sizes-base2` 0 差异，直接拷；拷后和 `.pod-sizes-wip` 0 差异），17:02 改好 `podflow.yaml`。等第一张真实动销卡和 JPG 回填跑完。底稿：`.pod-sizes-base` = 11-11 15:37 的线上；15:40 storeboard2d 上线、15:50 有人直接改了线上文档后，16:01 重取底稿 `.pod-sizes-base2`，把对方的 9 个文件拷进副本，`config/podflow.example.yaml` 三方合并（0 冲突）。

## 已完成

- 方案和口径和用户确认过，见 README。
- 代码（副本）：新文件 `pattern_jpg.py`、`size_packs.py`、`prompts/P17.md`、`schemas/P17.result.schema.json`；改 `db.py`（`pattern_jpgs` / `size_packs` 两张表）、`listed_table.py`、`feishu_table.py`、`digest.py`、`notify.py`、`cli.py`、`bg.py`、`doctor.py`、`config/podflow.example.yaml`。
- 测试：新 `tests/test_size_packs.py`（8 个）、`tests/test_pattern_jpg.py`（4 个）；`conftest.py` 加假 P17、按接收人记消息、让某人发送失败；`test_brief_notify.py` 跟着改（文件名 .jpg、按人记进度、结果多 `packs`）。
  - Postgres 子集（网关容器，先拿 `/tmp/podflow-pg-tests.lock` 再拿 `/tmp/pod_blanket_test.lock`）：8 个文件 64 个通过。
- 文档：`SKILL.md`、`references/usage.md`、`references/guide.md`（规格图案、下载图案改 JPG、新动销、配置表、排查、命令）；人设 `deploy/fork/agents/pod-blanket/SOUL.md`；`DEPLOYMENT.md`（配置文件、运维表两行、安全清单）。

- 测试结果：SQLite 全量 831；23 项变异全抓到；ruff 干净；SkillScan 和底稿一样（8 项）；网关 SkillScan / fork 渠道 / 人设 303。
- 上线（11-11 16:49）：
  - 备份：`/work/backups/pod-blanket-skill-20261111-164822.tgz`、`/work/backups/postgres/pod_blanket_20261111_164823.dump`、`podflow.yaml.bak-20261111-sizes`、`/work/backups/pod-blanket-SOUL-installed-20261111-sizes.md`；人设整份重装。
  - `podflow.yaml`：`pattern_jpg.enabled: true`、`notify.sales.receivers`（五个 open_id 取自 `uploaders`）、`temu.listed.sizes.enabled: true`；doctor 三行正常（发给五人、JPG、规格图案）。
  - 线上 `--dry-run`：FLR0381、Deer0081 都判拉伸（线框加角花 / 松枝彩球边框），1856×2304 → 1728 / 1843 / 1920 宽，包 4.8MB / 8.7MB。
  - JPG 回填：待转 3,686 张；第一批 400 张 17:03–17:08（约 1.45 张 / 秒，平均 1.9MB），随后表格同步把「选中的款」400 行、「已上架的款」316 行换签 JPG，抽查链接 200、image/jpeg、1856×2304。其余由巡检每 10 分钟拉一批。
  - 两本周表格的「已上架的款」已升到列版本 5（加「规格图案」、重摆视图）；精作款 64 张日表和另一本在有行要改时顺带补列。
- 上线时 15 个 `seed analyze`（S272–S286）占满 `pod_blanket` 的 60 个连接：17:02 巡检拉起的第一个 `patterns jpg` 连不上库退出（下次巡检自动重拉），dry-run 每款要等约 6 分钟。已记进 memory-bank progress「待办 TODO」，待用户定。

## 下一步

- 叠线逐档裁切（11-23）：看下一款真实新动销的卡片与三张 JPG、`methods` 里 `lines/llm` 与 `stretch/fallback` 的比例；判档偏严 / 偏松找 mooya 那边调（逻辑只在 mooya）。
- 盯 JPG 回填跑完（`podctl patterns status` 的 `left` 归零，约一个多小时）。
- 第一款新动销：规格图案包是否在 20 分钟内做好、五个人是否都收到（见「待手测」）。

## 待手测

- 11-13 修复后：下一款「动销前有人要过、当时没做成」的新动销，卡片要等包做好（或 20 分钟）再发、带「规格图案」；JUH0656 用户在单聊重做后 `size_packs` 变 ok。
- 第一张真实动销卡：五个人都收到；卡上有缩略图，「下载图案」「规格图案」「打开表格」都能点；后面跟原图 JPG 和规格图压缩包。
- 请一位同事确认「打开表格」点得开知识库里的周表格（看他有没有知识库权限）。
- 抽几款看 P17 的判定：带边框的是不是都拉伸了、满版纹样是不是裁切了；不对的用 `--method` 改。（11-23 起新包走叠线逐档裁切，这条只对旧包有意义。）
- 11-23 叠线逐档裁切：新动销卡片写「叠线逐档裁切：3:4 左右裁到 N 档…」；带边框 / 主体贴边的款 3:4 少裁或不裁（只拉伸），满版纹样裁到 75–100 档；三张 JPG 比例准（1728×2304 / 1843×2304 / 1856×2227 这类）；单聊「FLR… 重新判一下」走新做法、「别拉伸，裁一下」仍是人工裁切。
