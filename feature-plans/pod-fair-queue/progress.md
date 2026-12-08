# POD 排队查询 + 按天按人公平排队 · 进度

[Last Updated: 2026-11-24]

## 当前阶段

2026-11-23 20:11–20:15 已上线（引擎 20:11:54、配置 20:12:00、网关 20:14:01、人设 20:14:47）。等用户在飞书里手测，以及开群 @ 消息权限。
2026-11-23 晚复查后两件跟进：21:48:57 线上 LLM 名额 6 → 10、工位 12 → 16（只改配置）；22:22:09 排队卡预计时间校准上线（`.pod-eta-wip` 7 个文件，人设一句 22:22:22 重装，见下）。

## 已完成

- **引擎**（`.pod-fairqueue-wip` → 和 18:17 batchrows 三方合并成 `.pod-fairqueue-merge`，conftest 0 冲突）：`fair_order.py`（新）；`state.claim_job` 新顺序 `day_person`（不设候选上限、联表取上传日与上传人、修改最先）；`worker` 缺省 day_person、写错按 day_person、传 `timezone`；`scenes._pass` 按 `submit_order` 交单（`scenes.queue_order`）；`queue_view.py`（新：按人 × 上传日汇总、速度曲线、预计时间、卡片、定时排队卡）；`cli` 加 `ui queue` / `report queue`；`digest.run_schedule` 末尾接排队卡、`settings_text` 写排队卡；`doctor` 两行；样例配置三项；conftest 默认关排队卡。备份 `/work/backups/pod-blanket-skill-20261123-201153-before-fairqueue.tgz`。
- **网关（fork 文件）**：`pod_cards.py`（`QUICK_QUEUE` / `QUICK_QUEUE_GROUP`、`_QUICK_QUEUE_RE`、`_pod_queue_view` / `_pod_queue_card`、工作台「排队」、`_card_action_pod_queue`）、`feishu.py`（传 `chat_type` / `mentioned`，群里排队不查绑定）、测试 3 加 1 改。备份 `/work/backups/gateway-20261123-201401-before-fairqueue`，热重载 20:14:21 完成、飞书重连。
- **人设**：SOUL「排队」一条，20:14:47 整份重装（旧的备份 `/work/backups/pod-blanket-SOUL-installed-20261123-201447-fairqueue.md`）。
- **配置**：`podflow.yaml`（备份 `podflow.yaml.bak-20261123-fairqueue`）`batch.queue_order: day_person`、`scenes.queue_order: day_person`、`notify.queue_report: {enabled: true, at: []}`；20:12:35 worker 交接，20:16:19 因 `queue_view.py` 补丁再交接一次。排队卡 meta 记成「2026-11-23 15:00」，21:00 起发。
- **测试**：新 `test_fair_queue.py` 12、`test_queue_view.py` 14；合并副本 SQLite 全量 1018 过；Postgres 121 + 65 过；引擎 26 项、网关 9 项变异全抓到；ruff 干净；SkillScan 与线上相同。
- **读回**：doctor「领取顺序」「套图交单顺序」都是 day_person；通知方式带「排队卡 10:00 / 15:00 / 21:00（队列空着不发）」；`podctl ui queue` 总览 / `--person=我` / `--chat <推送群>`（没有回调按钮）/ 别的群一句话都对；上线后新 worker 照常领任务。

- **复查与并发（11-23 晚）**：20:40 前后只读查——裂变每小时约 120 个（19 点那小时），LLM 6/6 占满、生图 2–8/8；过去 4 天全部 LLM 在途 1.5–50 个时 P06 单个请求都是每秒 42–52 token（10-27 那条「低于 50 就降」作废）；套图 5175 能用约 15 个生图名额、在途 14；网关容器 RSS 1.6–2G / 6G（其余是文件缓存，没有 OOM）。21:47 基线：最近 1 小时 193 个（19 点之后 P07 抽检少了，LLM 名额腾出来），LLM 5–6/6、生图峰值 8/8。21:48:57 改 `batch.workers: 16`、`batch.llm_concurrency: 10`（备份 `podflow.yaml.bak-20261123-llm10`，`/work/tmp/llm10-config.py` 按行改、yaml 读回除这两个值外全等）；doctor 工位 / 连接两项过（30 / 60，当时 8 条）；21:49:35 新 worker BG72439 接班，16 条工位、LLM 10/10 马上占满。
- **预计校准（`.pod-eta-wip`，底稿 = 21:51:38 的线上，含 cropfit）**：`queue_view.Speed.scale`（`_profile` 返回 5 项：最近 3 个整点不进钟点样本、除非那个钟点没更早的样本；截至现在 3 个一小时窗口里排满的那些实际 ÷ 预期，夹 0.4–2.5；没有真实样本时为 1）、`rate` 往快里修正时封顶到最快钟点或 recent、`job_speed` 当前速度走 `rate`、`set_speed` 带倍数、标题行 `_pace`、`RULE_TEXT`；二次大变化：`derive._sources` / `pending_seeds` / `typical_round` / `_small_statuses`（`due()` 结果不变），`_load_seeds` 多取 `MAX(updated_at)` 和二次方向个数（LEFT JOIN 去重的 `derived_rounds.batch_id`），`_history` 只数首轮，`_fission` 拆成 `_line` / `_finishes` / `_derived_items` 排两遍；卡片「二次大变化约 n 个待进队」、标题行总数、`groups[].derived_pending`、`fission.derived`。人设 SOUL 那句改成「再按最近 3 小时修正、二次大变化也算进去了」。
- **验证**：`test_queue_view.py` 14 → 20（倍数 / 封顶 / 样本排除、套图倍数、标题行、二次大变化占位 / 派生过或全失败不占 / 拆解中的图按首轮 + 二次）；变异 M27–M41 15 项全抓到（M33 第一次漏，补了「前面有更早那天的方向」才分得出首轮个数）；SkillScan 与底稿相同 8 项；线上库只读试跑：耗时 1.78 → 2.07 秒，裂变倍数 0.93、套图 1.4（今晚 19–21 点比前两晚快），二次大变化待进队约 336 个，刘鸿宇 / 王小雪 11-23 预计从 03:39 / 03:32 挪到 05:43 / 05:52。

