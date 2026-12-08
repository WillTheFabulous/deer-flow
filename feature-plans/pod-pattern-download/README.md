# 图案下载（pod-pattern-download）

[Last Updated: 2026-11-09]

## 目标

- 用户要求（2026-11-09）：所有选中的款，包括已上架的款，都要有一个图案下载。款动销以后，直接从表里把图案下载下来，交给工厂生产。
- 三张表都有一列「下载图案」：「选中的款」（每天一张）、「已上架的款」（每周一张）、精作款（每天一张）。
- 生产用的文件要和上架图对得上。mooya 出套图时会改掉上传图里拼错的字，场景图是照改好的那张出的，所以这种款要下改好的那张。pod_blanket 1277 套里有 47 套是这种情况。

## 用户确认的口径（2026-11-09）

- 「图案」就是选中的那张裂变图，也就是交付包里的「设计图」。程序在这个基础上加了一条：mooya 改过字的款，下载改好的那张。
- 三张表都要有，精作款的图案由 mooya 提供。对不上图案管线任务的老款（回填的人工款）没有图案，这一格留空。

## 哪个文件

`scenes.pattern_path(ctx, asset_id)` 决定下载哪个文件：

- 先看 `asset_patterns`：这一款最近一次出完的套图里，带了 mooya 改过字的图案（role 为 `pattern`），并且已经传上 OSS，就用它；
- 否则用 `assets.path`，也就是这张裂变图本身。

mooya 那边的口径是 `service_showcase.pattern_entry`，按这个顺序取：

1. 高清画幅的主图：`upscale_render` 里标 `isPrimary` 的那张，也就是展示步实际用的源图；
2. 文字修复图；
3. 上传原图。

多分支任务只看对应的那一支。

## 结构

### 「选中的款」（`feishu_table.py`）

- 原来的「下载原图」原地改名为「下载图案」（PUT 字段，带说明 `PATTERN_HELP`），列 id 和格子不变。
  - 每一份表各改一次，表格信息记 `pattern_field`。改的方法是 `_ensure_pattern_field`，靠 `rename_link_field` 认出三种情况：已经是新名字、有旧名字、两列都没有（这时补一列）。
  - 模板表格里的「选中的款模板」和每本周表格里的那份由 `books.rename_selected_templates` 改，放在 `prepare` 里做。
  - 新的一天从模板复制时，`pattern_field` 跟着模板走。
  - 改不成的表，链接照旧写在「下载原图」（`link_field`）。
- 改名之后清空这一份所有行的 `table_rows.link_expires_at`，由 `_refresh_links` 成批重签。重签用 batch_update，一页 500 行；整页失败再逐行 PUT。
- 签的是哪个文件记在 `pattern_links`（kind 为 `selected`，key 为素材编号）。
  - `_REFRESH_SQL` 发现「现在该签的」（`asset_patterns`，没有就是裂变图）和「签过的」不一样，并且新文件已经传上 OSS，就重签。
  - 改过字的那张传上来，或者重出的套图没改字、换回裂变图，都会走这条路。
- 下载名还是「素材名字.后缀」。

### 「已上架的款」/ 精作款（`listed_table.py`）

- 新增一列「下载图案」（`F_PATTERN`，超链接），`FIELDS_VERSION` 为 4（`PATTERN_VERSION`）。
  - 新表建在主图后面；老表由 `_ensure_fields` 补到最后。
  - `_arrange` 用 `views.apply_layout` 把「全部」和每家店的表格视图摆成「货号、主图、下载图案」在最前，摆一次，记 `meta.layout`。
- 链接记在 `pattern_links`（kind 为 `listed`，key 为货号），由 `refresh_patterns` 在表格同步开头补签、续签、重签：
  - 有 `asset_id` 的行（这条流水线上的 1–4 店）：本机签 `pattern_path`，下载名「货号_图案.后缀」。不调网络，所以每次全做。
  - 精作款（没有 `asset_id`）：问 mooya `GET /temu/listed/<id>/pattern`，一次最多 300 条。
    - 返回 404 并带 `reason: no_pattern`：记 none，隔 7 天再问；
    - 返回 404 但没带 reason（老 mooya 还没有这个接口）：meta 记下这个客户端，一小时内不再问；
    - 其它错误：隔一小时再问，满 8 次后改为隔 7 天。
  - 链接剩不到 15 天就续签。
