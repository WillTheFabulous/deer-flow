# POD 停单提醒与补发 · 进度

[Last Updated: 2026-11-27]

## 当前阶段

2026-11-27 18:51 线上已开，正停着：18:52:51 第一次运行认出停单（起点 11-22 06:58），「POD 订单停了」已发到推送群。等人在妙手 ERP 恢复拉单；单回来以后恢复卡、11-22～11-26 的更正卡、新动销汇总自动发出。

## 已完成

- **诊断**（只读）：mooya 库 3512 行，最新下单 11-22 06:58，11-23～11-27 一单没有；mooya `orders` 每 30 分钟成功、无错误；妙手 `packages(gmtModifiedFrom=11-22 15:00)` total=2（1店旧单）；六店 `gmtLastAuth` 仍是 11-24 13:34–13:40。11-09～11-22 mooya 收单批次固定在 0:00–1:00、6:20–8:00，正常最长隔 17 小时。
- **临时保护**：17:35 线上 `notify.sales.fresh_hours: 0`（备份 `podflow.yaml.bak-20261127-ordwatch`），18:54 删掉、回到 36。
- **引擎**（`.pod-ordwatch-wip`，底稿 `.pod-ordwatch-base` = 17:35:50 的线上）：新 `orders_watch.py`；改 `daily_sales.py`（三种状态、更正标题）、`digest.py`（`fresh_first_sale` 认 `in_gap`、定时器调用）、`doctor.py`、`cli.py`（`report orders`）、`mooya.py`（`temu_stores(timeout=)`）、`listed_table.py`（`table_link(share=)`）、样例配置、SKILL / guide / usage。18:51:54 拷入（`/work/tmp/ordwatch-deploy.sh`），备份 `/work/backups/pod-blanket-skill-20261127-185154-before-ordwatch.tgz`。
- **测试**：新 `test_orders_watch.py` 13 个、`test_daily_sales.py` 加 2 个（底稿上全红）；SQLite 全量 1081 过；Postgres 96 + 33 过；34 项变异全抓到；ruff 干净；SkillScan 与底稿相同（8 项）。
- **配置**：18:5x `notify.orders_watch: {enabled: true}`（阈值用缺省 20 / 3）。
- **人设**：「每日销量」「精简通知」两段各加一句，18:58:34 整份重装（旧的备份 `/work/backups/pod-blanket-SOUL-installed-20261127-ordwatch.md`）。
- **读回**：`report orders` 妙手最新一单滞后 131.9 小时、mooya 18 分钟前拉过；昨天的卡是红卡「POD 销量｜11-26 周四（订单没进来）」；doctor「订单停单提醒」warn；`in_gap` 11-23 真、11-21 假。核对脚本 `/work/tmp/ordwatch-verify.py` 在 11-20～11-22 上对 SQL：241 / 276 / 99 件、首单 31 款全对上。

## 下一步

- **人做**：妙手 ERP → 订单，各店点「同步订单」；还不来就到妙手「授权 → Temu 半托管」重新授权订单再点同步。单回来后 7 天内每店在妙手 ERP 出一单（用妙手买 Temu 在线物流面单发货）。
- **单回来后看**（`/work/tmp/ordwatch-backfill-watch.sh` 只读盯 96 小时，日志 `/work/tmp/ordwatch-backfill-watch.log`，补发完自动跑核对）：
  - 群里一张「POD 订单恢复了」，写明会补 11-22～11-26；
  - mooya 60 分钟没再收进新单后，一分钟一张：11-22～11-26 五张「（更正）」，最后一张「POD 新动销汇总｜停单期间 11-22～…」；
  - 核对：更正卡各店件数 = mooya SQL，汇总的款 = SQL 首单在区间里的款；
  - 停单期间的首单没有逐款推卡片 + 原图 + 压缩包，单聊「规格图 货号」要得到包。

## 待手测

- 单聊问「订单是不是停了」「为什么销量都是 0」：人设跑 `report orders`，照实说缺数、要在妙手点同步。
- 今天的销量卡（单聊「今日销量」）：停着时是红卡「今天 11-27（订单没进来）」。

## 阻塞项

- 妙手那边恢复拉单要人操作（开放接口做不到）。
