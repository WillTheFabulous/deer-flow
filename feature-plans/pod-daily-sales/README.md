# 每日销量总结（pod-daily-sales）

[Last Updated: 2026-11-17]

## 目标

- 用户要求（2026-11-13）：在 POD 对话里加一个每日销量总结，包括每个店的销量、总销量、动销款、销量款的排名，每天晚上 0 点更新。
- 用户确认的两点（11-13）：
  - 0 点主动推，平时也能在对话框里随时问。
  - 0 点时最后半小时的订单常还没同步进来：0 点开始等，等 mooya 订单同步过了 0 点再发，最晚 01:00 照发。
- 2026-11-17 用户反馈对话框里问的销量偏少，要查时间节点对不对、更新及不及时。查明：
  - 时间节点没问题，按北京时间 0–24 点、下单时间归日。
  - 慢在妙手：它每天只从 Temu 拉两批单（约 0–1 点、6:30–8 点），mooya 拉单游标过了零点时，前一天 7 点以后的单常还没进妙手。
  - 0 点推送因此偏少：11-13 推 48 件（实际 107），11-14 约 46 件（实际 116），11-16 推 42 件。
  - 用户定：**等这一天的单到齐再推**（通常早上 7–8 点，最晚 10:00 照发并写明不全）；没选「0 点初版 + 早上定稿」两张，也没选固定 9 点。

## 口径

- 数据：mooya 订单明细 `temu_order_lines`（妙手订单同步，每 `TEMU_ORDERS_MINUTES` 30 分钟一次），和底账监控列同一套口径。
  - 一天 = 北京时间 00:00–24:00，按下单时间归日。
  - 销量 = 没取消的件数（售后不扣）；单数按订单号去重。
  - 动销款 = 那天有单的款；新动销 = 这一款第一笔没取消的订单就在那天。
- 每店：`temu.listed.clients` 每个客户端（deerflow = 流水线款，ai_temu = 精作款）各问一次，按妙手店铺 `shopId` 合并成一家店，没单的店也列 0 件。
  - 同一个妙手店铺里认不出货号的明细，两个客户端都会报，按 `shopId` 只算一次；算进店和合计，不进排名。
  - 一单里同时有 FLR 和 FLRP 的，单数两边各算一次（少见，不处理）。
- 排名：件数 → 单数 → 货号，列前 `top`（10）款，其余一行「另 N 款共 M 件」；新动销标出来，老款写累计件数。
- 数据覆盖到哪（2026-11-17）：卡片最后一行写「妙手订单进到 MM-DD HH:MM 下的单」，即 mooya `ordersThrough`，已配店铺里最新一单的下单时间。
  - 过去的一天：齐了写「这一天的单已到齐」；没齐写「这一天的数还不全；妙手每天约 0 点后、早上 7 点前后各从 Temu 拉一次单」。
  - 今天的卡：标题写「今天 11-17（妙手订单进到 07:02）」。
  - 老 mooya 没有这个字段时，仍写「订单同步到几点」。

## 实现

- **mooya**（零迁移，`/prod_data/mooya_tool_collection`）：
  - `services/temu_listing/monitor.py`：`day_window` / `orders_synced_at` / `orders_through` / `daily_sales(db, tenant_id, day)`。只读库、不调妙手。
  - `complete`（2026-11-17 起）要两条都过次日零点：订单增量游标 `since`（`ordersSyncedAt`），和已配店铺里最新一单的下单时间（`ordersThrough`）。妙手里进来过次日下的单，才说明它零点后拉过一批。
  - `api/service_temu.py`：`GET /api/service/v1/temu/sales/daily?date=YYYY-MM-DD`；`api/service_api.py` 的 `_SCOPE_PREFIXES` 登记到 `temu.ledger`。
  - 断言 `backend/scripts/assert_temu_sales_daily.py`（挂 CI）。接口说明见 mooya `DEPLOYMENT.md`「API 端点」和 `feature-plans/temu-listed-monitoring/README.md`。
- **deer-flow 引擎**（`skills/public/pod-blanket`）：
  - `mooya.Client.temu_sales_daily(day, timeout=)`。
  - 新 `scripts/podflow/daily_sales.py`：`settings` / `resolve_day` / `fetch`（合并）/ `view` / `card` / `build` / `send_to` / `send_all` / `run_schedule`。
  - `digest.run_schedule` 末尾调 `daily_sales.run_schedule`（出错写 `daily_sales_error`，不挡别的）；`digest.settings_text` 开着时加一句。
  - `cli.py`：`report sales [--date] [--card] [--to-me | --send-to] [--notify]`、`ui sales [--date]`。
  - 配置 `notify.daily_sales {enabled, at: "00:00", wait_until: "10:00", top: 10}`：代码缺省关、样例开、测试夹具关（`wait_until` 2026-11-17 前是 01:00）。
  - `fetch` 各客户端的 `ordersThrough` 取最早的，有一边没给就为空；`_sync_note` 出卡片最后一行；等待时 `waiting: 这一天的单还没到齐`，带 `ordersThrough`。
