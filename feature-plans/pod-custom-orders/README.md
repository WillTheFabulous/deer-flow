# 定制订单出图（pod-custom-orders）

[Last Updated: 2026-11-30]

## 目标

- 用户要求（2026-11-30）：在 deer-flow 的飞书 POD 单聊里做定制订单功能。发货号、定制内容和尺寸，deer-flow 返回这款的定制成图。
- 用户定的分工：mooya 出一个服务接口，用「智能重绘 · 焕新版」里的直接编辑改图；deer-flow 只负责聊天、找图、按尺寸裁、发图；mooya 热更 5175。
- 范围：改字（名字、字母、短语）、换照片（客户照片换进图案里的照片位置，可同时改名字），另出一张效果预览图。
- 照片定制：照片和「定制 货号 尺寸」放在同一条消息里发（用户选的），不改只发图的快速登记（`pod_intake`）。

## 口径

### 怎么要

- 纯文字：单聊发「定制 货号 尺寸 内容」，货号和尺寸先后不限。网关快捷命令直接调引擎，几秒回「在做」，不经过人设。
  - 以「定制」开头却缺货号或尺寸，回用法说明；没有货号也没有尺寸的句子（「定制款有哪些」）照旧交给人设。
  - 内容去掉「内容：」「名字：」这类标签和首尾标点，大小写照客户写的。写成「BUDDY=EMMA」指明把图里的 BUDDY 换成 EMMA。
- 带照片：图文一起发给人设（带着上传路径）。人设调 `podctl custom make <货号> --size … [--text 名字] --photo <路径> --to-me --detach`。这张照片不是参考图，不登记、不拆解。
- 尺寸只认毛毯的四个规格：30x40 和 60x80 是 3:4，40x50 是 4:5，50x60 是 5:6。宽高写反也认，其他尺寸报错。

### 找图

- 货号走 `lookup.resolve_code`：各店都认，不分大小写，没上架的也认（含被判成定制款、上架失败的）。
- 图案原图：
  - 已上架的款同规格图，用 `listed_table.pattern_file(original=True)`：流水线款读 `pattern_path`，精作款问 mooya 要原文件；
  - 没上架的流水线款用 `scenes.pattern_path`（mooya 改过字的那张优先）。
- 效果图底图：
  - 已上架的款用商品主图原图（新 `listed_table.main_image`；`_main_image` 缩略图改成在它外面套一层）；
  - 没上架的、或主图没了的，用最近一套套图交付清单的第一张场景图（老套图没有清单时取 `scene_images` 排第一的场景图）；
  - 都找不到时只出生产图，卡片写效果图没做成。

### 改图（mooya 直接编辑）

- 接口 `POST /api/service/v1/direct-edit`（令牌用 `mooya.submit_client`，即 `pod-blanket-deerflow` / 租户 `ai_temu_deerflow`）。
- mooya 先用焕新版的自由策划出一个方案，再出一张，成图尺寸同底图；模型缺省 GPT Image 2.5 Flare（high）。结果进生成历史并计费。
- 每单调两次，图案和效果图底图各一次，两个线程同时调。等的时候放下数据库连接，线程里不碰数据库。
- 意图（中文，自由策划据此写英文提示词）：
  - 文字：只换内容，沿用原来的字体、字重、颜色、描边、阴影、大小、弧度和位置；拼写和大小写严格照写；其余不增不删。
  - 照片：把图案里的照片换成参考照片里的主体，相框位置、大小、形状、边缘处理和画风不变；给了名字就一起换。
  - 效果图：前面加一句这是商品图，只改毯子印花里的定制内容，褶皱、透视、光影和画面里其他东西不动。
- 文字核对：要印的字 mooya 出完读回来核对，对不上就带着读到的字重出一次；效果图不核对。结果记 `check: {expected, read, ok, attempts}`。
- 重试：连不上 / 5xx 再试一次，4xx 不重试。

