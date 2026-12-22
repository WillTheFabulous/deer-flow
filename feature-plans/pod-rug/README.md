# POD 地毯：毛毯 / 地毯同一张候选表选款 + 地毯扩图、套图、全自动上架（pod-rug）

[Last Updated: 2026-12-22 · 改成一张候选表（实施中）]

mooya 侧配套：mooya 仓库 `feature-plans/deerflow-rug/`（`/outpaint` 扩图端点、`pod_rug` 预设、`ai_temu_deerflow` 地毯店铺行）。

## 目标（2026-12-17 用户定；2026-12-22 改成一张表）

- 同一张裂变图案既能上毛毯、也能上地毯。**每个任务一张候选表**（12-22 用户改：12-19 上线的是「… 毛毯候选」「… 地毯候选」两张表），同一行上有毛毯店、地毯店两组勾；毛毯一套视图、地毯一套视图，各自勾 1–6 店、各自「选款完成」（表顶「▶ 毛毯选款完成」「▶ 地毯选款完成」两行），两边结论互不影响。
- 两套「N店已选」画册都显示「本品类 N店勾着，或另一品类已选 N店」的款；卡片上另一品类的已选店铺是程序写的只读标签。
- 勾地毯店 → 5 分钟犹豫期 → 地毯选中 → mooya `/outpaint` 把 4:5 图案保守扩图成 2:3 → 地毯套图（`pod_rug`）→ 领地毯货号 → mooya 按地毯样板 / 地毯标题规则上架。
- 只给开关打开后新上传的任务自动加地毯列；老任务按需「加地毯列」（工作台任务列表按钮 / `podctl table rug-add --seed S…`）。
- 每天「选中的款」毛毯、地毯同一张表，一款一个品类一行，加「品类」列和「毛毯」「地毯」视图。

## 关键决策

