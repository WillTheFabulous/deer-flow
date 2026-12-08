# POD 毛毯每周选款表 + 锁住的模板（pod-weekly-books）

[Last Updated: 2026-11-06]

## 目标

- 知识库 Deerflow 根目录专门放一本模板表格，锁住修改权限，选款表的样子（「看图」封面效果等只能在飞书里设的）都在它里面设一次。
- 以周为单位出新的选款表：每周一本，周表格里每天一个文件夹，每个文件夹有当天的候选表、当天的「选中的款」和单独的「已归档」子文件夹。
- 本周（10-26 起）的任务搬进本周的新表格；之前的留在旧表格照常用。

## 结构

- 「POD 选款表模板（勿改）」：三张模板表「选中的款模板」「候选表模板」「已上架的款模板」，没有记录。开着高级权限，「编辑者」角色三张表只读；可管理的人（用户和程序）照样能改。
- 「POD 选款表 W44（10.26–11.01）」：一周一本（周一到周日），这周第一次要建表时从模板整本复制（知识库节点复制）。
  - 「模板」文件夹：带过来的三张模板表；这周的新表从它们复制。编辑者只读（2026-11-04）。人只改根目录那本，封面从下一本周表格生效；可管理的人仍能改这份副本，改了只影响这一周之后新建的表。
  - 「10-26 周一」文件夹：那天上传的任务的候选表、「10-26 选中的款」、「10-26 已归档」子文件夹；那天第一次要建表时才建。
    - 2026-11-03 起再按上传人分一层：「张三 10-26」文件夹放这个人那天传的图的候选表，旁边并排一个他自己的「张三 10-26 已归档」（2026-11-05 起，`table.uploader_folders`，见下面「按上传人分文件夹」）；「选中的款」和当天的「10-26 已归档」（只放认不出上传人的）还在当天这一层。
  - 「已上架的款」：每本一张，按上架日期归周。
- 「POD 毛毯选款表」（旧）：10-25 及以前上传的任务，什么都不变。

## 规则（用户 2026-10-29 定）

- 任务归属看上传日期（Asia/Shanghai）：候选表、选中的款都进那天的文件夹，以后继续裂变、补选也还在那天（`day_rule = upload_day`）。
- 本周搬：10-26 起上传的 S16–S27 搬进 W44；更早的留在旧表格（`old_data = this_week`）。
- 搬完核对无误后删掉旧表格里这 11 张候选表和「选中的款」里的 76 行（`old_tables = delete`）。
- 「已上架的款」每本周表格一张，只放这周上架的（`listed = weekly`）。
- 模板由程序锁：用户在开放平台开 `base:app:read / update`、`base:role:read / update`、`wiki:node:create` 并发布（`template_lock = grant_scopes`）。
- 人在旧「选中的款」里自己加的「使用情况」「下载情况」不进新表（`cols = drop`；本周 76 行这两列全空，值留在 JSON 备份里；下载情况由程序的「下载确认」管）。

## 实现要点

- `podflow/books.py`：命名与归属（`seed_places`，第一次用到时定、之后不变）、模板表格（建 / 锁）、周表格（复制 / 高级权限留着：编辑者对三张模板表只读、其余表可编辑 / 模板表挪进「模板」文件夹 / 订阅事件）、天（文件夹 + 嵌套的已归档 + 当天的「选中的款」）、`status`；业务库表 `table_books` / `table_days` / `seed_places` / `table_places` / `listed_books`。
- `podflow/table_registry.py`：程序在周表格里建的表登记 app_token，候选表各接口按 table_id 拼路径；按份同步「选中的款」时的 contextvar 过滤（`mine`）。
- `feishu_table.sync` 按份同步「选中的款」（旧表格一份 + 每天一份）；`candidates._ensure_table` 归到某天时从那本周表格的候选表模板复制进那天的文件夹；`_sync_shelf` 挪进 / 挪回那天的文件夹；`control_event` 按 table_id 认是哪一份「选中的款」、哪本表格的候选表；`downloads` / `listing` / `temu` / `scenes` 按份读写；`listed_table` 按上架周写进那本周表格。
- `podflow/week_migration.py`（`podctl maintenance migrate-week --week 2026-W44 [--dry-run] [--keep-columns]`）：读回人填的 → JSON 备份 → 建周表格和那几天 → 业务库里指向旧行的记录清掉、归属改到那天 → 新候选表照业务库重写（含已定的行和预留行）→ 同步 → 搬人填的格子 → 逐格核对 → 删旧表、旧行。持有迁移租约，巡检回读和记录变更事件这期间先不处理；每步记在 meta `books.migrate.<周>`，重跑接着做。重写的候选表行 50 行一批建；一批报错重试一次；重跑时重建过的任务也再过一遍补缺的行；核对前删掉新候选表里业务库不认识的行（报错的那一批飞书那边可能已经建了）。
- 开关 `table.weekly`（默认关，搬完再开）、`table.weekly_since`（缺省 2026-10-26）；`podctl table books [--lock]`；`table galleries` 列出模板表格、每天的「选中的款」、每张候选表和「已上架的款」的「看图」。

