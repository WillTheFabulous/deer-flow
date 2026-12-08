# POD 主动推送挪到共用「POD 推送」群（pod-push-group）

[Last Updated: 2026-11-27]

## 目标

- 用户反映（2026-11-20）：DeerFlow 主动发的消息太多，把他在单聊里喂给机器人的图顶上去，找不到。要一个对话框专门收主动推送、一个对话框喂图。
- 飞书里每个人和同一个机器人只有一个单聊，所以「另一个对话框」只能是群或第二个机器人。用户选了**五个人共用一个「POD 推送」群**（推送每条只发一份；取代 11-11 的「不建群，五个人各收一份」）。

## 口径

- **推送群收**：新动销（卡片 + 图案原图 JPG + 规格图压缩包，规格图没赶上卡片时补的「规格图案｜货号」）、每天 10:00 / 15:00 / 21:00 的动销报告、每日销量、`--notify`「发给大家」、没指定接收人的默认通知（`notify._send` 不带 `to`）；2026-11-27 起还有「POD 订单停了」「POD 订单恢复了」、停单那几天的「POD 销量（更正）」和「POD 新动销汇总」（`feature-plans/pod-orders-watch`）。
- **单聊照旧**：只发图登记回执、查款卡、「规格图 …」压缩包、「销量」卡、POD 对话——这些都按 `to=("open_id", …)` 发，不受影响。
- **群里的卡片只留链接按钮**：网关只认单聊里的卡片回调（`pod_cards._pod_guard`），群里点「打开工作台」只会弹「只在单聊里使用」，所以发到推送群的卡片删掉回调按钮（`notify.group_card`），「下载图案」「规格图案」「打开表格」「今日仪表盘」照留，按钮删空的整行去掉。
- 群里发的消息机器人收不到（应用没开群消息权限），建群时的说明里写明。

## 实现（只改 pod-blanket 引擎，网关不改）

- **配置** `notify.push_group: {name, chat_id}`：写了就由 `digest.receivers()` 只返回这个群（key 是 chat_id，带 `group: True`），`notify._send()` 不带 `to` 时也发群；chat_id 留空 / `{}` = 没配；chat_id 不是 `oc_` 开头时 `ConfigError`（doctor「通知方式」报错，发送转成 `NotifyError`）。`notify.sales.receivers` 和 `notify.feishu` 原样留着：回退只要删掉 `push_group`。
- **建群** `podctl notify --create-group "POD 推送" [--members …] [--owner …]`：`notify.create_group` 以应用身份 `POST /im/v1/chats?user_id_type=open_id&uuid=…`（要「创建群」权限 `im:chat:create`），成员缺省是 receivers 里按 open_id 写的人（`digest.receiver_open_ids`），群主缺省是 `notify.feishu` 那个人（`table_links.notify_viewer`）；uuid 由群名 + 群主 + 成员算出，10 小时内重复执行飞书认成同一个群；建好发说明（`digest.group_welcome`，按当前设置写收什么）、记事件 `push_group_created`，输出要写进 `podflow.yaml` 的 config，命令本身不改配置（`podflow.yaml` 只由人编辑）。
- **措辞**：doctor「通知方式」一行写「发到推送群「POD 推送」（大家共用，每条一份；单聊只回本人的请求）」。
- 切过去时 `sales_pending` 里还没发完的新动销改发到群（群的 key 没发过），不会丢；已经发给个人的不会再发一遍。

## 关键决策

- 用户选共用群（不是每人一个群、也不是第二个机器人）：五个人看到同一份推送、能在群里讨论，消息总量少四分之三。
- 用 `notify.push_group` 一个开关覆盖全部主动推送，而不是把 receivers 改成 chat_id：回退只删一项；群卡片去回调按钮只认这个群，不按 `chat_id` 判断（`notify.feishu` 以前就是用 chat_id 指向单聊）。
- 机器人建群（`im:chat:create`），不让用户手动建群再查 chat_id（那要 `im:chat:readonly` 或群 @ 消息权限，还要人拉五个人和机器人）。
- 不加「去单聊」的 applink 按钮：群里要工作台的人自己回单聊。
