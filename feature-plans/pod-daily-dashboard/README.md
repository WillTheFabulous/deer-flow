# POD 每日仪表盘（pod-daily-dashboard）

[Last Updated: 2026-11-10]

## 目标

- 每天一个仪表盘，用统计图归纳当天的上款 / 上架情况：整体、按店铺、按人员（11-03 用户定按上传人；11-06 改成扔图 / 裂变按上传人、选中 / 套图 / 上架按勾的人）。
- 2026-11-03 第一版是周表格每天文件夹里的一张数据表「11-03 看板」；11-04 用户要「各种统计图和图示」，改成飞书多维表格原生仪表盘（18:02 是知识库根目录单独一本）；11-04 晚上用户要放进每天的文件夹；11-05 用户要改口径与布局（上传人显示姓名、选中按打勾、最前面四家店选中、裂变出图 / 套图生成 / 自动化上架 / 精作上架分开）；11-06 曾把选中、套图、上架算回选款那天（刘鸿宇 11-05「自动化上架 236」其实是 11-04 选的 219 款当天上架）。11-07 改成：不管哪天选，一张图的选中、没选、裂变、套图、自动化上架都算回它上传的那一天，之后再选也改那一天。**11-09 用户要回到 11-06 那版**（按天总结实际的选款工作量）：选中按勾的那天、没选按点「选款完成」那天，套图和自动化上架记回选中那天，裂变按发生那天；候选表、「选中的款」在周表格里仍按上传日放。

## 结构（2026-11-04 晚起）

- 仪表盘放在每周选款表里那天的文件夹（「11-04 周三」，和候选表、「选中的款」在一起）：建在那本周表格里，再 `POST /base/v3/bases/:app/blocks/:dashboard_id/move {"parent_id"}` 挪进那天的文件夹（`books.ensure_day` 给文件夹；还没有时要建，拿选款表同步的租约，拿不到 5 分钟后再来）。
- 图表只读同一本里的表，所以每本周表格根目录「仪表盘数据」文件夹里各有两张表（meta `dashboard.books` 记各本的表 id）：
  - 一本里放 `window(周)` = 这一周 + 之前 13 天；一天的数写进 `books_of(天)` = 它那一周 + 窗口盖到它、已建好两张表的后几周；新一周第一次建两张表时把窗口里记过的日子回填（`_backfill`，快照用记下的）。
  - 行号按周表格记（`dashboard_records`：book_id × day × dim × key → record_id / written_hash）；`dashboard_rows` 只记每天每行的值。
  - 建两张表时顺手删掉整本复制带过来的空「Dashboard」（模板表格里的由 `migrate` 删，以后复制的就不带）。
- 每本两张表：
  - 「看板数据」宽表：一行 = 一天 × 一个对象（整体、每家店、每个人员——上传人和勾的人在同一维；没认出的合成「未认出的人」，全 0 的人员不列）。列：名称（主键）、日期（本地零点）、维度、25 个指标、更新时间、已定稿、说明、排序（藏）。视图 全部 / 整体 / 按店铺 / 按人员，按日期倒序、同一天按排序。
  - 「看板构成」长表：一行 = 一天 × 图组 × 项目，给饼图 / 环形图按「项目」分组用，从整体那一行换算（方向构成、选款结果、上架流水线、套图）；行键是「图组/指标键」。
  - 列改版本（`FIELDS_VERSION`，现在 5）：`upgrade_week_tables` 按 `RENAMED_FIELDS` 原地改名（PUT 字段，行号和格子里的数不变；版本 1–4 的旧列名都直接改到最新，`RENAMED_STEPS` = V2 → V3 → V4 → V5 依次过，版本 5 把 V4 的「（按上传日）」改回「（按选中日）」，和版本 3 同名）、维度单选的选项按 `RENAMED_DIMS` 带着选项 id 原地改名（「上传人」→「人员」，格子跟着变）、补缺的列、删 `DROPPED_FIELDS`（「勾店铺」），视图按 `RENAMED_VIEWS` 原地改名（「按上传人」→「按人员」）并重设，这本的 `written_hash` 清空让行全部重写。库里 `dashboard_rows` / `dashboard_records` 的 dim 由 `_rename_dims` 原地改（sync / rebuild / show 前都跑一次），飞书行号接着用。
