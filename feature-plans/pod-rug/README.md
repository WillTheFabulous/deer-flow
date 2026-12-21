# POD 地毯：毛毯 / 地毯分表选款 + 地毯扩图、套图、全自动上架（pod-rug）

[Last Updated: 2026-12-18 · 三路落码合并]

mooya 侧配套：mooya 仓库 `feature-plans/deerflow-rug/`（`/outpaint` 扩图端点、`pod_rug` 预设、`ai_temu_deerflow` 地毯店铺行）。

## 目标（2026-12-17 用户定）

- 同一张裂变图案既能上毛毯、也能上地毯。每个任务两张候选表：「… 毛毯候选」「… 地毯候选」，同一批裂变图；各自勾 1–6 店、各自「选款完成」，两边结论互不影响。
- 两张表的「N店已选」画册都显示「本表 N店勾着，或另一品类已选 N店」的款；卡片上另一品类的已选店铺是程序写的只读标签。
- 勾地毯店 → 5 分钟犹豫期 → 地毯选中 → mooya `/outpaint` 把 4:5 图案保守扩图成 2:3 → 地毯套图（`pod_rug`）→ 领地毯货号 → mooya 按地毯样板 / 地毯标题规则上架。
- 只给上线后新上传的任务自动建地毯表；老任务按需「加地毯表」（工作台任务列表按钮 / `podctl table rug-add --seed S…`）。
- 每天「选中的款」毛毯、地毯同一张表，一款一个品类一行，加「品类」列和「毛毯」「地毯」视图。

## 关键决策

