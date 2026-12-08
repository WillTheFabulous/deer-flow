# 图案下载 · 进度

[Last Updated: 2026-11-09]

## 当前阶段

2026-11-09 19:16 deer-flow 上线（和仪表盘回到按选中日同一次，副本 `.pod-pattern-wip`）；19:44 mooya 5175 上线 `e8a01d9`。改过字的 47 款已回填；精作款由表格同步陆续向 mooya 取链接，每次 300 条。

## 已完成

- 代码：
  - deer-flow：`feishu_table.py`、`books.py`、`listed_table.py`、`scenes.py`、`packages.py`、`candidates.py`、`mooya.py`、`cli.py`、`db.py`（新表 `asset_patterns` / `pattern_links`，只加表）、`cells.py`、`week_migration.py`；
  - mooya：`service_showcase.py`、`temu_listing/ledger.py`、`api/service_temu.py`，加两份断言脚本。
- 测试：
  - deer-flow：新增 `test_pattern_links.py` 6 个；SQLite 全量 764 通过，`test_brief_notify` 15 个在合并副本上另跑通过；Postgres 相关 13 个文件 147 通过；16 项变异全部抓到；ruff 干净。
  - mooya：镜像内服务接口 240、底账 110、按套计费 66、监控 143 通过。
- 上线：
  - 底稿 `.pod-pattern-base` 取的是 18:07 的线上；另一个会话（动销报告）同时在改线上。和它重叠的 5 个文件三方合并，0 冲突。
  - 拷入前确认线上和合并时一样，备份 `/work/backups/pod-blanket-skill-20261109-191556.tgz`、`/work/backups/postgres/pod_blanket_20261109_191556.dump`。
- 「选中的款」：
  - 19:24 网关自动跑的 `table sync` 把根模板和 W44 / W45 / W46 的「选中的款模板」都改了名。
  - 19:27–19:29 旧表格和 10-26～11-09 每天的表，「下载原图」原地改成「下载图案」。
  - 1584 行成批重签。读回 11-09 那张表：只剩「下载图案」一列，格子文字是「下载图案（2027-02-07 前有效）」。
- 「已上架的款」/ 精作款：
  - 同一轮同步给各表补上「下载图案」列，并把列摆到最前。
  - 这条流水线上的 1159 行已在本机签好链接。
  - 1883 行精作款要等 mooya 上线：老 mooya 不认这个接口，现在一小时内不再问。

- mooya 5175（19:44）：
  - 构建：干净 worktree `10a43e9` 上 cherry-pick 成 `ae95ba4`，回滚点 `mooya-internal-backend:pre-pattern-20261109`；容器 `backend/` 和提交 0 差异。
  - 排空：剩下 6 个都是这边自己的套图，生图池抢不到名额，没等它们跑完；之后 mooya 按断点续跑。`scenes.max_in_flight` 已改回 6。
  - 上线后清掉 meta `listed_table.pattern_unsupported`。
- 回填：`scenes patterns` 拉到 47 款改过字的图案（`asset_pattern_saved` 47，全部已传 OSS）。已上架的款里有 46 款本机重签成改好的那张；读回 FLow0348，下载名「FLow0348_图案.png」，200。
- 精作款实测：
  - FLR1103、FLR1353 拿到 mooya 的「货号_图案.png」，90 天，下载 200；
  - 回填的人工款（FLR0042 起）回 `no_pattern`，记 none，隔 7 天再问。

## 下一步

- 已上架的款 / 精作款待重写的 2566 行（含 65 张左右老表补列）、精作款 1883 行取链接：都由网关的表格同步接着做，每次最多改 1000 行、问 mooya 300 条。做完后看 `temu listed status` 的 `patterns`，再读回几张老表。
- 「选中的款」里改过字的 47 行：下一次表格同步按换签规则重签成改好的那张，之后读回一行。

## 待手测

- 飞书里打开「选中的款」和「已上架的款」，点「下载图案」，看下到的文件和上架图是不是同一张。
- 挑一款 mooya 改过字的（例如 Deer0347、FLow0358），确认下到的是改好的那张。
