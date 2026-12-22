# pod-rug 实现分工与接口契约（给并行实现的几路用）

[2026-12-18 · 先读 `README.md`（口径与关键决策），再读本文件]

> 2026-12-22 起地毯并进毛毯候选表（一张表、两套视图），以 `README.md` 为准；本文件是 12-18 三路并行实现时的分工，
> 下面关于「地毯候选表」另建一张表的说法都已过时。

代码根：`skills/public/pod-blanket/scripts/podflow/`（下称 podflow）。已经落好的核心（不要改它们的对外签名）：

- `db.py`：新表 `rug_tables` / `rug_rows` / `rug_items` / `rug_codes` / `category_mirrors`（见 DDL 注释）。
- `stores.py`：`Store.category`（`CATEGORY_BLANKET` / `CATEGORY_RUG`）、`of_category`、`column_stores(ctx, category=毛毯)`、
  `resolve(ctx, ref, category=毛毯)`；`all_stores` / `stores` 仍返回两个品类的全部店。
- `rug.py`：开关 `enabled` / `ready` / `since` / `mark_since`、`preset`、`outpaint_settings`、地毯素材判断 `is_rug_asset` /
  `rug_assets` / `category_of_asset` / `source_of` / `rug_asset_of`、选款行 `item` / `items` / `picked_keys`、镜像值
  `blanket_labels`（给地毯表「毛毯已选」）/ `rug_labels`（给毛毯表「地毯已选」）/ `mirror_text`、要不要地毯表 `wanted` / `want` /
  `auto_want`；常量 `RUG_STATUS='rug'`、`SLOT_PREFIX='rug@'`、`NOT_RUG`（SQL 片段，素材别名 a）、`LABEL_SUFFIX='（地毯）'`、
  `DECISION_*`、`CANVAS_*`。

## 不变式（三路都要守）

1. 地毯款 = 地毯素材 R（`assets.status='rug'`，`slot_id='rug@<原图>'`，`job_id` / `variant_id` 同原图 S，**不设 parent_asset_id**）。
   R 在扩图成功后才建；之前地毯选款只在 `rug_items`（按 S）。
2. 毛毯的选款结论（`reviews` asset_selection、`assets.human_decision` of S）一律不因地毯动作改变；地毯结论只在 `rug_items`。
3. R 的 `human_decision`：在用 = `approved`，撤掉 = `rejected`（没有 reviews 记录，直接改）。
4. 裂变侧与毛毯侧的查询不能把 R 当裂变图：按状态筛的（`qc_pass` / `preview_ready` / `archived` …）天然不含；其余要带 `rug.NOT_RUG`
   或按 `status <> 'rug'` 排除。下游「按选中的款」的查询（「选中的款」、套图、上架、交付包、查款、已上架的款）**要**包含 R。
5. 毛毯那一套（`candidate_stores`：店铺列、选中行的勾与货号、取消勾）只认毛毯店（`stores.column_stores(ctx)` 缺省就是毛毯）；
   地毯店的列（12-22 起和毛毯店的列在同一张候选表上）只由 `rug_tables` 读写。
6. 不碰线上：只改 worktree `/work/deerflow/deer-flow-rug`；不跑 `podctl` 连线上库 / 飞书 / mooya；测试全走假服务。

## 文件归属（并行时只改自己那一路的文件；要改别人的，写进交回说明里由主线合）