| 主题 | 决策 | 原因 |
| --- | --- | --- |
| 地毯款是什么 | **扩图出来的 2:3 画布单独建一张素材**（新 `IMG` 编号，`assets.status = 'rug'`，`slot_id = rug@<原图编号>`，不设 `parent_asset_id`）；领号、套图、上架、暂停、标题、「选中的款」那一行、下载图案都挂在这张素材上 | 下游（货号、套图「最近一套」、上架、标题、暂停、「选中的款」、交付包、查款、已上架的款）本来就按「一张素材」记，地毯款成了独立素材就自然分开，不用给十几张按素材一行的表加品类；裂变侧的查询都按状态筛（`qc_pass` / `preview_ready` / `archived` …），`rug` 状态天然不进去 |
| `parent_asset_id` | 地毯素材不设 | 这一列是修图版本链（`digest` / `notify` 按它找「最新修好的那一版」），设了会把原图当成被替换 |
| 地毯选款结论 | 记在新表 `rug_items`（按原图一行）：待选 / 选中 / 没选中、没选原因、扩图状态、地毯素材编号；**不写** `reviews` / `assets.human_decision` | 毛毯结论原样不动；地毯表「选款完成」只改地毯这一份 |
| 扩图 | mooya `POST /api/service/v1/outpaint`（`aspect=2:3`、`rules=rug`、摆法 `rug.outpaint.placement`）；deer-flow 只交图、收 PNG、建素材 | 生图链路、缓存、记账都在 mooya（同规格图案包）；deer-flow 生图只有一个全局 4:5 画幅 |
| 扩图后台 | 新后台 `podctl rug canvases`（租约 `rug_canvases`，并发 `rug.outpaint.max_in_flight`），出错分类同套图：401 / 403 全局退避 30 分钟；连不上、5xx、429、超时只结束这一轮、不记次数，这一张隔 10 分钟再领；其余 4xx、扩图端点自己判的「扩图没成」（502 + JSON `error`）、回图打不开或比例不对记一次，满 `max_attempts` 记没扩成，进「POD 待办」的「上架要你看」（不记次数的排满 `temu.alert_stuck_hours` 也进）；`--retry` 清零重扩 | 扩图一次几十秒到几分钟，不能卡住套图进程；502 若当暂时性，一张一直扩不成的图会一直重试、一直花钱（2026-12-18 合并时定）。网关层 502（mooya 没起来，回的不是 JSON）仍当暂时性 |
| 店铺 | `temu.stores` 每项加 `category`（缺省 `blanket`），地毯店 `s1rug`…`s6rug`（label「N店」、店名「地毯」，列名「1店 地毯」…，前缀 `DTA`…`DTF`，2026-12-18 用户定）；列名只在同一品类内要求唯一。mooya 那边 2–6 店不另建地毯样板：借 1 店地毯样板（`3526944751`）的商品资料，预发布店铺那一条取本店毛毯样板（店铺规则 `shop_entry_from`），申报价、发货天数同 1 店（用户定） | 两个品类的店都叫「1店」，候选表列名在各自表里不撞 |
| 「N店已选」 | 每张表加程序写的文本列（毛毯表「地毯已选」、地毯表「毛毯已选」，值如「1店 3店」）和隐藏公式列「店铺键」；画册筛「店铺键 包含 N店」 | 飞书筛选只能全「且」、不支持条件组（800010535）；2026-12-18 探针实测：公式 `CONCATENATE(IF(AND(NOT(ISBLANK(选款结果)),N店),"N店 ",""),…,镜像列)` 对候选行给出店铺键、套图行 / 表顶行为空；v3 筛选写 `contains` 生效（读回来是 `intersects`），勾上立刻出现 |
| 镜像升级范围 | 只升级带地毯表的任务的毛毯表，另记 meta `rug.mirror`，不动 `candidates.VIEWS_VERSION`。开着地毯时根目录和本周及以后各本周表格的「候选表模板」加镜像列和店铺键（新任务复制就带）；更早几周的毛毯表等它建地毯表时再单独升级 | 不批量改几千张老表 |
| 地毯表模板 | 周表格（含根目录模板表格）多一张「地毯候选表模板」：从「候选表模板」复制（画册封面效果跟着走）再改列：去掉「2D 标签」、套图 / 交付包几列、「下载原图」「链接到期」，店铺列换成地毯店，加「毛毯已选」「店铺键」 | 封面效果接口改不了，复制能带过去；`rug_rows` 不记链接到期，下载链接续不了签，原图看「选中的款」 |
| 地毯表的行 | 每张有图的候选图一行（和毛毯表同一批素材）+ 表顶「▶ 选款完成」+「【原图】」行；不放预留行、套图行、交付包行（地毯套图看「选中的款」）。「排序」只在建行时写一次 | 先做选款需要的；套图状态在「选中的款」里有 |
| 地毯表什么时候建 | 毛毯表建好、任务归到某一天以后，同一轮表格同步里建：每轮在补新行之后做一遍地毯表；预留行那一步（新任务的毛毯表多在这里建）又建了毛毯表时，同一轮再做一遍、再改一次表名（2026-12-21 修） | 一轮要跑 50–80 分钟；只做一遍时，预留行那一步建的毛毯表要等下一轮才有地毯表 |
| 地毯表的「选款完成」 | 在事件 / 巡检进程里当场做完，不转后台、不拿表格同步的租约；选款结果由随后的表格同步写进表。程序不往地毯选中的行写「选中」：「地毯店一家不剩、选中也没勾 → 改没选中」才判得出来；只勾「选中」定下来的款，人再取消「选中」不撤（同毛毯） | 只改 `rug_items`，几秒就完 |
| 「加地毯表」 | `podctl table rug-add` / 工作台按钮只记下要地毯表、拉起表格同步去建；毛毯表在 10-25 前旧表格里的任务报错 | 地毯表要和毛毯表放在同一本周表格的同一个位置 |
| 交付包 | 地毯款和原图同一个批次，进同一个批次交付包（文件夹名带「（地毯）」）；下载确认同毛毯 | 下游按选中的款走（`scenes.approved_assets` 带地毯款） |
| 「选中的款」「已上架的款」 | 「选中的款」加单选列「品类」和「毛毯」「地毯」两个视图，挂在 `rug.enabled` 后面（`SELECTED_VIEWS_VERSION` 3；补列时旧行一次补「毛毯」）。「已上架的款」加「品类」列（`listed_table.category_of`：先认本机店铺 key / 列名，再看 mooya 报的 `category` / `titleRules`，认不出空着），用 meta 标记补列、不升 `FIELDS_VERSION`；精作款的表不加 | 地毯关着时表和以前一模一样（已有测试要求「选中的款」正好 5 个视图） |
| 标题 | 人改地毯标题不跑本机毛毯规则（`title_sync.save_human_title`），原样交 mooya 按地毯规则复核；地毯款交单只带人改的或 mooya 写回的标题，第二家地毯店还是同一个标题。本机上架引擎遇到地毯款挡住（「地毯款只交 mooya 上架」） | 地毯样板和地毯标题规则都在 mooya |
| 仪表盘 | 整体一行的选中 / 上架（含本周、累计）只算毛毯，另加「地毯选中」「地毯自动化上架（按选中日）」两列（`FIELDS_VERSION` 6）；人员一行毛毯、地毯都算；「要人看」按（款, 店铺 key）对店铺 | 两个品类的店都叫「1店」，按名字对会互相覆盖 |
| 归档 | 两张表跟着任务一起归档 / 调出（`seed_shelf` 一份）：原条件照旧（地毯素材也算「选中的款」、要上架完），另加地毯犹豫期 / 扩图在途的挡住 | 一个任务一个归档状态，地毯表不单独堆着 |
| 2D 标签 / 礼品折叠 | 地毯都没有（地毯表不带「2D 标签」列，折叠只认毛毯店） | 都是毛毯专属 |
| 规格图 / 定制 | 本期不做：地毯货号动销不出毛毯规格图（`size_packs` 记终态 `skipped`、卡片写「地毯规格图暂不支持」，对话里要也当场回不支持），定制遇到地毯货号直接回提示 | 地毯生产文件另一期 |
| 周表格块数 | `table.book_limits.day_blocks` 120 → 220 | 一个任务两张表 |