## 按上传人分文件夹 + 表名写出图进度（2026-11-03，用户定）

- 表名前缀（`candidates.mark_for`）：还有确认过的方向没出完 →【未出完】/【未出完·已选N张】；都出完 →【已出完】/【已出完·已选N张】；出完、点过「选款完成」、没有待选 →【已出完·选款完成】。取代【已选N款】【选款完成】【有新图】。
- 上传人：`seed add` 从上传路径 `users/<账号>/threads/<会话>/user-data/uploads/` 取会话，在渠道会话表 `channels/store.json` 里找这个会话的飞书 open_id（不连 DeerFlow 主库：沙箱子进程没有 `DATABASE_URL`）；手工登记 `--uploader feishu:ou_…`。名字先看 `table.uploader_names` 手填，再取飞书通讯录（应用身份 `contact:user.base:readonly`；只开 `contact:contact.base:readonly` 时回 200 但没有姓名）。
- 放表：有上传人、名字拿得到 → 当天文件夹下「张三 10-26」文件夹；名字拿不到 → 先放当天文件夹，名字拿到后补挪（`_placeable` 看 `uploaders.waiting`：名字已存下也算，11-05 修了「名字在别的日子取到后这一天的表不挪」）；调出回上传人文件夹；同一天同名的后来者加 open_id 末四位；人删了文件夹下次重建。
- 文件夹名带日期（2026-11-05）：同一本表格里文件夹不能重名（不同父文件夹也不行，重名建文件夹飞书报 800010106 validation_error），一周里同一个人每天一个。11-05 之前建的 5 个没带日期（10-26 / 11-02 盘帅、10-28 韦笑、11-03 刘鸿宇 / 王小雪），飞书没有改文件夹名的接口（PATCH / PUT 都 404），就留着。
- 归档按人分（2026-11-05 用户定，并排放也是用户定）：归档的候选表进他自己的「张三 10-26 已归档」，和「张三 10-26」并排在当天文件夹里（多维表格的文件夹只能套两层，建在「张三 10-26」里面报 800010107；`books.person_archive_folder` / `move_archive`，id 记在那天 `people[open_id].archive_folder_id`），调出回「张三 10-26」；认不出上传人的才进当天的「10-26 已归档」；名字暂时拿不到时先进当天的、记进 unplaced，名字到了补挪。
- 范围：2026-11-03 定的是只管上线后登记的、已有的表不挪；2026-11-05 用户改为老任务也按人放：`seed uploaders backfill` / `seed uploader` 补登记上传人后 `books.queue_people` 把它们在周表格里的候选表（在用的、已归档的）排进 unplaced，下一次表格同步挪；`podctl table people [--dry-run]` 把周表格里认得出上传人的都排一遍（挪到已经在的文件夹飞书照样返回成功，11-05 实测）。10-26 之前旧表格里的不动。
- 代码：`podflow/uploaders.py`；`books.person_folder` / `person_folder_name` / `person_archive_folder` / `home_folder(archived=)` / `move_home` / `move_archive` / `queue_people` / `_place_people`；`candidates._sync_shelf` 归档调 `move_archive`；`candidates.name_marks` / `mark_for`；业务库新表 `seed_uploaders` / `uploaders`（只加表）；开关 `table.uploader_folders`（缺省开）、`table.uploader_store`。