| 主题 | 决策 | 原因 |
| --- | --- | --- |
| 地毯款是什么 | **扩图出来的 2:3 画布单独建一张素材**（新 `IMG` 编号，`assets.status = 'rug'`，`slot_id = rug@<原图编号>`，不设 `parent_asset_id`）；领号、套图、上架、暂停、标题、「选中的款」那一行、下载图案都挂在这张素材上 | 下游（货号、套图「最近一套」、上架、标题、暂停、「选中的款」、交付包、查款、已上架的款）本来就按「一张素材」记，地毯款成了独立素材就自然分开，不用给十几张按素材一行的表加品类；裂变侧的查询都按状态筛（`qc_pass` / `preview_ready` / `archived` …），`rug` 状态天然不进去 |
| `parent_asset_id` | 地毯素材不设 | 这一列是修图版本链（`digest` / `notify` 按它找「最新修好的那一版」），设了会把原图当成被替换 |
| 地毯选款结论 | 记在 `rug_items`（按原图一行）：待选 / 选中 / 没选中、没选原因、扩图状态、地毯素材编号；**不写** `reviews` / `assets.human_decision` | 毛毯结论原样不动；「地毯选款完成」只改地毯这一份 |
| 一张表（12-22） | 地毯不另建表：要地毯的任务在它的候选表上加地毯的列、地毯的视图和「▶ 地毯选款完成」一行。`rug_tables.table_id` 记的就是这张候选表（合表后等于 `candidate_tables.table_id`），地毯的行就是候选表上同一款那一行（`rug_rows.record_id` 同 `candidate_rows`，只记在库里） | 用户 12-22 定：同一张图的毛毯、地毯选款在同一张表、不同视图；一个任务只占一张表，建表、挪表、改表名都只有一份 |
| 地毯的列 | 地毯店的勾（列名「1店 地毯」…，`stores.column_stores(ctx, 地毯)`）、「地毯结果」（单选，选项同「选款结果」）、「地毯货号」、「毛毯已选」（程序写的标签），隐藏公式「地毯算已选」「地毯店铺键」；毛毯这边原有「地毯已选」「店铺键」。两个品类的店铺列名要互不相同（`doctor` 查） | 同一行上两组勾；状态、货号各写各的列，互不覆盖 |
| 视图 | 毛毯这套照旧（表格「全部」，画册「全部画册」「已选中」「待选」「1–6店已选」），藏起地毯的列；地毯这套是画册「地毯待选」（地毯结果 = 待选）、「地毯已选中」（地毯算已选 = 是）、「1–6店地毯已选」（地毯店铺键包含 N店），都按「排序」排，只露地毯的列，「选中」藏起来；视图 id 记在 meta `rug.tables` 的 `views` | 同一张表两套视图；店铺画册名「3店已选」是两个品类共用的店名，地毯这套加「地毯」区分 |
| 「N店已选」 | 毛毯画册筛「店铺键 包含 N店」（毛毯店的勾 + 「地毯已选」），地毯画册筛「地毯店铺键 包含 N店」（地毯店的勾 + 「毛毯已选」）；两个标签由程序写（`rug.rug_labels` / `rug.blanket_labels`，变了才写，`category_mirrors` 按行记两列的值） | 飞书筛选只能全「且」、不支持条件组（800010535）；12-18 探针实测公式 `CONCATENATE(IF(AND(NOT(ISBLANK(选款结果)),N店),"N店 ",""),…,标签列)` 对候选行给出店铺键、套图行 / 表顶行为空，v3 筛选 `contains` 生效（读回来是 `intersects`），勾上立刻出现 |
| 地毯列升级范围 | 只给要地毯的任务的候选表加（meta `rug.mirror` 版本 2 记已升级的表）；开着地毯时根目录和本周及以后各本周表格的「候选表模板」也加（新任务复制就带，复制件只要把公式里的表 id 改成自己的）；没有地毯的老任务的候选表一格不改，`candidates.VIEWS_VERSION` 不动 | 不批量改几千张老表 |
| 什么时候加 | 候选表建好、默认视图跟上、任务归到某一天以后，同一轮表格同步里加：每轮在补新行之后做一遍；预留行那一步（新任务的候选表多在这里建）又建了表时，同一轮再做一遍 | 一轮表格同步几十分钟；只做一遍时，预留行那一步建的表要等下一轮才有地毯列（12-21 修过同样的问题） |
| 「选款完成」 | 表顶两行：「▶ 毛毯选款完成」（原来的按钮行，有地毯列的表上改这个名字）和「▶ 地毯选款完成」（`candidate_actions` 的 `rug_accept`，「排序」25，紧跟毛毯那一行），都在表格「全部」里；**这一行上勾任意一个勾选框都算**（「全部」里地毯的列藏着，人勾的可能是毛毯店的列）。地毯那一行当场做完（只读这张表、改 `rug_items`，不转后台、不拿表格同步的租约）：勾了地毯店的定为地毯选中，进表满 `FRESH_MINUTES` 分钟没勾地毯店的算地毯没选中；毛毯结论不动。原来地毯表那行「【原图】」去掉（候选表已经有一行） | 各定各的（用户 12-22 定）；按钮行只在「全部」里是毛毯这边原来就有的做法 |
| 勾店分流 | 记录变更事件按改的列分：毛毯店的勾走 `candidate_stores`（不变），地毯店的勾走 `rug_tables`；按钮行按 `candidate_actions.kind` 分。地毯的犹豫期记在新表 `rug_tick_pending`（列同 `store_tick_pending`），到点由同一个 `table ticks` 后台处理 | `store_tick_pending` 主键是（表, 行），同一行上毛毯、地毯两种勾会撞 |
| 「选中」列 | 只给毛毯用（有店铺列时藏起来，同以前）。地毯只看地毯店的勾：地毯店一家不剩就是地毯没选中；地毯没选中只取消地毯店的勾，「选中」和毛毯店的勾不动；毛毯没选中也只取消「选中」、毛毯店的勾和「2D 标签」 | 一行上两个品类各管各的勾 |
| 表名 | 一律「{前缀}S01 名字 候选」，不再有「毛毯候选」「地毯候选」后缀；前缀照毛毯（出图进度、毛毯已选张数） | 一个任务一张表 |
| 「加地毯列」 | `podctl table rug-add` / 工作台按钮只记下要地毯、拉起表格同步去加；候选表在 10-25 前旧表格里的任务报错。工作台的地毯链接打开这张表的「地毯待选」 | 地毯列只加在每周选款表里的候选表上（模板和公式都按周表格来） |
| 旧地毯表迁移 | 12-19 起建的 82 张「… 地毯候选」：`podctl table rug-merge` 缺省只看、`--apply` 才做：给候选表加地毯的列和视图，把旧表上地毯店的勾按款写到候选表同一行，犹豫期里的勾搬进 `rug_tick_pending`（勾的时刻、到点时刻、勾的人照原样），旧表整张记录备份成 JSON 后删掉旧表；`rug_tables.table_id` 改成候选表，`rug_rows` 重新对到候选表的行，清掉旧表的 `rug_codes` / `category_mirrors` / 表顶两行。合表之前旧地毯表上的事件先不处理（迁移时照旧表的现状把勾搬过来） | 用户 12-22 选「迁过去再删」；旧表上还没有任何地毯结论 |
| 扩图 | mooya `POST /api/service/v1/outpaint`（`aspect=2:3`、`rules=rug`、摆法 `rug.outpaint.placement`）；deer-flow 只交图、收 PNG、建素材 | 生图链路、缓存、记账都在 mooya（同规格图案包）；deer-flow 生图只有一个全局 4:5 画幅 |
| 扩图后台 | 新后台 `podctl rug canvases`（租约 `rug_canvases`，并发 `rug.outpaint.max_in_flight`），出错分类同套图：401 / 403 全局退避 30 分钟；连不上、5xx、429、超时只结束这一轮、不记次数，这一张隔 10 分钟再领；其余 4xx、扩图端点自己判的「扩图没成」（502 + JSON `error`）、回图打不开或比例不对记一次，满 `max_attempts` 记没扩成，进「POD 待办」的「上架要你看」（不记次数的排满 `temu.alert_stuck_hours` 也进）；`--retry` 清零重扩 | 扩图一次几十秒到几分钟，不能卡住套图进程；502 若当暂时性，一张一直扩不成的图会一直重试、一直花钱（2026-12-18 合并时定）。网关层 502（mooya 没起来，回的不是 JSON）仍当暂时性 |
| 店铺 | `temu.stores` 每项加 `category`（缺省 `blanket`），地毯店 `s1rug`…`s6rug`（label「N店」、店名「地毯」，列名「1店 地毯」…，前缀 `DTA`…`DTF`，2026-12-18 用户定）。mooya 那边 2–6 店不另建地毯样板：借 1 店地毯样板（`3526944751`）的商品资料，预发布店铺那一条取本店毛毯样板（店铺规则 `shop_entry_from`），申报价、发货天数同 1 店（用户定） | 两个品类的店都叫「1店」，列名靠店名区分 |
| 交付包 | 地毯款和原图同一个批次，进同一个批次交付包（文件夹名带「（地毯）」）；下载确认同毛毯 | 下游按选中的款走（`scenes.approved_assets` 带地毯款） |
| 「选中的款」「已上架的款」 | 「选中的款」加单选列「品类」和「毛毯」「地毯」两个视图，挂在 `rug.enabled` 后面（`SELECTED_VIEWS_VERSION` 3；补列时旧行一次补「毛毯」）。「已上架的款」加「品类」列（`listed_table.category_of`：先认本机店铺 key / 列名，再看 mooya 报的 `category` / `titleRules`，认不出空着），用 meta 标记补列、不升 `FIELDS_VERSION`；精作款的表不加 | 地毯关着时表和以前一模一样（已有测试要求「选中的款」正好 5 个视图） |
| 标题 | 人改地毯标题不跑本机毛毯规则（`title_sync.save_human_title`），原样交 mooya 按地毯规则复核；地毯款交单只带人改的或 mooya 写回的标题，第二家地毯店还是同一个标题。本机上架引擎遇到地毯款挡住（「地毯款只交 mooya 上架」） | 地毯样板和地毯标题规则都在 mooya |
| 仪表盘 | 整体一行的选中 / 上架（含本周、累计）只算毛毯，另加「地毯选中」「地毯自动化上架（按选中日）」两列（`FIELDS_VERSION` 6）；人员一行毛毯、地毯都算；「要人看」按（款, 店铺 key）对店铺 | 两个品类的店都叫「1店」，按名字对会互相覆盖 |
| 归档 | 一张表跟着任务一起归档 / 调出（`seed_shelf` 一份）：原条件照旧（地毯素材也算「选中的款」、要上架完），另加地毯犹豫期 / 扩图在途的挡住 | 一个任务一个归档状态 |
| 2D 标签 / 礼品折叠 | 地毯都没有（地毯视图不放「2D 标签」，折叠只认毛毯店） | 都是毛毯专属 |
| 规格图 / 定制 | 本期不做：地毯货号动销不出毛毯规格图（`size_packs` 记终态 `skipped`、卡片写「地毯规格图暂不支持」，对话里要也当场回不支持），定制遇到地毯货号直接回提示 | 地毯生产文件另一期 |