### 裁尺寸、存、发

- 生产图交叠线逐档裁切（同规格图，`crop-line-fit` 只送订单那一个比例，`keep_tolerance: 0`）。照 plan 裁、拉到精确比例、不放大。
  - 回包校验同规格图（`size_packs._check_plan`），外加判档失败、尺寸对不上。
  - 判档失败、回包不合格、连不上（再试一次后）都按拉伸兜底。
- 输出 JPG（`pattern_jpg.quality`，4:4:4）：
  - 文件名「货号_定制_50x60.jpg」「货号_定制_效果图.jpg」；
  - 存 `exports/custom-orders/`，传 OSS，签 `table.link_days` 的下载链接，然后删本机副本；
  - 传不上就留本机（已登记，后台同步再传），这一次卡片上不给链接。
- 只发给要图的人：
  - 一张「定制成图｜货号 尺寸」：内容和比例、怎么裁的、文字核对、两张缩略图、「下载成图」「下载效果图」，后面跟两个文件；
  - 核对没过的卡片是橙色，写「请人工看一下再用」；
  - 效果图没做成不挡生产图；
  - 整单没做成发红色「定制成图｜货号（没做成）」，写原因。

### 记录与后台

- 新表 `custom_orders`（只加表）：编号 CO…、货号、素材、尺寸、类型、内容、照片存储路径、要图人、发给谁、状态（queued → running → done / failed）、生产图 / 效果图存储路径、核对结果、明细、时间。
- `podctl custom make` 记一单，`--detach` 一单起一个后台 `podctl custom run CO…`（kind `custom`）。
- 后台按拉起先后排队，同 memguard 的对话框规格图：
  - 前面在做的不到 2 单、内存够（`batch.memory_guard` 的 `chat_ratio`）才开始；
  - 排队最多等 1 小时、等内存最多 10 分钟，到了照做；
  - 做过的（done / failed）不重做。
- 查看：`podctl custom show [CO…|货号]`。

## 关键决策

- 2026-11-30 用户定：mooya 出服务出口、用焕新版直接编辑；deer-flow 只聊天找图、按尺寸裁、发图；热更 5175；范围是文字 + 照片 + 效果图；照片和这句话同一条消息；上线后拿几个定制款试跑给他看。
- 文字读回核对是计划里加的质量兜底（用户没反对），核对没过照样发、卡片提醒人工看。
- 后台并发照 memguard 的写法（按拉起先后、看内存），不另起租约空位。
- 生产图不放大到印刷 dpi，和规格图一样保持原分辨率。

## 这一版不做

- 照片单独发（用户选了图文同一条消息）。
- 原图没有文字的款加字。
- 从订单里自动读定制信息。
- 没上架的精作款（图案在 mooya 交付包里，deer-flow 拿不到）。

## 改动位置

- mooya：`backend/services/service_direct_edit.py`、`api/service_api.py`（`/direct-edit`、`_read_upload`）、`services/service_clients.py`（scope `direct_edit`），断言 `scripts/assert_service_direct_edit.py` / `assert_service_api.py`。
- 引擎（`skills/public/pod-blanket`）：新 `scripts/podflow/custom_orders.py`；`mooya.py`（`Client.direct_edit`）、`listed_table.py`（`main_image`）、`db.py`（表 `custom_orders`、编号 CO）、`bg.py`（kind `custom`）、`cli.py`（`custom make / run / show`）；测试 `tests/test_custom_orders.py`、`tests/conftest.py`（假 `/direct-edit`）；SKILL / usage / guide。
- 网关：`backend/app/channels/fork/pod_cards.py`（`QUICK_CUSTOM`、`parse_custom_request`、`_pod_custom_reply`），测试 `backend/tests/test_channels_fork_pod.py`。
- 人设：`deploy/fork/agents/pod-blanket/SOUL.md`（「收到图片」例外 +「定制订单」一条）。