| 路 | 负责 | 文件 |
| --- | --- | --- |
| B 地毯候选表与选款 | 地毯表（模板、建表、行、表顶、表名、选款完成、勾店 / 犹豫期 / 取消勾、镜像列与店铺键公式、两张表的「N店已选」）、归档挪表、链接与工作台 | 新 `rug_tables.py`；`candidates.py`、`candidate_stores.py`、`views.py`、`books.py`、`table_template.py`、`shelf.py`、`table_links.py`、`ui.py`、`tasks.py`、`backend/app/channels/fork/pod_cards.py`；测试 `tests/test_rug_tables.py`（可再分几个 `test_rug_*.py`） |
| C 扩图与地毯款落地 | `rug_canvas.py` 全部实现、mooya 客户端 `outpaint`、套图（地毯预设、自愈不跑毛毯图位校验）、上架（人改地毯标题交 mooya 复核、跳过本机毛毯规则）、裂变侧排除 R、后台与 CLI、doctor、tick 挂接 | `rug_canvas.py`、`mooya.py`、`scenes.py`、`temu_assets.py`、`temu.py`、`title_sync.py`、`mooya_listing.py`、`tick.py`、`cli.py`、`doctor.py`、`bg.py`（如需）、`stages/*.py`、`report.py`、`maintenance.py`、`review.py`、`directions.py`、`worker.py`、`derive.py`；测试 `tests/test_rug_canvas.py` 等 |
| D 下游 | 「选中的款」品类列与「毛毯」「地毯」视图、「已上架的款」品类、规格图 / 定制兜底、查款、仪表盘与汇总计数、称呼 | `feishu_table.py`、`listed_table.py`、`size_packs.py`、`custom_orders.py`、`lookup.py`、`dashboard.py`、`digest.py`、`labels.py`、`notify.py`、`daily_sales.py`、`queue_view.py`、`downloads.py`、`pattern_jpg.py`、`packages.py`；测试 `tests/test_rug_downstream.py` 等 |

`tests/conftest.py` 两路都可能要加假服务：C 只在 `FakeProvider._mooya` 里加 `/outpaint`；B / D 只在飞书假服务里加需要的行为。改前重新读文件、只做一次局部替换，改完 grep 确认自己的改动还在（防并发覆盖）。
`cli.py` 只由 C 改：C 同时加 `podctl table rug-add --seed S [--by …]`，调 B 的 `rug_tables.add_table(ctx, seed_id, by=…)`。

## 接口契约

### C 提供（`rug_canvas.py`，签名已有桩）

- `queue(ctx, source_id, *, keys, by, at=None, note=None)`：B 在地毯选中定下来时调（犹豫期过了、选款完成判勾上、只勾「选中」时 keys 为空）。
  没有 `rug_items` 行就建；`decision='approved'`（`decided_by/at`、`note`）；keys 只收地毯店 key、并进 `stores_json`；`picked_by` /
  `picked_at` 只在第一次记（at 是人第一次勾的时刻，缺省现在）；没有 R：`canvas_state` 不在 queued / running / done 时排成 queued
  （清 attempts / error / next_at）并 `kick`；已有 R：对 keys 调 `apply_stores`。返回 `{source_id, rug_asset_id, queued, applied}`。
- `apply_stores(ctx, rug_asset_id, keys, *, by, at=None)`：`stores.choose(R, keys, by=by, source='table', at=at)` → `stores.allocate_codes`
  → 交套图（`scenes.enqueue([R])` + `scenes.kick`）→ `temu.auto_confirm([R])` → `temu.write_now([R])` → `temu.kick` → `feishu_table.kick`。
  不跑毛毯图位校验（`candidate_stores._refusal`）。返回同 `_apply` 的 out 形状（chosen / codes / scenes / confirmed / selected / prepare）。
- `cancel(ctx, source_id, *, by, reason)`：`decision='rejected'`；没有 R：`canvas_state` → cancelled（在跑的那一张扩完也不建 R）；
  有 R：R `human_decision='rejected'`、停 R 最近一套没出完的套图（`scenes.cancel`）、记事件 / trace。不动 R 的 store_listings（取消勾由 B 先按规则撤店）。
- `kick(ctx)` / `sync(ctx, *, once=False)` / `status(ctx)`：后台 `podctl rug canvases`。

### B 提供

- `rug_tables.add_table(ctx, seed_id, *, by) -> dict`：「加地毯表」（`rug.want` + 拉起表格同步），C 的 CLI 与网关按钮调。
- 表格同步里调 `rug_tables.sync(ctx, api, info, …)`（B 决定挂在 `candidates._sync_locked` 哪一步）；`candidates.control_event`
  认出地毯表 id 时交 `rug_tables.control_event`。

## 地毯候选表要点（B）

