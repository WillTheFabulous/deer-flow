# 表格同步提速：排查与方案（pod-table-sync-perf）

[Last Updated: 2026-12-22 · A0 + A + B、D2 里逐行查归属那一块已上线；C / D / D2 其余 / E 待定]

## 背景

- 12-21 用户报「上传的图没有地毯表」（另修，PR #5）。排查时发现表格同步（`podctl table sync`：「选中的款」+ 候选表 + 地毯表，共用一把租约）一轮要 50–80 分钟，新图进候选表、新任务的毛毯表也跟着慢。
- 每轮耗时（`logs/table-all-*.log` 的开始时间到写完时间）：

| 日期 | 中位数 | 最长 |
| --- | --- | --- |
| 12-13 | 32 分钟 | 36 分钟 |
| 12-16 | 49 分钟 | 133 分钟 |
| 12-17 | 86 分钟 | 161 分钟 |
| 12-19 / 12-20 / 12-21 | 约 53 分钟 | 78–128 分钟 |

12-21 13:02 起那一轮跑了两个多小时。

## 怎么查的（没改代码、没进容器）

- 采样：宿主机上用 py-spy（从阿里云镜像下 wheel 解出可执行文件，不安装），`py-spy record --nonblocking --idle --rate 20` 只读附着线上的 `podctl table sync` 进程；脚本和原始数据在 `/work/tmp/table-sync-prof/`（`record.sh` 录、`analyze.py` 汇总）。`--idle` 把等数据库、等飞书的时间也算进去，`--nonblocking` 不暂停目标进程。
- 只读查库：元数据大小、每轮要扫的行数。

## 发现

### 1. 最大头：候选表的店铺勾与货号比对（`candidate_stores._changes`）

12-21 13:02 那一轮在 `candidates._sync_locked` → `candidate_stores.sync_cells` → `_changes` 这一步停了半个多小时；录到的 26.5 分钟里 99% 都在这里。

- 每轮把历来所有选中款的行都过一遍：原图行 17890、套图行 17841，共约 3.6 万行。
- 每一行：`present()` 读一次元数据 `candidates.stores`（583 KB 的 JSON，记着 1933 张表各有哪些店铺列）并整份 `json.loads`；`_cells()` 里 `present()`、`has_code_column()` 又各读、各解析一次；有店铺的行再单独查一次货号（`stores.codes_text`）。
- 一轮下来约 10 万次数据库往返，从库里拉出来再解析的 JSON 约 60 GB。
- 耗时 ≈ 行数 × 表数，两样都随时间涨，所以一天比一天慢；开地毯后每个任务多一张表，涨得更快。
- 这 26.5 分钟里：`_meta()` 占 81%（读库 38%、解析 JSON 43%），逐行查货号占 11%。
- 判断「要不要同步」也会走到这里：`candidates.has_work` 前面几项都没命中时调 `candidate_stores.has_work` → `_changes`，空闲时光判断就要二十多分钟（`feishu_table.has_sync_work` 的说明里写的是「十几到三十几秒」）。

### 2. 同样写法的其他几处（规模小一些，也随表数涨）

- `candidate_stores.py` 第 986 行：对全部 1926 张候选表逐张 `present()`（回读按钮行那条路），每张都整份解析一次元数据。
- `rug_tables.py` 的 `present()` / `_meta()` 在行循环里调（第 1180、1820 行）；地毯表现在只有十几张，地毯表一多也会这样慢。

### 3. 表顶几行（`candidates._sync_top`）：逐张表查库、逐张表续租约

同一轮接着做表顶的按钮行、交付包行、套图行，录了 5 分钟：87.5% 的时间在数据库上，`_sync_top` 占 91%：

- 每处理一张表就 `lease.take` 续一次租约（一次写事务），占 37%；
- `_top_changes` / `_top_specs` 对每张表单独查任务名（`task_label` → `seed_name`）、套图行等，1926 张表各查一遍。
- 飞书接口只占 6%：真正要写的很少，时间都花在「算该不该写」上。

### 4. 每轮开头：重试 263 个已经不存在的表名的编辑权限（`books.prepare` → `grant_editor_edit`）

12-21 15:56 起那一轮，开头 23 分钟以上都在这里（录到的 20 分钟里 100%，98% 在等飞书接口）：

- 周表格的编辑者权限按「表名」记规则，候选表每改一次名就要按新名字再授一次（`grant_editor_edit`）；没授上的表名记在那本周表格的 `editor_grants` 里，冷却一小时（`failed_recently`）后整本重试。
- 现在 6 本周表格积压了 263 个表名（W45 42、W46 79、W47 102、W47-2 5、W48 34、W50 1），全部回「PUT …/roles/… 失败：1」。只读核对：这些名字在各自的周表格里**都已经不存在了**（表后来又改了名），所以永远授不上；而编辑者角色的规则键和现有表名一一对得上，现有的表其实都已经是可编辑。
- 重试时一本里每个名字都要试一遍（第一个失败也不停），每个名字约 6 次飞书调用（查高级权限、两次读角色列表、两次读整个编辑者角色、一次写），一轮一千多次调用。