- 每天一个「11-04 仪表盘」（Base v3 `POST /base/v3/bases/:app/dashboards`），组件按 `blocks(ctx)`（`BLOCKS_VERSION` 5；四家店 37 个，`.../dashboards/:id/blocks` 串行建、`position` 写死 12 列栅格）：
  - 说明一行；**最前面各店选中**：每家店一张「N店选中」（按 维度 = 店铺、名称 = 店铺列名筛）+「今天选中（款，交去做套图）」合计 + 各店今天选中柱状图 + 各店选中占比环形图；
  - **裂变出图**一段（说明一行；上传参考图 / 裂变方向 / 裂变出图 / 待选 / 裂变出图中的方向 / 裂变待出图；「各人今天（扔图 / 裂变出图按上传人，选中 / 上架按勾的人）」条形图、裂变方向构成、选款结果饼图）；
  - **套图生成**一段（说明一行写明完成 / 失败按选中日；生成完成（按选中日）/ 生成中 / 失败（按选中日）/ 等人工 + 环形图）；
  - **上架**一段（说明一行写明自动化按选中日 vs 精作按上架日；自动化上架（按选中日）/ 精作上架 / 本周两路 / 自动化待上架 / 要人看；各店今天、本周、累计上架柱状图（两路两根）、自动化上架流水线）；
  - 近 14 天裂变出图与方向、选中与上架两张折线。快照指标卡名字带「（现在）」。
  - 旧版组件的仪表盘（`info.blocks_version` 小）：刷新到那天或 `migrate` 时删掉重建；删不掉先不建（免得两个），读不到了（人删了）就直接建。
- 组件的 `data_config` 用表名 / 列名，筛选写死那一天：`["ExactDate", 本地零点毫秒]`（飞书只有具体日期，`is` / `isGreater` / `isLess`，没有「今天」）。

## 指标口径（`dashboard.METRICS`，「看板数据」列说明里写着）

- 日界线 Asia/Shanghai。2026-11-09 起回到 11-06 的口径（11-07～11-09 曾全部归上传日）。人员按勾的人 / 上传人（`_Picks` 一次读完 `store_listings`）。
- **按发生那天、算给上传人**（`seed_uploaders`）：上传参考图（`seeds.created_at`）、裂变方向（`variants.created_at`，其中小变化 / 大变化 / 二次大变化）、裂变出图（`assets.created_at`，张，不含没出成）、裂变没出成的方向（`jobs.updated_at`）。
- **按选中那天、算给勾的人**（`store_listings.chosen_by` 的 `feishu:ou_…`；程序代勾的 `cursor-agent:…`、应用机器人自己（`feishu.bot_open_id`，2026-11-10 起排除）算「未认出的人」）：
  - **选中**：没取消的勾（过了 5 分钟犹豫期才有行）。`chosen_at` 2026-11-10 起是人勾的那一刻（犹豫期到点取 `store_tick_pending.first_seen_at`，巡检补的取记录最后修改时间），之前是定下来的时刻（晚约 5 分钟）。整体 / 人员按款去重，算在这一款最早选中那天和那个勾的人；店铺行 = 这一天勾了这家店的款。聊天卡片里选中、没勾店铺的不算。
  - **套图生成完成 / 失败（按选中日）**（款）：记回这一款首次选中那天；有一套 done / partial 就是完成，没出完且最后一套 failed、也没在重出的算失败。没有选中记录的老套图按出完那天、算给上传人。
  - **自动化上架（按选中日）**（款 × 店）：没取消、有 `listed_at` 的行记回这一行的选中日；本周 / 累计 = 这一周（或到这一天为止）选中的款里已经上架的（只整体 / 店铺）。
