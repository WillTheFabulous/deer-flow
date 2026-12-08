# 对话框查款与规格图 · 进度

[Last Updated: 2026-11-19]

## 当前阶段

2026-11-12 17:17–17:20 已上线：引擎 17:17:55，网关 fork 文件 17:18 / 17:20 热重载，人设 17:19 重装。等手测。底稿 `.pod-lookup-base` 是 11-12 16:18 的线上版本，上线时线上和它 0 差异。2026-11-19 加一条消息要几款规格图（见下一节）。

## 2026-11-19 一条消息要几款规格图（`.pod-sizesweep-wip` / `.pod-sizesweep-fork`）

- **起因**：11-12～11-19 对话框要规格图 38 次，全是王小雪、殷慧敏白天一款一款发；其中 29 次是系统当时还不知道出了单（妙手一天只从 Temu 拉两批单）。用户选不追实时，见 `feature-plans/pod-size-packs/progress.md` 同日一节。
- **改动**：
  - 网关 `pod_cards._QUICK_SIZES_RE` 认几款（`_QUICK_CODES` / `_QUICK_CODE_SEP`），`_pod_quick_command` 返回去重后空格隔开的货号，`_pod_quick_card` 一次调 `temu listed sizes A B C --deliver … --detach`；
  - 引擎 `temu listed sizes` 的 `code` 改 `nargs="*"`，`cli._deliver_many` / `_deliver_detached` 逐款起后台，回话一款一行；`size_packs.CHAT_MAX_CODES` = 20。
- **测试**：网关 `TestPodQuickLookup` 补 7 种多款写法、2 种不拦的写法，新 `test_several_size_requests_go_out_in_one_engine_call`；fork 三个文件 226 个通过。引擎 `test_chat_request_for_several_codes_starts_one_task_each`。
- **上线**：17:56:56 引擎、17:58:51 网关（17:59:03 热重载、17:59:11 飞书重连）、18:00:06 人设；线上目录 fork 三个文件 226 过。线上模块只读核对：「规格图 JUHP0531 FLow0290」「规格图 JUHP0531、FLow0290、Deer0175」「JUHP0531 FLow0290 规格图」都认出几款，「规格图 FLR0381 卖得怎么样」不拦。
- **待手测**：单聊发「规格图 A B C」只回一张卡（一款一行），后面每款一个压缩包、只有本人收到；夹一个不在底账的货号，其余照做。

## 2026-11-13 JUH0661 查不到：妙手人工上的款没进底账（补跑回填 + 提示写清原因）

- **起因**：用户 13:03、13:08 发「规格图 JUH0661」「规格图 JUH0640」，都回「不在已上架的款里」。
- **原因**：
  - 本机和 mooya 底账逐款对过，本机不缺；是 mooya 底账里没有这两款。
  - mooya 的发布记录表 `temu_publish_tasks` 里，2店 JUH0617–0661 中 41 款在 10-31 / 11-01 经妙手发布成功，JUH0720 在 11-05 发布。但没有上架单，也没有底账行。
  - 它们的交付包是 10-28 在 mooya 建的，没在 mooya 点「上架到 Temu」，是在妙手里人工上的。人工款只靠两个回填脚本进底账，10-30 跑过一次以后没再跑。
  - JUH0620、0641–0643、0662–0664 在妙手里没有发布记录，是没上架。
  - 1店（FLR）有发布记录、没上架单的是 0 个；本机 FLR 的缺号都是没用掉的号。
- **补跑**（`mooya-internal-backend-1`）：
  - 先备份 `/work/backups/postgres/mooya_temu_ledger_20261113_131856.dump`（三张表）。
  - `temu_listing_backfill.py --tenant ai_temu --store s2`：dry-run 和正式跑都是 42 款，正好等于有发布记录、没上架单的那 42 款，42 个都对上了交付包。s1 的 dry-run 是 0，没正式跑。
  - `temu_listed_backfill.py --tenant ai_temu`：dry-run、正式跑都是 42 款，0 出错（13:56）。mooya 底账 ai_temu 从 1883 款变成 1925 款，上架日期 10-31～11-05。
  - 脚本本身没改：外面包了一层（`/work/tmp/mooya_backfill_wrap.py`），让只读的妙手接口遇到 `httpGatewayTimeout` 等偶发错误时重试，并打印新记的货号。原因是第一次 dry-run 碰到一次网关超时就整体退出了：脚本不重试，这个错误码也不在 mooya 的临时错误清单里。