### 5. 一轮中段：「选中的款」逐天循环（52 天）

同一轮授权那段之后录了 14.8 分钟：前 4.5 分钟还在授权，后 10.2 分钟在逐天的 `_sync_scope`（时间 57% 在数据库、30% 在飞书）：

- `temu.sync_table` 5.4 分钟。其中 3.3 分钟是 `write_rows` 里调的 `feishu_table.kick` 又把「要不要同步」整个算了一遍（`has_sync_work` → 「已上架的款」的 `_pending` / `_item_meta`）。按理同步进程自己持有租约，`kick` 应该马上返回；可租约只有 5 分钟（`LEASE_SECONDS = 300`），`books.prepare` 里一次都不续，授权那二十多分钟后租约早过期了。`kick` 还会看后台任务表，所以没有并发拉起第二个同步，只是白算。
- `scenes.sync_table` 3.8 分钟，全在 `_table_candidates` → `books.scoped` → `books.place` → `table_registry.mine`：每一天都把每一款「归哪一天」逐行查一遍库。
- `downloads.sync_table` 0.9 分钟（`items`）。
- 52 天每天都把这几步做一遍，没有变化的天也照做，所以这段随天数线性涨。

### 一轮大致花在哪（12-21 两轮合起来看）

| 阶段 | 每轮大约 | 主要原因 |
| --- | --- | --- |
| 开头：重试编辑权限 | 25 分钟以上 | 第 4 条：263 个已经不存在的表名永远授不上，每轮整本重试 |
| 「选中的款」逐天循环 | 十几到几十分钟 | 第 5 条：每天重查归属、重算上架列，租约过期后还白算一遍「要不要同步」 |
| 候选表：店铺勾与货号比对 | 30 分钟以上 | 第 1 条：每行整份解析 583 KB 元数据 |
| 候选表：表顶几行 | 5 分钟以上 | 第 3 条：逐表查库、逐表续租约 |

## 改法（12-22 用户定先做 A0 + A + B，已实现，见下一节）

| 改法 | 做什么 | 预期 | 风险 / 工作量 |
| --- | --- | --- | --- |
| A0. 编辑权限只授还在的表名 | 重试前读一次这本的表名和编辑者角色：已经不存在的名字、角色里已经可编辑的名字直接从 `editor_grants` 去掉；剩下的一次合并写，失败就停、整本退避 | 每轮开头这二十多分钟降到几秒；以后表改名不会再攒下永远授不上的名字 | 小。另可先手动清掉现在这 263 个（改生产库里周表格的记录，要你确认），不等改代码就立刻省下这一段 |
| A. `_changes` 只读一次元数据 | 循环外读一次（`present_by_table`），`has_code_column` 用同一份算；货号按款一次批量查 | 这一步从二三十分钟降到几秒；`has_work` 同样 | 小：纯重构，现有测试兜着，另加一条「一轮只读一次元数据」的断言 |
| B. 同类写法一起改 | 第 986 行、`rug_tables` 循环里的 `present()` / `_meta()`，都改成先读一次 | 回读按钮行、地毯表那几步不再随表数变慢 | 小 |
| C. 元数据不再整份读 | `_meta()` 按进程缓存、写时更新；或把「每张表有哪些列」挪到一张库表 | 根治「按表数解析」 | 中：多进程之间的一致性要处理 |
| D. 表顶几行按批查、按时续租约 | `_sync_top` 先一次查齐所有任务名、套图行，再逐表比；租约按时间续（比如过半才续），不每张表续一次 | 这一步的数据库往返从「每张表若干次」降到常数次 | 小到中 |
| D2. 逐天循环里整轮共用的计算只做一次 | 每一款归哪一天整轮查一次（`books.place` 批量）；同步进程里不调 `kick`，或 `books.prepare` 按时续租约 | 逐天循环这段降到几分钟；不再白算「要不要同步」 | 中 |
| E. 只同步有变化的天 | 已完结、没变化的天跳过（脏标记） | 一轮的固定开销不再随天数涨 | 中到大 |

建议先做 A0 + A + B（都是小改动，三处加起来是每轮一个多小时），上线后看每轮耗时；再做 D / D2；C、E 看那时的数据再定。A0 的手动版 12-21 17:23 已做（用户确认）：那 263 个表名已从 6 本周表格的待授权列表里去掉；代码里的 A0 还要做，不然以后表改名留下的旧名字会再攒起来。

