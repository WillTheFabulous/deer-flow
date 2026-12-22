# 进度：POD 地毯（pod-rug）

[Last Updated: 2026-12-22]

## 当前阶段

- **改成一张候选表（12-22 实施中）**：用户 12-22 说地毯和毛毯选款要在同一张表、不同视图（见 README「一张表」）。分支 `feat/merge-rug-into-candidate-table-willthefabulous-20261222`；上线后跑 `table rug-merge` 把 12-19 起建的地毯表迁过去再删。
- 12-19 上线的两张表版本（mooya PR #17、deer-flow PR #3，`rug.since` = 12-19 22:46:20）在线上跑着，到 12-22 17:00 还没有一款地毯选中。

## 已完成

- 2026-12-17 用户定口径（见 README「目标」）。
- 2026-12-18 飞书探针（应用自己的临时多维表格，跑完删表）：三种公式写法（`NOT(ISBLANK())` / `!=""` / 枚举选项）都给出正确店铺键，空选款结果的行为空；v3 画册筛选 `contains` 生效，读回 `intersects`，筛出的行正确。应用没有删整本多维表格的权限（要 `drive:drive`），程序自己空间里留了一本空的「POD 公式探针（可删）」。
- 2026-12-18 用户定：扩图摆法 fit（mooya test-run `20261218-rug-outpaint-probe` 两种摆法留白合规都是 7/8）；前缀 DTA…DTF；2–6 店借 1 店地毯样板（mooya `shop_entry_from`）、申报价与发货天数同 1 店。
- 2026-12-18 核心（`7a4faddd`）：新表、店铺品类、`rug.py`、裂变侧排除地毯素材。
- 2026-12-18 三路并行落码：地毯候选表与地毯选款（`rug_tables.py` 等，新测试 10 条）、扩图后台与地毯款落地（`rug_canvas.py` 等，15 条）、下游（「选中的款」「已上架的款」品类、规格图 / 定制兜底、查款、仪表盘、称呼，17 条）；网关「加地毯表」与毛毯 / 地毯两个选款表链接。
- 2026-12-18 合并时定 / 改（README 已同步）：扩图端点回 502 + JSON 错误记次数（网关层 502 仍不记）；去掉没有调用方的 `rug_canvas.dismiss` 与「已清出」结论；交付包带地毯款（以合并后的 `scenes.approved_assets` 为准，下游那一路在隔离副本里看不到这处改动）；「已上架的款」人改地毯标题改用 `title_sync.save_human_title`；对话里要地毯货号的规格图当场拒（`cli._require_listed`）；`listing` / `ui.originals` / 套图压缩包设计图名改用 `labels.asset`（带「（地毯）」）。
- 2026-12-18 验证：
  - SQLite 全量：4 路并行，338 + 286 + 299 + 297 = **1220 passed**，退出码都是 0（约 34 分钟）。
  - Postgres 模式（`pod_blanket_test`；网关镜像一次性容器，代码只读挂载、借网关网络、`flock` 防并发、连接串不是测试库就不跑）：3 个地毯测试文件 + `test_maintenance_purge` / `test_job_redo` / `test_tasks` / `test_shelf` / `test_dashboard` / `test_feishu_table` / `test_store_boards` / `test_scenes`，**168 passed**（42 分 47 秒）。
  - 网关 `backend/tests/test_channels_fork_pod.py`：**162 passed**（新加 `test_rug_add_*` 与两段链接断言；宿主机 venv 的 langgraph 太旧，用网关镜像起一次性容器、网关 venv 只读挂载、断网跑）。
  - ruff：全部改过的 Python 文件 `All checks passed!`；`pod_cards.py` 与网关测试 `ruff format --check` 干净。
- 2026-12-19 上线（用户选「现在按顺序全上」、跳过 5174 冒烟）：
  - mooya：PR #17 squash 合并 `675a5eb`；22:15–22:27 `deploy.sh internal hot` 11 个文件，冒烟过；生产库 `ai_temu_deerflow` 新建 `s1rug`–`s6rug`（box）。见 mooya `memory-bank/domains/service-api/deploy-log.md`。
  - **顺序改了一处**：原计划先改线上配置再合 PR，实施时发现旧代码不认识店铺的 `category`，会把地毯店当毛毯店往所有毛毯候选表里加列，所以先合 PR #3（`05606f33`）、22:30 主目录 `git pull --ff-only`，再改配置。
  - 22:31 网关热重载正常；22:3x 第一条 podctl 建好新表；`podflow.yaml` 加 6 家地毯店、`preset_rug`，22:42 打开 `rug.enabled`、6 家进 `temu.auto.stores`、`day_blocks: 220`；人设 22:58 整份重装（`test_fork_personas.py` 2 过）。
  - 读回：`doctor` 90 项 0 错误（9 个 warn 是老的），地毯 9 项全 ok（含 mooya 店铺行两边一致）；`rug status` enabled / ready；`table status` 的 `candidates.rug` 没有错误。备份与回退见 `.pod-temu-NOTE.md` 12-19 一节。