## 数据（只加表，不改旧表）

- `rug_tables`：一个任务一行（`seed_id` 主键）：要不要地毯（`wanted_by` / `wanted_at`）、`table_id` / `url`（**合表后是这个任务的候选表**；还指着旧地毯表的是没迁移的，迁移前它们的事件和同步都先不处理）、`accepted_at`（地毯选款完成）、加地毯列失败次数。`table_name` / `folder_*` 不再用。
- `rug_rows`：每张原图一行（`asset_id` 主键）：`record_id`（候选表上同一款那一行）、写进「地毯结果」的值、`synced_at`（这一行开始能选地毯的时刻，算 `FRESH_MINUTES`）。
- `rug_items`：每张原图的地毯选款与扩图（`asset_id` 主键）：`decision`（空 = 待选 / approved / rejected）、`decided_by/at`、`reason`、勾的地毯店 `stores_json`、`picked_by/at`、`canvas_state`（queued / running / done / failed / cancelled）、次数与原因、`canvas_meta_json`、`rug_asset_id`。
- `rug_codes`：程序上次写进那一行的地毯店勾与「地毯货号」（同 `candidate_codes`，区分人改）。
- `rug_tick_pending`（12-22 新）：地毯店的勾的犹豫期（列同 `store_tick_pending`）。
- `category_mirrors`：程序上次写进那一行「地毯已选」「毛毯已选」的值（`table_id, record_id` 主键，`value` 是两列的 JSON）。
- 地毯素材：`assets` 新行（`status='rug'`），选中 / 撤掉用 `human_decision` approved / rejected；`store_listings`、`scene_sets` 等照旧按素材。

