# POD 网页端（pod-web-console）

[Last Updated: 2026-12-07]

## 目标

- 恢复 DeerFlow 网页前端（10-31 起因开发服务器常驻 5–9G 被停掉），改成常驻的生产模式。
- 飞书上的 POD 推送和功能在网页上都能复现：推送原样回放，工作台、快捷命令、传图登记、照片定制、POD 对话都能在网页做。
- 全部 POD 成员都能网页登录，按各自绑定的飞书账号认人（选中人、上传人、只发本人的结果和飞书一致）。
- 整机内存预算合理：新前端放进预算，网页流量不挤飞书机器人和 POD 流水线。

## 范围

- 包括：前端生产模式与构建脚本、看门狗前端检查、成员网页账号（`onboard_member.py web`）、引擎推送记录 `push_log`、POD 网页插件（推送 / 工作台 / 快捷三页 + `/api/fork/pod/*`）、网页对话认人（`channel_user_id`）、开 `agents_api`（网页里选 pod-blanket 人设）。
- 不包括：多维表格（候选表、周表格、仪表盘）在 DeerFlow 里重做——卡片里的链接照样打开飞书网页版，勾选仍在飞书表格里；上线前的历史推送不补；mooya 侧容器的内存调整（只给建议）。

## 架构

```mermaid
flowchart LR
  subgraph engine [podflow 引擎]
    notifySend["notify._send"] --> feishuApi[飞书开放平台]
    notifySend --> pushLog["push_log / push_files"]
  end
  subgraph gw [deer-flow-gateway]
    feishuChannel["ForkFeishuChannel + PodCardsMixin"]
    podWeb["pod_web 插件 /api/fork/pod"]
    webAdapter["WebPodCards"]
    podBridge["podctl"]
    podWeb --> webAdapter --> podBridge
    feishuChannel --> podBridge
    podWeb -->|"读推送"| pushLog
    podWeb -->|"图片 / 文件代理"| feishuApi
  end
  subgraph fe [deer-flow-frontend next start]
    pages["推送 / 工作台 / 快捷"]
    chat["原生对话 pod-blanket"]
  end
  pages --> podWeb
  chat -->|"运行带 channel_user_id"| gw
```

- **前端**：`deer-flow-frontend` 跑 `next start`（`NODE_ENV=production`，堆上限 768M，容器上限 1G），产物 `frontend/.next` 由 `scripts/fork/build-frontend.sh` 在一次性容器里构建（限 6G 内存、4 核，宿主机可用 < 8G 或网关实占 ≥ 60% 不开跑；先建到仓库旁的临时目录，成功后换上再重启前端）。
- **插件**（上游全栈插件，`deploy/fork/config.yaml` 的 `plugins:` 登记，`use: app.channels.fork.pod_web:install`）：
  - `backend/app/channels/fork/pod_web/`：`routes.py`（接口）、`cards.py`（`WebPodCards(PodCardsMixin)` 网页适配：`_pod_async` 只记渲染函数、`_pod_image_keys` 换成 `web:<签名令牌>`、「发原图」给下载链接、「进入 POD 对话」交前端）、`feed.py`（读 `push_log`，psycopg 池 ≤ 2）、`feishu_assets.py`（飞书图片 / 文件代理，图片缓存 `web-cache/images` ≤ 300MB）、`access.py`（本机文件签名、卡片图片放行）、`guard.py`（网页 podctl 并发 2、只读缓存、内存闸）、`identity.py`（登录人 → 飞书 open_id）、`card_tags.json`（渲染器元素白名单）、`static/`（打好的浏览器模块）。
  - 浏览器源码 `fork/pod-web-ui/`（Preact + TypeScript strict，esbuild 打包，`scripts/fork/build-pod-web.sh` 构建：tsc → 单测 → 打包）。卡片渲染器只认 14 种飞书元素，markdown 解析成数据再渲染（不拼 HTML）。