- 只在 `table.weekly` 开着时建；`rug_tables` 有行（`rug.want` / `rug.auto_want`）且这个任务的毛毯候选表已建，才建地毯表，放同一天、同一上传人文件夹。
  周表格里多一张「地毯候选表模板」（第一次要用时从这本里的「候选表模板」复制再改列：去掉「2D 标签」、套图 / 交付包几列，店铺列换成
  `stores.column_stores(ctx, stores.CATEGORY_RUG)`，加「毛毯已选」（文本，程序写）和隐藏公式列「店铺键」），id 记在 `table_books.info_json`
  的 templates；根目录模板表格同样补一张。复制自候选表模板是为了带上画册封面效果（开放接口改不了）。
- 行：这个任务里有图的候选图（与毛毯候选表同一批素材，按 `candidate_rows` 已建的行）+ 表顶「▶ 选款完成」（`candidate_actions` kind
  `rug_accept`）+「【原图】」行（kind `rug_original`）。不放预留行、套图行、交付包行。行映射 `rug_rows`；店铺勾 / 货号镜像 `rug_codes`。
- 表名：`{前缀}S01 名字 地毯候选`；同时把这个任务毛毯表的后缀改成「毛毯候选」（只改有地毯表的任务）；前缀【未出完】等按地毯结论算。
- 镜像与「N店已选」（2026-12-18 飞书探针实测）：两张表各加文本列（毛毯表「地毯已选」、地毯表「毛毯已选」，值 `rug.mirror_text`，
  缓存 `category_mirrors`）和隐藏公式列「店铺键」：
  `CONCATENATE(IF(AND(NOT(ISBLANK(<选款结果>)),<N店列>),"N店 ",""), …, <镜像列>)`（字段引用 `bitable::$table[..].$field[..]`，复制表后
  要像 `repair_pick_field` 一样修表 id）；画册「N店已选」筛 `[店铺键, contains, "N店"]`（v3 读回写成 `intersects`，比较时当同一个，免得每次重写），
  卡片放主键、本表 N店勾、（毛毯表）「2D 标签」、镜像列。毛毯表只对有地毯表的任务升级（meta `rug.mirror` 记已升级的表），不动 `candidates.VIEWS_VERSION`。
- 勾店 / 犹豫期：复用 `store_tick_pending`（主键按表）；`forget_pending` 改成按表删、必须传 `table_id=`（别删掉另一张表的犹豫期勾）。犹豫期过了、仍勾着 →
  `rug_canvas.queue(S, keys, by, at=首次看到勾的时刻)`。取消勾：还没 R 的从 `stores_json` 去掉；有 R 的对 R 照毛毯规则（UNSTARTED 才撤、
  mooya 取消成功才算，建箱 / 上架的把勾写回并写备注）；地毯店一个都不剩且「选中」也没勾 → `rug_canvas.cancel(S)`。
- 选款完成（地毯表）：勾了「选中」或任一地毯店 → queue；进表满 10 分钟没勾 → `rug_items.decision='rejected'`（没选原因读回存
  `rug_items.reason`）；`rug_tables.accepted_at`。只改地毯结论。
- 归档：两张表跟着 `seed_shelf` 一起挪（地毯表挪表状态在 `rug_tables.folder_*`）；地毯犹豫期勾、扩图在途（`rug.CANVAS_ACTIVE`）挡归档；
  R 作为「选中的款」参与原有「都上架完」条件。
- 链接：`table_links` / `ui` / 工作台卡片给毛毯、地毯两条「选款表」；任务列表没地毯表的任务给「加地毯表」按钮（网关 `pod_cards.py`，
  回调 `podctl table rug-add --seed …`）。
- 毛毯侧排除 R：候选表套图行、表名计数、任务计数（`tasks.py` 的选中 / 待选，地毯另给 `rug_*` 计数）等查询排除 R。
- 周表格块数：`seed_app(seed)` 改成按表取 app（地毯表可能在续本里）。

## 扩图后台要点（C）