## 配置（`podflow.yaml`）

```yaml
rug:
  enabled: false        # 总开关
  since: null           # 自动加地毯列从哪一刻上传的任务起（缺省：第一次开开关的时刻，记 meta rug.since）
  outpaint:
    aspect: "2:3"
    rules: rug
    placement: fit      # fit = 按宽放满只补上下（2026-12-18 用户看 test-run 定）；0.6–1.0 = 缩到这个比例四周补
    max_in_flight: 3
    max_attempts: 3
    timeout_seconds: 900
mooya:
  preset_rug: pod_rug
temu:
  stores:
    - {key: s1rug, category: rug, label: 1店, name: 地毯, prefix: DTA, shop_id: "17356855", template_detail_id: "3526944751", brand: MIANDUDU, brand_id: "1000000793013"}
    # s2rug…s6rug 同上（DTB…DTF，template_detail_id 同 1 店地毯样板；mooya 店铺行另带 shop_entry_from = 本店毛毯样板）
table:
  book_limits: {day_blocks: 220}
```

## 代码（`skills/public/pod-blanket/scripts/podflow/`）

- `rug.py`（开关、地毯店、地毯素材判断、选款状态读写、标签值）、`rug_tables.py`（候选表上的地毯这一层：列、视图、「▶ 地毯选款完成」、地毯结果 / 店铺勾 / 货号 / 标签的写入、勾店、犹豫期、选款完成、迁移 `merge_legacy`）、`rug_canvas.py`（扩图后台、建地毯素材、接上领号 / 套图 / 上架）。
- `candidates.py`：事件按列 / 按钮种类分流，表顶两行，表名不带后缀；`candidate_stores.py`：按钮行勾任意勾选框都算（含地毯的列）、到点的勾两张犹豫期表都处理、巡检读到的表顺带交给地毯；`views.py`：地毯那套画册（`ensure_named_boards`）。
- 其余见 12-18 那一版：`db.py`、`stores.py`（`category`）、`books.py` / `table_template.py`（模板升级）、`scenes.py`、`mooya.py`（`outpaint`）、`temu_assets.py`、`feishu_table.py`（「品类」列与视图）、`listed_table.py`、`size_packs.py` / `custom_orders.py`、`labels.py`、`tasks.py` / `ui.py` / `table_links.py` / `dashboard.py` / `digest.py` / `daily_sales.py` / `lookup.py` / `downloads.py`、`temu.py` / `title_sync.py` / `mooya_listing.py`、`shelf.py`、`stages/plan.py` / `stages/feedback.py` / `report.py` / `maintenance.py`、`cli.py`（`table rug-add`、`table rug-merge`）、`doctor.py`、`bg.py`。
- 网关 `backend/app/channels/fork/pod_cards.py`：任务列表「加地毯列」、工作台的毛毯 / 地毯两个选款链接（地毯那个打开同一张表的「地毯待选」）。