- **推送记录**：引擎 `notify._send` 每发一条飞书消息写一行 `push_log`（卡片原样、audience group / user / chat、message_id、成败），`upload_file` 记 `push_files`（file_key → 文件名、大小）；写库失败只记日志；`notify.push_log_days`（默认 180）天前的顺手删。
- **网页对话认人**：`app/gateway/services.py::start_run` 在 `inject_authenticated_user_context` 之后调 `app/channels/fork/web_identity.py`，浏览器会话发起的运行按登录人的飞书绑定写 `context.channel_user_id`，人设的 `--to-me` 在网页对话里也认得人。

## 飞书 → 网页 对照

| 飞书 | 网页 |
| --- | --- |
| 推送群的 7 类推送（新动销、规格图案、动销、销量、停单 / 恢复 / 更正、排队、上架提醒） | 「POD 推送 · 推送群」，卡片原样，图片和附件可下载 |
| 只发本人的（规格图、定制成图、人设 `--to-me`） | 「POD 推送 · 我的」（飞书没发出去的也看得到，标「飞书没发出去」） |
| `/pod` 工作台和全部按钮、表单 | 「POD 工作台」，点按钮原地换卡片，多一个「上一张」 |
| 单聊快捷（查款 / 规格图 / 销量 / 排队 / 定制） | 「POD 快捷」，写法一样，回同一张卡 |
| 只发图登记、照片定制 | 「POD 快捷」上传（逐张传，单张 ≤ 20MB） |
| POD 对话 | 网页原生对话里选 pod-blanket 人设 |
| 机器人菜单 / 群里 @排队 / `/connect` | 侧栏入口 / 快捷里「排队」 / 网页登录 |
| 多维表格 | 卡片里的链接打开飞书网页版（不重做） |

## 关键决策

- **2026-12-07 用户选**：网页 POD 用上游全栈插件（代码全在 fork 目录，上游文件只加 `services.py` 一处挂接点）；网页给全部 POD 成员用（每人开网页密码，按飞书绑定认人）。
- 网页复现 = 渲染飞书卡片 JSON 本身：推送按 `push_log` 原样回放；工作台 / 快捷复用 `pod_cards` 的卡片构建和 `_card_action_*`，不另写第二套业务逻辑。
- 上传走 `/api/langgraph/fork/pod/…`：nginx 只在 `/api/langgraph/` 上放宽到 20M（`/api/` 默认 1M），改写成 `/api/fork/pod/…` 交网关，不改 nginx.conf；前端一次传一张。
- 网页 podctl 超时 90 秒（任务列表 / 历史任务引擎要跑 30 秒上下；飞书那边仍是 30 秒），只读卡片缓存 60 秒，网页写操作清缓存；网关内存实占 ≥ 85% 时网页请求先停。
- 开 `agents_api`（网页里选 pod-blanket 人设对话要它）：成员在网页改人设只会在本人目录生成覆盖，删除碰不到全局人设。
- 推送时间一律按北京时间显示。

## 内存预算（宿主机 30G + swap 4G，8 核；2026-12-07 实测）

| 项 | 常态 | 峰值 | 上限 |
| --- | --- | --- | --- |
| deer-flow-gateway | 1.1–1.4G | 6.0G（12-07 03:56） | 7G |
| deer-flow-frontend（next start） | 0.09–0.13G | — | 1G |
| 前端构建（一次性） | — | 4.96G，约 2 分钟 | 6G / 4 核 |
| redis + nginx | < 0.1G | | |
| 共享 Postgres（litellm_multi_provider_db） | 2.6G 显示（实占 0.15G + 共享 0.53G，其余是缓存） | | 3G |
| litellm / mooya 5175 / mooya 生产 / mooya dev / acci / Cursor IDE 服务端 / 系统 | 1.8 / 0.5 / 1.3 / 2.5 / 1.2 / 约 4 / 约 1G | 5175 历史 4.0G | |

高峰全部叠加约 27–28G（含新前端），swap 兜底。之前的开发服务器（5–9G）放不进预算，生产模式放得进。可选（mooya 侧，要用户点头）：mooya dev 的 vite（1.7G）不用时停、acci 四个容器补内存上限、关闲置 IDE 远程窗口。