- **预计校准上线（22:22:09）**：拷入前核对线上 = 底稿，备份 `/work/backups/pod-blanket-skill-20261123-222209-before-eta.tgz`；读回总览「排队 1,148 个方向（另有约 324 个二次大变化待进队）」、裂变倍数 0.97，刘鸿宇 11-23「二次大变化约 132 个待进队、预计明天 05:00 出完」，每张图一行也带二次大变化；22:22:44 worker 交接（BG72558，16 条工位）。

- **LLM 名额 10 一夜核对（11-24 03:25，`/work/tmp/llm10-monitor.sh`，只读）→ 保留 16 / 10**：每半小时出完方向 改前 20:00–21:30 是 85–109；22:00–23:30 是 100–129（这段图慢，T01 中位 90–105 秒、生图名额 8/8，LLM 只用一半）；00:00 起 155–175（每小时 310–350，前几晚同时段 12 / 6 是 210–253）。P06 中位 84–95 秒、每秒 46–54 token 不变；没有 429 / 5xx（P06 400 schema 4 个是老问题）；库连接 7 / 60；mooya 生图配额回到 24、在途 12。流式中途断开（`MidStreamFallbackError`：上游「model service is temporarily unavailable」「stream ended before the response was complete」）21–01 点约 0.5–1%，02 点 2.7%、03 点 6.3%，与负载无关（23 点 1,054 次只断 7 次），worker 会重试。
- **套图 22:00–01:30 变慢不是这次改动**：每半小时只出 3–11 套、单套中位 15 → 29 分钟；同一段 mooya 5175 套图流水线的 LLM 步骤（`pattern_showcase_analyze` / `baseline_qa` / `pipeline_text_audit` / `plans`，模型 `gpt-5.6-sol-high`）失败 42–54%，02:00 起 0 失败，套图同时恢复到每小时约 50 套。LiteLLM 报「Connection error」，根因是 httpx 解析上游（anyaigc）回包时遇到非 ASCII 的响应头（`_normalize_header_value` 里 `UnicodeEncodeError`），11-23 全天 10:31 起断续出现（12 小时 877 次）。属 mooya / 上游，已报给用户，这边没改。
- **预计核对（03:25）**：刘鸿宇 11-23 出完 1,108 / 1,204，现在预计 04:37（22:23 那张写 05:00，夜里比曲线快）；王小雪 11-23 现在预计 05:36（22:23 写 05:27：盘帅 11-23 的 956 个方向后来进队，同一天按人轮流分走一份）；裂变倍数 1.14（最近 1 小时 331）、套图 1.09；22:23 后派生了 27 轮二次大变化。

## 下一步

- 早上看刘鸿宇 / 王小雪 / 盘帅 11-23 实际出完时间和卡片预计（03:25 那张：04:37 / 05:36 / 07:34）；偏差还大再调（比如校准窗口改 2 小时、二次大变化进队等待按小时取）。
- 16 / 10 白天再看一天：流式中途断开占比（上游的事，持续超过约 5% 再考虑降到 8）、白天生图名额是不是一直 8/8（是的话 LLM 名额加了也没用，别再加）。
- 用户手测（见下）。
- 下一次有两个人同一天都在排时，核对 `job_claimed` 在人之间交替、套图交单按天按人（这次上线时裂变只有刘鸿宇 11-23 的 854 个方向在排，套图没有排着的）。
- 观察排队卡预计时间和实际出完时间的偏差（一两天），偏差大再调速度曲线（比如只取最近 2 天、或白天夜里分开取样）。

## 待手测

- 单聊「排队」「我的排队」「排队 盘帅」「盘帅的排队」几秒回卡；工作台「排队」按钮原地换卡，卡上「刷新」。
- 「排队的图什么时候出」这种句子交给人设，人设跑 `report queue --to-me`。
- 开了群 @ 权限后：推送群 @机器人「排队」回卡（只有链接按钮）；别的群回一句话。
- 推送群今晚 21:00 那张排队卡（两段队列都空着就不发）。

## 阻塞项

- 推送群 @机器人：要用户在飞书开放平台开「接收群聊中 @机器人消息事件」`im:message.group_at_msg:readonly` 并发布版本。