## A0 + A + B 怎么改的（12-22）

行为不变，只是把循环里反复读的东西挪到循环外。测试 `tests/test_sync_read_once.py` 数读了几次、写了几次，改前 6 条全红（写 4 次 / 2 次，读 3、12、2 / 5、6 次），改后全绿。

| 改法 | 改了哪里 | 现在的契约 |
| --- | --- | --- |
| A0 | `books.retry_editor_grants`（`prepare` 每本周表格调一次，替掉逐个名字调 `grant_editor_edit`） | 每本读一次表名（`_tables`）和编辑者规则：已经不存在的表名、已经可编辑的直接从 `editor_grants` 划掉，剩下的合成一次写、读回来核对。写失败：还在的表名留着，记 `editor_grant_error` / `editor_grant_failed_at`，一小时后再试；不存在的照样划掉。存之前重新读这本，只划掉这次处理掉的名字（同一轮改名补授权可能刚记上新名字）。`prepare` 的输出多一项 `editor_grants: {book_id: {granted, dropped[, error]}}`。改名当场补授权仍走 `grant_editor_edit`（单个名字，刚改完的名字一定在） |
| A | `candidate_stores._changes` / `_cells`，`stores.codes_text_of` | 元数据 `candidates.stores` 循环外读一次，每张表的店铺列、有没有「货号」按表记一次；货号用 `by_asset` 已经查好的那一组拼（`codes_text` 也改成调 `codes_text_of`，同一份写法）。`has_work` 走同一个函数，一起变快 |
| B | `candidate_stores`：`_open_tables`（`present_by_table`）、`layouts_pending`（`_views_pending` 用）、`picks(columns=)` / `checked(names=)` / `check_columns`，`_pending_picks`、`apply_ticks`、`_unticks`、`poll` 的逐行循环；`candidates._read_picks`、`_read_records`；`rug_tables`：`present_by_table`、`_picks(cols=)`、`_cell_changes`（元数据一次、地毯素材店铺记录一次）、`_columns_pending`、`_repairs_pending`、`_top_tables`、`poll_ticks`，`_handle`、`_unticks`、`settle_pending`、`accept` 的逐行循环 | 逐表判断用一次读完的那份；逐行回读时这张表的列在循环外取一次 |

没动的同类写法（都在网络调用旁边，或一张表只有一两行，循环外先取省不了多少）：`candidates` 补预留行、写选款结果时的 `cleared`（每行 / 每张表跟着一次飞书写），按钮行的 `_row_checked`（一张表一两行），`candidate_stores.poll` 每张表重扫一遍货号缓存（`_mirrored`、`_unticks` 里读 `candidate_codes`，巡检每 30 分钟一次，不在表格同步里）。

## D2 这一块怎么改的（12-22）

起因：12-22 处理到点勾的后台 `table ticks` 卡了 5 个多小时（见 `progress.md`）。一次写「选中的款」（`temu.write_now`）要过 56 份「选中的款」，每份 `books.scoped` 先整表读一遍素材、再逐行查一次 `seed_places`；表格同步的逐天循环、下载确认 / 上架状态回读走的是同一条路。

| 改了哪里 | 现在的契约 |
| --- | --- |
| `books.SeedIndex`、`books.scoped(ctx, info, index=None)` | 第一次用到时把素材 → 任务、`seed_places`（任务 → 归属）各整表读一次，之后查内存；没记过归属的任务照旧 `place()`（会补记），结果记进索引。逐份循环共用一个：`temu.write_now` / `temu.poll`、`feishu_table.sync` 的逐天循环、`downloads.poll` / `mark_assets`、`listing.refresh`；单份调用的（两个事件入口、`relabel_rows`）各建一个 |
| `temu._records(ctx, asset_ids)` | 给了 `asset_ids` 只查这几款的行（`_changes` 本来也只用这些款） |

测试 `tests/test_sync_read_once.py::test_writing_selected_rows_resolves_days_once`：两份「选中的款」时 `write_now([一款])` 整表读素材 1 次、不调 `place`（改前 2 次）。D2 剩下的（同步进程写表时还会 `kick` → `has_sync_work`，`books.prepare` 不续租约）还没改。

## 怎么核对效果

- 每轮耗时：`logs/table-all-*.log` 的开始时间到写完时间（第 1 节的算法）。
- 分阶段：同样用宿主机 py-spy 只读附着一轮（`/work/tmp/table-sync-prof/record.sh`、`analyze.py`），对比改前改后每一步的分钟数。

## 不做（这次）

- 用户 12-21 定：那一次只排查、出方案，不改同步逻辑。
- 12-22 用户定 A0、A、B 三项「全部都要改」；C、D、D2、E 不在这次，上线后看每轮耗时再定。