- **没选**（张）：点「选款完成」那天（`reviews.decided_at`），算给点的人。
- **按上架那天**：精作上架、本周 / 累计精作上架。
- 快照：刷新那一刻的值（出图中、待出图、待选算给上传人；套图生成中 / 等人工、自动化待上架 / 上架中 / 要人看算给勾的人），第二天 09:00 定稿时停住，整体那一行的值里记 `_snapshot_at`（说明照它写）。
- 定稿后仍回头：`_due_follow` 按 `_activity_by_day`——每款的选中日（它各店那一行定下来的每一天）上，最近的勾、写进来（`created_at`，勾的时刻早于写进来的时刻）、取消（cancelled 行的 `updated_at`）、上架、套图开始 / 出完的时刻；没有选中记录的老套图按出完那天——晚于那天上次刷新就重算（`snapshot=False`，快照不动、定稿时间不变），不限天数。按发生那天算的列过了那天就不会再变，不用回头。已定稿的日子 `always=None`，数没变就不调飞书。
- 候选表、「选中的款」在周表格里照旧按参考图上传那天放（`books.place`），和仪表盘口径无关。

## 关键决策

- 2026-11-03 用户定：放飞书多维表格；人员维度按上传人；上线时先不回填老任务的上传人。
- 2026-11-04 用户定：改成统计图；以后不再建每天的看板表，已建的两张和「看板模板」删掉（18:02 上线时已删）。
- 2026-11-04 晚用户定：仪表盘放进每周选款表那天的文件夹（不是单独一本）；数表每本周表格各一份，近 14 天趋势跨周靠把前几天也写进去；单独那本「POD 每日仪表盘」由 `dashboard migrate` 搬完删掉（删不了就删它的仪表盘、记在 meta 上报出来）。线上实测飞书没公开删知识库节点的接口（回 131005），那本要人删；人删掉后再跑 `migrate`（`get_node` 回 131005 就认作没了）清掉记录。
- 还在单独那本里的日子（上线后、`migrate` 前）刷新时只写数、不动仪表盘（别的本里的仪表盘挪不进这本的文件夹）。
- 只写变了的行（`dashboard_records.written_hash`，按周表格分；dim「构成」进「看板构成」），当天和没定稿的前一天整体一行每次都写；人删的行重建。
- 仪表盘组件每建一个记一次（`dashboard_days.info.blocks`），断了接着建、不重复；没开仪表盘权限时数照写、错误记在那一天上（`error`，不推迟下一次刷新）。
- 刷新：每分钟的 `tick --auto` 看 `dashboard.kick`，今天、3 天内没定稿的、以及那天选的款又有新动作的日子，上次刷新已过 `dashboard.refresh_minutes`（5）才后台跑 `dashboard sync`。第二天本地 09:00 打已定稿；已定稿的日子有新动作只重算按选中日的列（快照不动），不改定稿时间。
- 依赖每周选款表：开关是 `dashboard.enabled` 且 `table.weekly`（含 `table.enabled`、`table.wiki_space_id`）。
- 2026-11-05 用户定：上传人要显示姓名（通讯录权限改开 `contact:user.base:readonly`，另支持 `table.uploader_names` 手填兜底）；选中就用候选表的勾（过了犹豫期），整体按款算；最前面四家店的选中（数字 + 图）；裂变出图 / 套图生成、自动化上架 / 精作上架分开叫。
- 2026-11-06 用户定（11-07 被下面一条取代）：选中按选款那天算。人员一行里扔图 / 裂变 / 待选算给上传人，选中 / 套图 / 上架算给勾的人；精作上架按上架那天。
- 2026-11-07 用户定（11-09 被下面一条取代）：一张参考图无论什么时候被选，计数都归它被上传的那一天；几天后再选，上传日的仪表盘跟着改。裂变、套图、自动化上架同样归上传日。人员算法不动。精作上架仍按上架日。
- 2026-11-09 用户定：选款的计数回到「哪天选的算哪天」，好按天总结当天实际的选款工作量；整体回到 11-06 那版（没选按点「选款完成」那天，套图和自动化上架记回选中那天，裂变按发生那天）。选中的款在文档上的归属不变（候选表、「选中的款」仍在上传那天的文件夹）。定稿后回头重算沿用 11-07 的「按动静、不限天数」，不再用 `cohort_days`。11-03～11-08 的「现在」列已被 11-07 那版按上传日重算过，回不去，保留。
- 2026-11-10（用户反馈选中数稍微不准，核查后定）：仪表盘图表照库里的数写，错在上游的选中记录被程序自己的写入误改。①应用机器人自己（`ou_e3b4…dcdc`，之前的「飞书用户 …dcdc」）不算人：事件操作人是它的整批不处理，回读时最后修改人是它的按程序算，仪表盘人员里排除；②换店不撤回；③选中时刻记勾的那一刻（23:55 以后勾的不再算到第二天）。被误改的 11 款用户选「按当初的勾恢复成选中」（`review restore`，套图重出），不按飞书当时的样子算没选中；定稿快照里记在机器人名下的值挪给真正勾的人。
- 上传人回填：`seed uploaders backfill` / `seed uploader`，记 `source=backfill`。2026-11-05 用户要老任务的候选表也按人放，已跑：68 个任务补上（盘帅 46、王小雪 9、韦笑 7、刘鸿宇 6，S01 对不上），候选表挪进各人的文件夹（见 `pod-weekly-books`）；仪表盘 11-03～11-05 重算后上传人多了盘帅、韦笑。