## 选款表按人打开（2026-11-06，用户定）

- 规则：点「选款表」的人落到这周周表格里他自己的候选表——他这周最近一次上传那天（`today = latest_upload_day`）；那天有几张时给还有待选的里最早上传的那张，都选完了给最晚上传的那张，带「待选」视图，已归档的不算。这周没上传过图落今天的仪表盘（`landing = own_candidates`）；都没有退回原来的今天「选中的款」/ 周表格。没开 `table.weekly` 时照旧。
- 范围（`scope = all`）：工作台和已选款卡的「选款表」按钮（网关每次渲染带点卡的人）、套图出完卡（推送卡没有点的人，按 `notify.feishu.receive_id` 那个会话的人）、机器人回复里给的链接（`table status` 读发消息的人，环境变量 `DEERFLOW_CHANNEL_USER_ID`）。已发出去的卡片链接不变，刷新后换新。
- 代码：`podflow/table_links.py`（`selection(ctx, viewer)` → `{viewer, seed_id, day, url, kind}`、`selection_url`、`notify_viewer`）；`ui.dashboard` / `ui.gallery` 的 `viewer`；`podctl ui dashboard|gallery`、`table status` 的 `--viewer feishu:<open_id>`（`table status` 另给 `url_for`、`selected_url`）；网关 `pod_cards._viewer_args`。测试 `tests/test_selection_link.py`、`backend/tests/test_channels_fork_pod.py::test_table_link_is_for_whoever_is_looking`。

## 周表格写满自动续本（2026-11-23，用户定）

- 起因：一本多维表格的数据表 + 仪表盘 + 文档最多 300 个、文件夹最多 100 个（飞书帮助中心「多维表格常见上限」）。W47 在 295 张表 + 5 个仪表盘时，复制数据表报 `800080105 unsafe_operation_blocked: The base has reached a block count limit`：11-20 周五下午 S706 起、11-21 / 11-22 两天的候选表都没建出来（79 张参考图、三千多条候选），11-21 / 11-22 的文件夹也没建成。每个工作日 60–100 张、一张一张候选表，每本周四五就会写满。
- 用户定：还是每周一本，快满时自动续一本（不改成每天一本）；卡住的那批等续本做好后按原上传日放进续本（不挪进 W48）。
- 规则：
  - 一周可以有几本：第一本 `book_id` 就是周（`2026-W47`），续本 `2026-W47-2`「POD 选款表 W47（11.16–11.22）续 2」，同样从模板整本复制、锁模板、订阅事件、给 `share_edit` 的人可编辑。
  - 新的一天（`ensure_day`）放进这一周最后一本没满的（`open_book`）：用块接口数它的用量（不传 `parent_id` 列出全部块：table / dashboard / folder / workflow；folder、workflow 不占块数上限），剩下的不够 `table.book_limits` 里一天的余量（缺省块 120、文件夹 15）就标满（`full_at`）、续开下一本。数不出用量时照旧用它。
  - 已经建在某本里的那一天，复制候选表报写满：标满那本，剩下的候选表进续本里的「11-20 周五（续）」（归档进它里面的「11-20 已归档（续）」，上传人文件夹也建在它下面），记在那一天的 `parts[续本]`；当天的「选中的款」还在原来那本（只写行、不占块）。
  - 那一天的「选中的款」复制时就写满了：标满，原来那本里建了一半的文件夹记进 `abandoned`（空文件夹要人在飞书里删，接口改不了也删不了文件夹），在续本里整天重建。
  - 挪表、归档、调出、补挪上传人文件夹都按表所在的那本找家（`home` / `part_of_table`）：文件夹只能挪进同一本里的。
  - 仪表盘建在那天的文件夹所在的那一本；续本有自己的「看板数据」「看板构成」（仪表盘只读得到同一本里的表），一天的数写进这几周的每一本。「已上架的款」照旧在一周的第一本。