- **网关 fork**（`backend/app/channels/fork/pod_cards.py`）：
  - 快捷查询 `_QUICK_SALES_RE`：单聊只发「（查 / 看看）+ 日期 + 销量 / 单量 / 订单量 / 销售量 / 出单量（总结 / 汇总 / 情况 / 日报 / 数据）」或「日期 + 卖了多少（件 / 单）」，调 `podctl ui sales --date=<那一天>` 回引擎的卡。
    - 日期：昨天 / 今天 / 前天、周X / 星期X / 礼拜X / 上周X、11-12 / 11月12日 / 2026-11-12，不写是昨天。
    - 句尾可带「看看 / 看一下 / 呢 / 怎么样（了）/ 如何 / 多少 / 是多少 / 有多少」和问号（2026-11-17 起：之前「11-16销量看看」落到人设，人设复述了旧数）。
    - 带货号的、问排名的、「明天 / 下周」照旧交给人设。
  - 工作台「销量」按钮（`pod_sales`）：昨天那张。
- **引擎** `resolve_day`（2026-11-17）：「周X」= 今天或之前最近的周 X，「上周X」= 上一个自然周（周一起算）的周 X，「日」「天」都是周日。
- **人设**（`deploy/fork/agents/pod-blanket/SOUL.md`）：自然语言问销量时 `podctl report sales --date … --to-me`，再用一两句话总结。**每次都重新跑**，不拿对话里之前的数回答（「查一款」的 `lookup` 同样）。

## 关键决策

- **按天汇总放在 mooya 算**：deer-flow 只镜像了每款的累计数，拿累计数相减算不准（底账拉取有间隔、取消会让累计数变小、第一次没有基线）。订单明细只在 mooya 库里。
- **等同步看接口的 `complete`**，不看 `ok_at`：`ok_at` 只说明同步跑过，`since` 才是增量翻到的时刻。
- **2026-11-17 用户定：快捷查询多认说法 + 人设每次现查**：起因是 18:50「11-16销量看看」没被快捷查询认出，人设没调用工具，直接复述了 01:14 的 42 件（实际已补到 102 件）。两处都改。
- **2026-11-17：「到齐」由 mooya 判**：`since` 过了零点也不够，要妙手里已经有次日下的单（`ordersThrough`）。
  - 妙手开放接口没有触发妙手从 Temu 拉单的接口，只能等它那两批。
  - 增量按妙手自己的修改时间筛（`gmtModifiedFrom/To`），不会漏单，只是来得晚。
  - deer-flow 只认 `complete`，不自己再判。
- **先记再发、发失败不重试**：和动销报告同一纪律，避免每分钟刷屏；租约 `daily_sales.send` 防两个定时器同时发。第一次打开只记下，从下一天开始发。
- **mooya 一个客户端都读不到**：重试到 `wait_until` 后 2 小时再放弃这一天；读到一部分，到 `wait_until` 照发并写明哪边没读到。
- **每个客户端一次请求最多等 15 秒**：网关给 `tick --auto` 的时间有限。
- **随时查不动定时那一路的 meta**；`--notify` 也不动。

## 部署与回退

- mooya 先上 5175（deer-flow 的 `mooya.base_url`），排空后热拷三个文件 + gunicorn `kill -HUP 1`；deer-flow 遇 404 当「mooya 还没上这个接口」。5173 不需要，下次整体重建带上。
- deer-flow 引擎按 `.pod-temu-NOTE.md` 的副本流程拷上线，线上 `podflow.yaml` 加 `notify.daily_sales`。
- fork 文件拷进主目录（热重载），人设整份重装。
- 回退：`notify.daily_sales.enabled: false` 只停定时推送；随时查留着。
- 2026-11-17 那次：mooya 只上 5175（`monitor.py` / `service_temu.py` 热拷 + HUP）；引擎按副本流程拷入（`.pod-salesthrough-wip`），线上 `wait_until` 改 10:00；人设整份重装；`.env` 加 `DEER_FLOW_DATE_TIMEZONE=Asia/Shanghai` 后 `--force-recreate gateway`。回退：`wait_until` 改回 01:00 即回到 0 点发（mooya 新的 `complete` 下 01:00 照发会写明不全）。
