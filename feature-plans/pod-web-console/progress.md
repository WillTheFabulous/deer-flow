# POD 网页端 进度

[Last Updated: 2026-12-07]

## 当前阶段

已上线（2026-12-07 夜），等成员登录试用和第一批真推送进网页。

## 已完成（2026-12-07，北京时间）

- 21:56 验证：上游全栈插件能从 fork 目录（`use: app.channels.fork.pod_web:install`）加载，路由挂载、会话鉴权、CSRF、资源鉴权都对（预发网关）；限 6G 容器构建前端 118 秒、峰值 4.96G；`next start` 空闲 98M、跑十几个页面 130M。
- 22:05 前端恢复：生产模式常驻（叠加文件去掉 `web` profile、`next start`、挂 `frontend/.next`、上限 1G），线上实占 88M；新增 `scripts/fork/build-frontend.sh`，`rebuild-dev.sh` 的 `DEER_FLOW_FRONTEND=1` 改为重建镜像后调它；看门狗加前端存活检查（连续 3 次不应答重启前端，6 小时最多 3 次，不发群）和前端每日峰值。（第一次拷文件时 `cp -i` 别名没覆盖上，前端按旧配置起成了开发服务器约 20 秒，重拷后重建，主机上的 `.next` 没受影响。）
- 22:09 成员网页登录：`onboard_member.py web --email`（一次性初始密码追加写进 `backend/.deer-flow/member_web_credentials.txt`（600），首次登录强制 /setup 改密码，邮箱照填原来的）；给只走飞书的 4 人开通，7 个账号都能网页登录。
- 22:55:32 引擎推送记录上线（`.pod-pushlog`，备份 `/work/backups/pod-blanket-skill-20261207-225532-before-pushlog.tgz`）：`push_log` / `push_files` 两张表已在线上建好；23:36–23:37 第一批真推送（成员要的 FLRP0715 / FLRP1330 规格图案卡 + 压缩包）已正确记下。
- 23:08:56 网关上线（备份 `/work/backups/pod-web-20261207-230855-before-gateway/`）：`pod_web` 插件、`web_identity.py`、`pod_intake.register_seed_image`（飞书只发图与网页上传共用）、`services.py` 挂接点、人设 SOUL.md 网页一段、`config.yaml` 的 `plugins:`；一次热重载，飞书长连接 15:09:16 UTC 重连。
- 23:35 UI 小改（推送时间按北京时间、有新卡片时不弹「正在…」提示）重新构建上线（热重载一次）。
- 23:38 开 `agents_api.enabled`（网页里选 pod-blanket 人设对话），热重载一次。

## 验证

- 单测：插件 26、onboard 9、网页认人 7，fork 全部 291 过；引擎全量 1164 过（41 分钟），推送记录在 Postgres 测试库 30 过；UI tsc 严格检查 + 7 个单测（markdown 防 XSS、渲染器元素 = `card_tags.json`）。
- 上游全量（副本，`-m "not live"`，21 分钟）：21401 过，36 个失败全是测试环境：34 个在改动前的 HEAD 上同样失败（venv 只读挂载 8、容器里调不起 Readability.js 22、记忆容量 4），另 2 个是副本漏了 `.agent`、多带了 `.env`（`DEER_FLOW_DATE_TIMEZONE`），补齐后都过；经过 `start_run` 的上游测试 13 个文件 338 个全过；ruff check / format 干净。
- 预发（副本插件 + 线上引擎 + 线上数据目录，只读）：工作台首页、待审（2000）、已选款（13173）、日报 / 动销、销量、排队、历史任务、查款都对；缩略图签名链接、查款卡飞书图片代理都对；任务列表要 35 秒（引擎本身 30 秒上下）。
- 线上（经 nginx，临时 QA 账号 + 只发给 QA 的 6 条推送记录，测完已删账号和记录）：推送流读 PG、飞书图片 / 文件代理、按类型统计都对；无头 Chromium 看了侧栏三个入口和三页、点了已选款 / 上一张 / 排队、快捷查款，浏览器控制台无报错、接口无 4xx / 5xx；pod-blanket 人设对话页能打开。

## 下一步 / 待手测

- 把 `backend/.deer-flow/member_web_credentials.txt` 里的初始密码发给 4 位成员（发完删行）；成员首次登录改密码。网页地址 `http://120.26.127.66:2026`（安全组只放行办公出口 IP，在家要先加 IP）。
- 明早 10:00 动销报告、每日销量进「POD 推送 · 推送群」，核对卡片和飞书群里一致；有新动销时看图案 JPG / 规格图 zip 能下载。
- 成员在网页上试：工作台按钮（选款修改、策划、出套图）、快捷里规格图 / 定制 / 传参考图、照片定制，结果飞书单聊照收、网页「我的」也有。
- 网页 pod-blanket 对话里说「把 FLR0381 的规格图发给我」，确认 `--to-me` 发到本人飞书。

## 遗留 / 已知问题

- 引擎视图慢：`ui tasks` 约 30 秒（1428 个任务、待审 66277），不带系列的 `ui history` 超过 90 秒；飞书工作台的任务列表同样会撞 30 秒超时。另：网关每分钟的 `podctl tick --auto` 自 11-29 起每天约 150 次 30 秒超时（被杀）。都是引擎数据量问题，和本 feature 无关，待单独处理。
- 上线前的推送没有记录（飞书里照旧能看）。
- 改了 `frontend/` 源码要 `bash scripts/fork/build-frontend.sh`；改了 `fork/pod-web-ui/` 要 `bash scripts/fork/build-pod-web.sh` 后让网关热重载或重启一次（插件资源启动时快照）。