- 一起修的：飞书 token 进 `Client` 时只取一次，表格同步跑一两个小时会过期（11-21 起报 99991663，11-21 / 11-22 的文件夹第一次就是这样没建成）：剩不到 5 分钟先重取，接口回 99991661 / 99991663 / 99991668 重取一次再调。候选表逐行建表的循环里，同一张参考图这一轮建表失败一次后别的行直接记同样的错（W47 写满后每轮 3,580 行各复制一次，同步从 7 分钟拖到一两个小时）。
- 代码：`podflow/books.py`（`week_of` / `part_no` / `part_id` / `parts` / `is_full` / `mark_full` / `limits` / `usage` / `has_room` / `open_book` / `overflow_home` / `home` / `save_home` / `homes` / `part_of_table` / `_abandon`，`ensure_book(bid=)`、`ensure_day`、`ready_day`、`copy_candidate`、挪表和上传人文件夹各函数带 `part`）；`candidates._ensure_table`（撞上限标满、换续本再复制一次）和 `_add_rows` 的本轮失败缓存；`dashboard._place` / `with_parts`；`doctor` 的「这一周的周表格用量」；`feishu.Client` 的续期与重试。测试 `tests/test_book_parts.py`（假飞书 `bitable_block_limit`、`feishu_token_invalid`）。

## 精作款周表格（2026-10-31，`temu.listed.crafted`，用户定）

mooya 上做的款（1店 / 2店：mooya 底账里客户端 `ai_temu` 的行）不进「已上架的款」，单独放「精作款」周表格；「已上架的款」只放这条流水线上的款（10-31 时只有 3店 / 4店；2026-11-02 起 1店 / 2店的自动化款 FLRP / JUHP 也在这里，有 1店 / 2店视图——按 mooya 客户端分，不按店铺）。

- 结构：知识库根目录一个「精作款」节点（文档，只当目录），下面放锁住的「精作款模板（勿改）」（一张「精作款模板」：列照「已上架的款」，视图 全部 / 1店 / 2店 / 看图）和每周一本「精作款 W44（10.26–11.01）」（整本复制，模板表挪进「模板」文件夹）；周表格里每天一张表「10-26 周一」（从「精作款模板」复制，挪到根目录）。
- 规则：按上架日期（Asia/Shanghai）登记到那一天，定了不变（`crafted_places`）；历史全部按周、按天进各自那一周（W30–W44，约 60 天）；人填的列、改标题和「已上架的款」一样写回 mooya。
- 模板要人在「看图」里设封面效果（接口改不了）再 `podctl temu listed crafted lock`；锁上之前精作款的新行哪里都不写。
- 迁移 `podctl temu listed crafted migrate [--dry-run]`：删精作款在「已上架的款」里的行（500 一批），旧表格那张只剩精作款（人也没加行）时整张删，周表格那张删 1店 / 2店视图；按日期先后建好各周、各天；之后 `temu listed sync --batch N` 写行。还在「已上架的款」里没迁的行照旧在那边，不会写两份。
- 代码：`podflow/crafted.py`；`listed_table.place` 给 `crafted:<day>`，`_meta` / `_places` / 写行 / 回读 / 视图 / 店铺选项同一套代码（精作款的表只有 1店 / 2店）；业务库表 `crafted_books` / `crafted_days` / `crafted_places`；`books.lock_tables` 两边共用。

## 线上实测结论（2026-10-29）

- 知识库节点整本复制：视图 id 不变、封面效果跟着走；高级权限也跟着复制（复制件要关掉）；复制是异步的，复制完之前接口报 1254036「Bitable is copying」，要等。
- 块接口 `parent_id` 能在文件夹里建文件夹；新建的多维表格自带 Dashboard / Workflow 块，复制时一起带过来（不碍事）。
- 飞书多维表格单条写（新增 / 删除一行）一次 3–4 秒（旧表格、周表格都一样），`batch_create` 二十行也约 3 秒：成批重写要用批量接口。偶发 1255002 RpcError。
- Base v3 角色接口：返回的 `data` 是 JSON 字符串，列表里每个角色也是 JSON 字符串；系统角色 Editor / Reader 可以改。改角色是增量合并，`role_name` / `role_type` / `base_rule_map` 必带，表权限不是 `no_perm` 时 `view_rule` / `record_rule` / `field_rule` 要给全，少了报 code 1（没有 msg）。
