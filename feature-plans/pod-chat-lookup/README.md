# 对话框查款与规格图（pod-chat-lookup）

[Last Updated: 2026-11-12]

## 目标

- 用户要求（2026-11-12）：在飞书 POD 单聊里发任意一个货号或编号，回一张卡，写清这一款的图案、套图下载链接、动销销量和它在表格里的位置。
- 同一次提的第二件事：在对话框里用货号要规格图时，后台去做，做好把下载包发回来。

## 用户确认的口径（2026-11-12）

- 两个入口都要：
  - 单聊里只发一个编号，或「规格图 货号」：频道直接回卡片，不经过大模型。
  - 用自然语言问人设：人设调同一个命令，卡片发到本人单聊。
- 规格图只发给要的人，不发给动销接收人那五个人。

## 口径

### 认得的编号（`podflow/lookup.py` 的 `resolve`）

- 货号：已上架的款（`listed_rows`）、本机底账（`listed_products`）、领了号还没上架的（`store_listings`）。各店前缀都认，不分大小写，按库里的写法出。
- 素材 `IMG…`、任务 `S…`、套图 `SS…`、批次 `B…`。
- Temu 商品 ID（9–20 位数字）：先查「Temu 商品 ID」列（`temu_product_id`），再查底账 `monitor.platformItemId`。
- 前面带「查 / 查询 / 查查 / 查一下 / 找 / 找一下」也认。认不出的回「没找到」，并列出支持哪些编号。

### 卡片内容

- 货号卡（`product_view`）：
  - 基本信息：店、上架时间、Temu 状态、商品 ID、标题；来源是流水线（素材 + 任务）还是精作款。
  - 动销：首单、上架后几天出单、最近一单；累计 / 近 7 天 / 近 30 天的件数和单数，售后、取消。数据取底账 `monitor`。订单没同步的店写人填的销量，标「人填」。
  - 链接：图案（「下载图案」）、规格图（写拉伸还是裁切，「规格图案」；没做的提示发「规格图 货号」）、套图（流水线款「下载套图」，精作款「上架图包」）、所在表格（「打开表格」直达那一行）、候选表。
  - 附图案 JPG 缩略图。
- 素材卡（`asset_view`）：只上了一家店的转成货号卡；上了多家店的合成一张，按店各一行，链接是各店的「打开表格 货号」。
- 任务卡（`task_view`）：状态、出图 / 待选 / 选中 / 套图数、上传人；列出已上架的款（最多 10 款），每款一句话动销。
- 套图编号 `SS` 转到它的素材卡，批次编号 `B` 转到它的任务卡。
- 最多 6 个链接按钮。目标 5 秒内回完（实测线上每次 2–4 秒），只按单款查，不扫全表。

### 入口

- 频道拦截（fork：`backend/app/channels/fork/pod_cards.py` 的 `_pod_quick_command`，由 `feishu.py` 的 `_intercept_card_command` 调用）。四个条件都满足才拦：
  - 是单聊；
  - 这个单聊存的人设为空或是 `pod-blanket`；
  - 不是回复别的消息；
  - 整条消息去掉 @ 和空白后是下面两种之一：
    - 一个编号：1–8 个字母加 2–8 位数字，或 9–20 位纯数字，前面可带「查」；
    - 「规格图 / 规格图案 + 货号」，或「货号 + 的规格图」，前面可带「做 / 要 / 出」。2026-11-19 起货号可以写几款（空格、逗号、顿号、分号、斜杠、「和」、换行隔开）。
  - 没绑定账号的回绑定提示。查询调 `podctl lookup <编号> --card`，回复原消息。要规格图调 `podctl temu listed sizes <货号…> --deliver <open_id> --by feishu:<open_id> --detach`，马上回一句「在做 / 已经有了」；几款时一次调用，回一张卡一款一行。
  - 其余消息照旧交给人设；想跟人设讨论某个编号，多写几个字就行。
- 人设：`podctl lookup <编号> --to-me`，以及 `podctl temu listed sizes <货号> --to-me --detach --by <他>`。

### 规格图只发本人（`size_packs.deliver`、`digest.send_pack(targets=)`）

- 已经做好（ok）的直接发，不再问大模型。没做、没做成、没有图案、要换做法或重新判定的，现在做。
- 同一款同一时刻只有一个进程在做（租约 `size_packs.build:<货号>`，900 秒）：
  - 别的进程正在做时，对话框这一路等它做完，最多 15 分钟；
  - 不用重做的直接发它做的那份，要换做法的接着按要求重做；
  - 自动队列碰上对话框正在做的这一款，跳过，留在队里。
- 「重置成 queued」放在拿到租约以后（`build(requeue=True)`），免得清掉别人正在做的那份判定。
- 发的是一张「规格图案｜货号」卡加压缩包，只发给本人。没有图案或试了三次没做成的，发一张写明原因的卡，不带压缩包。
- `--detach` 拉起单独一类后台 `sizes-chat`（不挡新动销那一路 `sizes`），事件记一条 `size_pack_requested`（by / to / method / force）。
- 只认已上架的款（`listed_table.rows`），并且要开着 `temu.listed.sizes`。
- 一次几款（2026-11-19，`cli._deliver_many`）：最多 `size_packs.CHAT_MAX_CODES`（20）款，必须配 `--deliver` / `--to-me` 和 `--detach`。每款各查底账、各起一个 `sizes-chat` 后台、各记一条事件；不在底账的那款写进回话、不挡别的款；同一款写两遍（不分大小写）只做一次。

## 关键决策

- `--to-me` 读环境变量 `DEERFLOW_CHANNEL_USER_ID`。DeerFlow 给 IM 会话里的每条 bash 命令都带上它，飞书里就是发消息人的 open_id，`table_links.env_viewer()` 早已在用。所以没按原计划加 `uploaders.requester_from_path`，不用从沙箱路径反查会话。
- 对话框要的规格图走单独一类后台 `sizes-chat`，用每款一个租约和自动队列 `sizes` 互斥。没有沿用计划里「看 `building` 状态」的做法：租约能区分「正在做」和「卡死的 building」。
- 拦截只看这个单聊存的人设（`store.get_agent`）。为空时走飞书默认人设（`channels.feishu.session.assistant_id: pod-blanket`）；切到别的人设（如 cursor-agent）就不拦。
- 不新增 slash 命令，也不进 `KNOWN_CHANNEL_COMMANDS`，不碰上游的命令不变式。
- 2026-11-19（用户选「不追实时」）：王小雪、殷慧敏白天一款一款要规格图（11-12～11-19 共 38 次），因为白天出的单要到当晚 0 点后才进底账。不换订单来源，改成一条消息能要几款；款数上限只由引擎管，网关只认格式。

## 涉及文件

- 引擎（`skills/public/pod-blanket/`）：
  - 新 `scripts/podflow/lookup.py`；
  - 改 `cli.py`（`podctl lookup`，`temu listed sizes --deliver / --to-me`）、`size_packs.py`（租约、`deliver`、`CHAT_KIND`）、`digest.py`（`send_pack(targets=)`、没有图案的说明）、`bg.py`（后台标签）；
  - 新 `tests/test_lookup.py`；`tests/test_size_packs.py` 加 2 个用例。
- fork：`backend/app/channels/fork/feishu.py`、`pod_cards.py`，以及 `backend/tests/test_channels_fork_pod.py`（`TestPodQuickLookup`）。
- 人设：`deploy/fork/agents/pod-blanket/SOUL.md`。