- `program_cells` 带上这一格，哈希一变这一行就要重写。
  - 列版本低于现在、但已经有链接的行（`_has_pattern`）也算待写，这样老表才补得上列。
- 已有行的改动改成成批写（`_write_updates`，一页 500 行）。
  - 一次同步最多改 `temu.listed.update_batch` 行（缺省 1000）；新建行仍受 `sync_batch`（80）限制。
  - 整页失败再逐行 PUT。
- 回读时不看这一列（`ignore`），它不算程序要核对的列。`status` 带 `patterns`（来源/状态各几行）和 `patterns_due`。

### 套图（`scenes.py`）

- `_collect` 照常拉 mooya 图片清单里的 `pattern` 那张，存进 `scene_images`，role 为 `pattern`。随后 `_sync_pattern` 只对这一款最近的一套：
  - 带了这张图：记进 `asset_patterns`，事件 `asset_pattern_saved`；
  - 没带：删掉旧记录，事件 `asset_pattern_cleared`。
- 下面这些地方都不把 role 为 `pattern` 的图算进去，所以已经打好的交付包和下载确认不会作废：
  - 场景图张数；
  - `packages._pictures`（交付包和下载确认的指纹）；
  - 没有交付清单的旧压缩包；
  - 候选表套图行的缩略图。
- 补拉命令 `podctl scenes patterns [--seed] [--detach]`（`backfill_patterns`），后台任务 kind 为 `patterns`：
  - 每款只问最近一次出完的那一套，只拉 `pattern` 那一张；
  - 拉过的同一版本不再拉；
  - 有变化时拉起存储同步和表格同步。

### mooya（`feature-plans/service-api`，提交 `e8a01d9`，零迁移）

- 套图任务的 `images`：只在管线改过上传图里拼错的字时，末尾多一张 `{id: pattern, role: pattern}`。这张图不算场景图张数，也不进交付清单。
- `GET /api/service/v1/temu/listed/<id>/pattern`（scope 为 `temu.ledger`）：
  - 返回 `{url, expiresAt, filename, source}`，链接签 90 天，下载名「货号_图案.后缀」；
  - 管线产物按取原图同口径记账；
  - 找任务的顺序：上架单的服务 job，否则交付包的来源 task（多分支按包里图片所在的那一支）；
  - 对不上任务时返回 404 并带 `reason: no_pattern`。

## 关键决策

- 2026-11-09 用户定：「图案」= 选中的那张裂变图；三张表都要有（含精作款）。
- 改过字的款下载改好的那张：计划阶段提出，用户批准了计划。
- 「选中的款」的「下载原图」原地改名，不再另加一列。理由是同一个文件出两列链接容易混。
- 已上架的款这条流水线上的行由本机签，不经过 mooya：链接签的文件和「选中的款」是同一个，续签也不依赖 mooya。只有精作款问 mooya。
- `pattern` 图不进交付包和指纹：已经下载确认过的款不会因为补拉一张图案而被打回「待下载」。
- 已上架的款的老表要补上千行，所以已有行改为成批写。按原来的单行 PUT（3–4 秒一行），2864 行要写约 3 小时。

## 测试

- `tests/test_pattern_links.py`，共 6 个用例：
  - 选中的款：老表改名 + 成批重签；跟着改好的那张换签、又换回裂变图；周表格模板和每天的表改名，含 `--retry`；
  - 套图：pattern 不进交付包和指纹；补拉只拉那一张；重出没改字时清掉；
  - 已上架的款：本机签、mooya 签、no_pattern 隔一周再问、续签、改好的那张；
  - 老表补列 + 摆视图 + 一次 batch_update，老 mooya 一小时内不再问。
- 改动后跟着调整的用例：`test_feishu_table.py`、`test_listing.py`、`test_selected_downloads.py`、`test_asset_label.py`。
- mooya 侧断言：`assert_service_api.py` 240 项（新增 `test_pattern`），`assert_temu_ledger.py` 110 项。