## 上线影响

- 2026-12-18 合并时核对：不开地毯也会变的：「选中的款」视图版本 3，各天的表和模板重摆一次视图；仪表盘 `FIELDS_VERSION` 6，各本周表格「看板数据」补两列、重写行。打开 `rug.enabled` 后：「选中的款」补「品类」列与两个视图、「已上架的款」补「品类」列，各重写一次行。mooya 要先上：`/outpaint`、`pod_rug`、`ai_temu_deerflow` 的地毯店铺行。
- 2026-12-22 合表：要地毯的任务的候选表加地毯的列、视图和一行按钮，表名去掉「毛毯候选」后缀；根目录和本周起的「候选表模板」也加；不再建「地毯候选表」，「地毯候选表模板」留着不用。上线后马上跑 `rug-merge`（先看后做）：合表前旧地毯表上的勾先不处理。

## 已知限制

- 改素材名（`relabel_rows`）、`table people` 不管地毯的列；人改格子的日志（`cells.observe`）把地毯这几列当程序写的。
- 套图和上架流水线的快照（生成中 / 等人工 / 待上架 / 要人看）、待办里的「套图等人工」「上架要你看」不拆品类，地毯款靠「（地毯）」区分。
- 「选中的款」地毯款那一行的「原图」附件列仍是任务的参考图（「下载图案」是 2:3 画布）。
- 别的客户端的店靠 mooya 报的 `category` / `titleRules` 判品类，字段没和真实 mooya 核对过。
- 真飞书删被公式 / 视图引用的列、`ISBLANK` 用在单选列上，以 12-18 探针为准；同一张表两套画册（约 20 个视图）以 12-22 探针为准；假服务模拟不了。

## 不做

- 地毯规格图、地毯定制、地毯 2D、地毯换 sunburst-c；老任务批量加地毯列；归档时清出地毯结论（扩图在途挡归档，同毛毯「选中了没出成」不清）；删掉各本周表格里已经建好的「地毯候选表模板」。
