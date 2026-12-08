# POD 推送群 · 进度

[Last Updated: 2026-11-20]

## 当前阶段

2026-11-20 17:09 线上已开：主动推送只发到「POD 推送」群（`oc_a44be50a…`，群主韦笑，五人）。等第一张真推送（21:00 动销报告、下一张新动销、明早销量）。

## 已完成

- **引擎**（`.pod-pushgroup-wip`，底稿 `.pod-pushgroup-base` = 16:14:43 的线上，期间线上没变）：`notify.push_group` / `group_card` / `create_group`，`digest.receivers` / `_people` / `receiver_open_ids` / `settings_text` / `group_welcome`，CLI `notify --create-group --members --owner`；样例配置、SKILL.md、guide.md、usage.md。17:01:11 拷入（`/work/tmp/pushgroup-deploy.sh`），备份 `/work/backups/pod-blanket-skill-20261120-170111-before-pushgroup.tgz`。
- **测试**：新 `tests/test_push_group.py` 5 个（conftest 加假 `POST /im/v1/chats`：同 uuid 回同一个群、`feishu_chat_scope_missing` 回 99991672），改行为的 3 个在底稿上全红；副本 SQLite 全量 975 过；Postgres（网关容器）push_group / size_packs / brief_notify / daily_sales / notify 64 过；14 项变异全抓到（`/work/tmp/pushgroup-mutate.py`）；ruff 干净；SkillScan 与底稿相同（8 项）。
- **权限**：17:02 试建群报 99991672（可开 `im:chat` / `im:chat:create` / `im:chat:create_by_user` 任一）；用户开了 `im:chat:create` 并发布版本。
- **建群**：`$P notify --create-group "POD 推送"` → `oc_a44be50a…`，群主韦笑，成员韦笑、殷慧敏、盘帅、刘鸿宇、王小雪；说明消息已发。
- **配置**：`podflow.yaml` 备份 `podflow.yaml.bak-20261120-pushgroup`，`notify` 下加 `push_group: {name: POD 推送, chat_id: oc_a44be50a…}`（receivers / feishu 原样留着）。读回：`receivers()` 只有这个群，doctor「通知方式」写「发到推送群「POD 推送」……」，`sales_pending` 当时为空；`digest.run_schedule` 空跑返回 `{}`。
- **线上验证**：`$P notify` 发了一张工作台卡到群里（没回落成文本），按消息编号读回：`chat_id` 是推送群，卡片里没有「打开工作台」「查看待审」；说明消息也在群里。单聊查款卡（`lookup FLR0381 --card`）仍带「打开工作台」。
- **人设**：源文件与已安装的一致，改三句（「发给大家」= 推送群、每日销量推到群、精简通知一段）后 17:11 整份重装，旧的备份 `/work/backups/pod-blanket-SOUL-installed-20261120-pushgroup.md`。
- **文档**：DEPLOYMENT.md（配置文件、飞书渠道运维权限与销量一行、安全清单）、`.pod-temu-NOTE.md` 11-20 17:01 一节、memory-bank。

## 下一步

- **待手测**：
  - 21:00 的「POD 动销」出现在群里、五个人的单聊不再收；
  - 下一张「新动销」：群里卡片 + 「货号_图案.jpg」+「货号_规格图案.zip」各一份，按钮只有「下载图案」「规格图案」「打开表格」；
  - 明早「POD 销量｜昨天」在群里；
  - 单聊照旧：只发图回「已登记」卡、只发货号回查款卡（带「打开工作台」）、「规格图 货号」只发本人。
- 群里有人 @机器人或发图不会被处理（没开群消息权限）；以后要在群里用，再开 `im:message.group_at_msg:readonly` 并评估人设在群里的行为。

## 阻塞项

- 无。