## 代码

- `podflow/dashboard.py`：`metrics`（`_Picks` / `_program`（机器人 open_id，只看已记下的）/ `_person` / `_listings` / `_scene_sets` / `_snapshot`）、`data_field_specs` / `mix_field_specs`、`week_tables` / `ensure_week_tables` / `window` / `books_of` / `drop_blank_dashboards`、`upgrade_fields` / `_rename_options` / `upgrade_week_tables`（`RENAMED_FIELDS` / `RENAMED_DIMS` / `RENAMED_VIEWS` / `DROPPED_FIELDS`）、`_rename_dims`、`mix_rows`、`blocks(ctx)`（`Block` 规格）、`_stale_info` / `_drop_stale`、`ensure_day_dashboard`、`sync_day` / `run`（`_due_past` / `_due_cohort`）/ `rebuild` / `migrate`、`_overall_note`、`show` / `status` / `doctor_checks` / `kick` / `has_work`。
- `books.py`：每天看板表那套已删干净。
- `uploaders.py`：`backfill`、`assign`、`expand_seed_ids`、`users_dir`；`open_id_of` 忽略补登记；`manual_name`（`table.uploader_names`）优先于通讯录，`CONTACT_SCOPE = contact:user.base:readonly`，回了用户没姓名报 `NoName`。
- `db.py`：`dashboard_days`（app_token / table_id = 那天的周表格和仪表盘 id）/ `dashboard_rows`（每天每行的值）/ `dashboard_records`（各本周表格的行号）。
- `cli.py`：`dashboard sync|rebuild|show|status|migrate`、`seed uploader`、`seed uploaders status|backfill`；`digest` 状态总结「今日仪表盘」按钮；`doctor._dashboard_checks`（缺 scope 照实说、单独那本没删掉提醒）。
- 配置：`dashboard.enabled`、`dashboard.refresh_minutes`、`table.uploader_users`、`table.uploader_names`；应用权限 `base:dashboard:read / create / update / delete`、`contact:user.base:readonly`。
- 选中记录的来源（2026-11-10）：`feishu.bot_open_id` / `Client.program_ids`（机器人 open_id，`GET /bot/v3/info` 记进 meta `feishu.bot`）、`candidate_stores.apply_ticks` / `_unticks(keep=)` / `_mirrored` / `_approved` / `restore`（`review restore`）、`stores.choose(at=)` / `chosen_moment`、`review.reinstate`。
- 测试：`tests/test_dashboard.py`（21 个，含按上传日 / 勾的人、套图归属、定稿后回头重算、机器人不算人、写进来晚于刷新也回头、版本 1 / 2 的列与维度 / 视图原地升级；`tests/test_store_boards.py` 的换店 / 机器人事件 / 镜像勾 / `review restore`，`tests/test_auto_listing.py` 的选中时刻；假飞书 `_dashboards` / `_block_problem` 照官方 data_config 规则校验，支持仪表盘挪文件夹、整本复制带仪表盘、删知识库节点，单选选项带 id 改名时格子跟着变）、`tests/test_uploader_backfill.py`（2 个）、`tests/test_uploader_folders.py`（通讯录回了用户没姓名 → 手填）。