- **deer-flow**：13:57 拉到 42 款（ai_temu 1925）；`lookup JUH0661` / `JUH0640` 出货号卡；表格同步写进精作款 10-31 / 11-01 / 11-05 的表。
- **提示**（13:26 上线，`.pod-notfound-wip`）：认不出的货号 / 商品 ID，卡片多一行「已上架的款（mooya 底账）里没有这个货号：还没上架、写错了，或是在妙手里人工上的、还没补进 mooya 底账（找运维在 mooya 回填）」；「规格图」的报错改成同样口径。`test_lookup` / `test_size_packs` 15 个通过，ruff 干净。备份 `/work/backups/pod-blanket-skill-20261113-132602.tgz`。
- **用户定**：这次只补跑一次，不做自动定时扫描。以后人工上的款又查不到时，照 `DEPLOYMENT.md`「POD 快捷查询」的排查重跑。

## 已完成

- 口径已和用户确认（两个入口都要，规格图只发给要的人），见 README。
- 引擎：
  - 新 `lookup.py`；
  - `cli.py` 加 `podctl lookup`（`--card` / `--to-me` / `--send-to`）和 `temu listed sizes --deliver / --to-me [--detach]`；
  - `size_packs.py` 加租约、`build(requeue=)` 和 `deliver`；`digest.send_pack(targets=)`；`bg.py` 加 `sizes-chat` 的标签。
- fork：
  - `feishu.py` 的拦截挂接；`pod_cards.py` 的 `_pod_quick_command` / `_pod_quick_card`；
  - `TestPodQuickLookup`（4 个），已登记 fork 补丁清单；
  - `ruff format --check` 干净（`pod_cards.py` 两处并行，17:20 补拷）。
- 人设：`SOUL.md` 加「查一款」，要规格图（含换做法、重新判定）改用 `--to-me --detach`。
- 测试：
  - `test_lookup.py` 5 个；`test_size_packs.py` 加 2 个；SQLite 全量 846。
  - Postgres：`test_lookup` / `test_size_packs` / `test_brief_notify` 共 34 个通过。
  - 变异检查：引擎 11 项、fork 7 项全被抓到。补测试时发现并修好一个问题：换做法的请求碰上别人正在做时，原来会发别人做的那份。现在等它做完后按要的做法重做；「重置成 queued」挪到拿到租约以后。
  - SkillScan 和底稿一样（8 项）；线上网关的 SkillScan、fork 渠道、人设测试 380 个通过。
- 上线：
  - 备份：`/work/backups/pod-blanket-skill-20261112-171754.tgz`，旧人设 `/work/backups/pod-blanket-SOUL-installed-20261112-171924.md`。
  - 线上只读冒烟，`podctl lookup --card`：
    - FLR0381：精作款、有商品 ID 和动销，规格图「还没做」；
    - Deer0081：图案、套图、表格、候选表都有链接；
    - IMG06433：多店，「打开表格 FLRP0001 / JUHP0030」；
    - S246：任务卡。
    - 每张卡 1–3KB，有缩略图，每次约 3 秒。
  - `temu listed sizes XYZ0001 --deliver … --detach` 报「不在已上架的款里」，没有拉起后台。

## 下一步

- 待手测：
  - 单聊发 FLR0381 / IMG… / S…，看卡片内容和链接；
  - 发「规格图 FLR0381」，看是不是只有本人收到「规格图案｜FLR0381」卡和压缩包（动销接收人收不到）；
  - 群聊里发编号、回复一条消息时发编号，都不应该被拦截；
  - 跟人设说「FLR0381 卖得怎么样」，看它是不是用 `lookup --to-me`，卡片到本人单聊。
- 日志：`[Feishu] pod lookup reply sent` / `pod sizes reply sent`；后台 `podctl log` 看 `sizes-chat`。