## 数据（只加表，不改旧表）

- `rug_tables`：一个任务一行（`seed_id` 主键）：要不要地毯表（`wanted_by` / `wanted_at`）、`table_id` / `url` / `table_name`、`accepted_at`、挪表状态、建表失败次数。
- `rug_rows`：地毯表里每张原图一行（`asset_id` 主键）：`record_id`、写进表的选款结果。
- `rug_items`：每张原图的地毯选款与扩图（`asset_id` 主键）：`decision`（空 = 待选 / approved / rejected）、`decided_by/at`、`reason`、勾的地毯店 `stores_json`、`picked_by/at`、`canvas_state`（queued / running / done / failed / cancelled）、次数与原因、`canvas_meta_json`、`rug_asset_id`。
- `rug_codes`：程序上次写进地毯表那一行的店铺勾与货号（同 `candidate_codes`，区分人改）。
- `category_mirrors`：程序上次写进「毛毯已选」「地毯已选」的值（`table_id, record_id` 主键）。
- 地毯素材：`assets` 新行（`status='rug'`），选中 / 撤掉用 `human_decision` approved / rejected；`store_listings`、`scene_sets` 等照旧按素材。

## 配置（`podflow.yaml`）

```yaml
rug:
  enabled: false        # 总开关
  since: null           # 自动建地毯表从哪一刻上传的任务起（缺省：第一次开开关的时刻，记 meta rug.since）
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

- 新 `rug.py`（开关、地毯店、地毯素材判断、选款状态读写、镜像值）、`rug_tables.py`（地毯表：模板、建表、行、表顶、表名、选款完成、勾店）、`rug_canvas.py`（扩图后台、建地毯素材、接上领号 / 套图 / 上架）。
- 改：`db.py`（新表）、`stores.py`（`category`）、`candidate_stores.py` / `candidates.py` / `views.py` / `books.py` / `table_template.py`（镜像列、店铺键、画册筛选、事件分派、毛毯侧排除地毯素材）、`scenes.py`（地毯预设、自愈不跑毛毯图位校验）、`mooya.py`（`outpaint`）、`temu_assets.py`、`feishu_table.py`（「品类」列与视图）、`listed_table.py`（「品类」）、`size_packs.py` / `custom_orders.py`（兜底）、`labels.py`（「（地毯）」；`listing.py` / `ui.py` / `scenes.py` 给人看的称呼改用 `labels.asset`）、`tasks.py` / `ui.py` / `table_links.py` / `dashboard.py` / `digest.py` / `daily_sales.py` / `lookup.py` / `downloads.py`（地毯计数、链接与下游）、`temu.py` / `title_sync.py` / `mooya_listing.py`（人改地毯标题交 mooya 复核）、`shelf.py`（地毯在途挡归档）、`stages/plan.py` / `stages/feedback.py` / `report.py` / `maintenance.py`（裂变侧排除地毯素材、清理时连地毯一起删）、`cli.py`（命令与 `_auto_tick` 拉起扩图后台）、`doctor.py`、`bg.py`。
- 网关 `backend/app/channels/fork/pod_cards.py`：任务列表「加地毯表」、工作台两个「选款表」链接。

## 上线影响（2026-12-18 合并时核对）

- 不开地毯也会变的：「选中的款」视图版本 3，各天的表和模板重摆一次视图；仪表盘 `FIELDS_VERSION` 6，各本周表格「看板数据」补两列、重写行。
- 打开 `rug.enabled` 后：「选中的款」补「品类」列与两个视图、「已上架的款」补「品类」列，各重写一次行；根目录和本周及以后的「候选表模板」加镜像列和店铺键，多一张「地毯候选表模板」（封面效果要人设一次）。
- mooya 要先上：`/outpaint`、`pod_rug`、`ai_temu_deerflow` 的地毯店铺行（`titleRules: rug`、2–6 店 `shop_entry_from`）。

## 已知限制

- 人改格子的日志（`cells.observe`）、改素材名（`relabel_rows`）、`table people` 还不管地毯表。
- 套图和上架流水线的快照（生成中 / 等人工 / 待上架 / 要人看）、待办里的「套图等人工」「上架要你看」不拆品类，地毯款靠「（地毯）」区分。
- 「选中的款」地毯款那一行的「原图」附件列仍是任务的参考图（「下载图案」是 2:3 画布）。
- 别的客户端的店靠 mooya 报的 `category` / `titleRules` 判品类，字段没和真实 mooya 核对过。
- 真飞书删被公式 / 视图引用的列、`ISBLANK` 用在单选列上，以 12-18 探针为准；假服务模拟不了。

## 不做

- 地毯规格图、地毯定制、地毯 2D、地毯换 sunburst-c；老任务批量补地毯表；地毯表里的预留行 / 套图行 / 交付包行；归档时清出地毯结论（扩图在途挡归档，同毛毯「选中了没出成」不清）。