- 2026-12-21 用户报「12-21 上传的图没有地毯表」：
  - 现场：11:43–11:49 传的 38 个任务都记成了要地毯表，但只有 4 个建出了表；12 个毛毯表已有、地毯表没建，22 个毛毯表本身还没出来。11:44 那一轮在 12:37 建了 4 张；13:02 那一轮在 14:40 补上了其余已有毛毯表的。
  - 根因：表格同步（一轮 50–80 分钟）里地毯那一步只做一遍，排在 `_add_rows` 之后；新任务的毛毯表多在后面的预留行那一步（`_sync_slot_rows`）才建，地毯表就要等下一轮。三路的测试都没走到这条路：测试配置缺省关着 `table.reserve_rows`，线上没写、缺省开着。
  - 修：`candidates._sync_locked` 在预留行那一步建了毛毯表、又有能建的地毯表（`rug_tables.creates_due`）时，同一轮再做一遍 `rug_tables.sync` 和 `_sync_names`；回归测试 `test_task_with_only_reserved_rows_gets_its_rug_table_in_the_same_sync`（打开 `table.reserve_rows`，改之前失败）。
  - 另起 `feature-plans/pod-table-sync-perf/` 排查一轮为什么要 50–80 分钟。
  - 17:22 上线（用户确认）：PR #5 合并 `dabb9f97`（连带 #4），主目录 `git pull --ff-only`；只改 `skills/`，网关不重载。备份与回退见 `.pod-temu-NOTE.md` 12-21 一节。

- 2026-12-22 用户：「地毯表有一部分弄错了，我其实是想同一张图的地毯和毛毯选款在同一个表里面的但不同视图」。只读查线上：87 个任务要地毯、82 张地毯表、3092 行，`rug_items` 为空（没有地毯选中、扩图、货号、上架）；S2019–S2021 三张地毯表上 37 个勾（5店 19、2店 18）13:36–13:38 勾的，卡在 `table ticks` 里没处理（另修，`feature-plans/pod-table-sync-perf` 的 D2，PR #9 17:26 上线后开始处理）。用户定：旧表迁过去再删；表顶两行「毛毯选款完成」「地毯选款完成」各定各的。README、`test-cases.md` 已按一张表改。
- 2026-12-22 飞书探针（`/work/tmp/rug-merge-probe/`，应用自己的临时表格；公式用线上代码的 `views.key_formula` / `pick_formula` 生成）：同一张表两组勾、两个状态列，「店铺键」只看毛毯店 + 「地毯已选」、「地毯店铺键」只看地毯店 + 「毛毯已选」、「地毯算已选」都对，表顶行和套图行勾了店也是空的（`test-cases.md` P1）；「1店已选」「2店已选」「1店地毯已选」「2店地毯已选」各按自己的店铺键「包含」筛对，「地毯待选」（v1 单选是待选）、「地毯已选中」（v3 公式是「是」）对（P2）；一张表 20 个视图建得出、读得回（P3）。临时表删了；那本表格删不掉（要 `drive:drive` 或 `space:document:delete`），应用空间里又多一本空的「POD 公式探针（可删）」。

## 下一步

0. ~~12-21 的修复（地毯表同一轮建出）已上线：看下一轮新任务的毛毯表、地毯表建表时间在同一轮。~~ 12-21 夜里线上确认：22:04 那一轮 S2003–S2010 的毛毯表在本轮末尾预留行那一步建出（22:48–22:49），地毯表 22:50–22:51 跟着建好；22:54 那一轮 S2009、S2011–S2021 同样同一轮建出，晚 2–8 分钟。新代码各轮 18 个任务都这样，积压 0。
1. 一张表：真飞书探针（同表两组勾的公式、两套画册的「包含」筛选、视图数）→ 实现 → 测试 → PR → 用户确认后上线 → `table rug-merge` 预览报用户 → 确认后 `--apply` → 抽一个任务核对（`test-cases.md` M6 / M7）。
2. 等第一款地毯：勾地毯店后看扩图、地毯款、地毯套图、box 进采集箱。
3. 每家地毯店各核对一款后，mooya 那边把这家店改 `publish=auto`（生产库，先问人）。

## 阻塞项

- 无；等用户勾第一款地毯。

## 待手测

- 新任务一张表：地毯那套画册齐、两套「N店已选」带另一品类的标签；勾地毯店 5 分钟后扩图 → 地毯款进「选中的款」（品类列、「地毯」视图）→ 地毯套图 → 1 店 box 进采集箱核对（地毯标题规则、样板商品资料、店铺入口是本店的）。
- 老任务「加地毯列」按钮 / `table rug-add`；「▶ 地毯选款完成」；取消地毯店勾的三种情况（犹豫期里、去掉一家、一家不剩）；扩图在途挡归档、调出。
- 地毯那套画册的封面效果（新建的画册是「填满」，要「适应」的话人在模板里设一次）。
- 对话里「规格图 DTA0001」当场回不支持；新动销卡片写「地毯规格图暂不支持」；定制遇到地毯货号回提示。
- 仪表盘「地毯选中」「地毯自动化上架」两列；「已上架的款」品类列；交付包里地毯款的文件夹带「（地毯）」。