- `sync`：持租约 `LEASE_KEY`；领 `canvas_state='queued'` 且 `canvas_next_at` 为空或已到的，最多 `rug.outpaint_settings(ctx)['max_in_flight']`
  路并发；读 S 的图（`store.ensure_local(ctx, assets.path)`），调 mooya `/outpaint`（multipart image + meta {aspect, rules, placement,
  client_ref=S}）；出错分类同套图：401 / 403 写 meta 全局退避 30 分钟、连不上 / 5xx / 429 / 超时只结束这一轮不记次数、其余 4xx 和
  端点自己判的扩图没成（502 + JSON `error`，合并时定）记 `canvas_attempts`、满 `max_attempts` → failed（进「POD 待办」）。成功：存 `assets/rug/<S>/<R>.png`（走现有存储：本机 + storage_objects
  待上传 OSS）、缩略图、sha256 / 宽高；建 R（`db.next_id(..., 'asset')`）、`rug_items.rug_asset_id` + done + `canvas_meta_json`（mooya 读数
  `X-Outpaint`）；这一刻 decision 已不是 approved（被 cancel）就不建 R；然后 `apply_stores(R, picked_keys(item), at=picked_at)`。
- 套图：R 的预设 = `rug.preset(ctx)`（不走 2D / 折叠）；`scenes._heal_plan` 与 `temu_assets` 的毛毯图位校验（10 张、blanket_04/05、尺码图第 10 张）
  对地毯套图不跑，缺图按 mooya `expected` / `actual` 判。
- 上架：地毯店不传本机标题（mooya 按地毯规则写）；人改地毯标题（`temu.confirm` / `title_sync.handle_edit`）不跑本机毛毯规则复核
  （`temu_title.check_title`），原样交 mooya（409 时把 mooya 的原因写回备注）。
- tick：`_auto_tick`（在 `cli.py`，不在 `tick.py`）里 `rug.auto_want(ctx)`（开关开着时给新任务要地毯表）、有排队的扩图 `rug_canvas.kick`。
- CLI：`podctl rug canvases [--once] [--retry] [--detach]`、`podctl rug status`、`podctl table rug-add --seed S [--by …]`；
  对话里要地毯货号的规格图，`cli._require_listed` 按 `size_packs.refusal` 当场拒。
- doctor：开了 `rug.enabled` 要有地毯店；地毯店在 mooya `/temu/stores` 里 `titleRules == 'rug'`、同 key / 前缀 / 列名；mooya `/health` 预设里有
  `rug.preset`；`rug.outpaint` 配置合法。

## 下游要点（D）

- 「选中的款」：R 是选中的款，自然出现一行；加单选列「品类」（毛毯 / 地毯，按 `rug.category_of_asset`）、视图「毛毯」「地毯」
  （`SELECTED_VIEWS_VERSION` 3，模板表一起升级）；R 那一行的素材称呼带「（地毯）」、缩略图 / 原图 / 下载图案是 2:3 画布。
- 「已上架的款」：加「品类」列（店铺 key 的 `Store.category`，读 mooya 底账时按店铺列名 / key 对上）；人改地毯标题交 mooya（不跑本机毛毯规则）。
- 规格图（`size_packs`）：地毯货号不出毛毯规格图，新动销卡片写「地毯规格图暂不支持」；定制（`custom_orders`）遇到地毯货号回提示、不出图。
- 查款（`lookup`）：地毯货号认得、显示地毯那一套；仪表盘按店铺 key + 品类计数（两个品类都叫「1店」不能撞），整体一行另加「地毯选中」
  「地毯自动化上架（按选中日）」两列（`FIELDS_VERSION` 6）；汇总里的毛毯计数排除 R。
- 称呼：`labels.asset` / `labels.assets` 给 R 加 `rug.LABEL_SUFFIX`；`stages/plan.asset_label_of` 不加，给人看的地方用 `labels.asset`。

## 测试

```bash
cd /work/deerflow/deer-flow-rug/skills/public/pod-blanket
export DEER_FLOW_HOME=$(mktemp -d -p /work/tmp)
/work/deerflow/deer-flow/backend/.venv/bin/python -m pytest tests/test_rug_xxx.py -q          # 自己的新测试
/work/deerflow/deer-flow/backend/.venv/bin/python -m pytest tests/<相关已有测试>.py -q          # 改动波及的已有测试
/work/deerflow/deer-flow/backend/.venv/bin/ruff check scripts/podflow/<改过的文件> tests/<新测试>
```

全量（约 1170 条、40–90 分钟）由主线最后跑；并行期间只跑自己相关的。网关测试：`backend/tests/test_channels_fork_pod.py`（B 改了 `pod_cards.py` 时跑）。
不要 `git commit`（主线统一提交）。注释 / docstring 用中文，照周围代码的写法。
