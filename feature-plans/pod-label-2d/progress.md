# 候选表「2D 标签」进度

[Last Updated: 2026-11-30 · 勾了 2D 的款 11-11 起一款没上过（本机图位核对认不出加标副本），已修、77 款 04:53 全部交给 mooya]

## 当前阶段

已上线，待验收。11-11 15:40 加了「N店已选」卡片也放「2D 标签」（视图版本 12），16:55 247 张候选表都摆好了，读回对。

**2026-11-30 发现并修好：勾了 2D 的款一款都没上过**。mooya 入包时 7 张场景图换成加标的派生副本（清单里是 `file-<id>`，role / title 照来源图），deer-flow 拉回来的这些文件在 `scene_images` 里没有方案 id，本机图位核对的「前两张是模特盖腿读书 / 沙发搭毯那一对」永远不过，77 款（11-11 起）套图出完后一直 queued、从没交给 mooya；套图出完后才勾店铺的还会被直接拒（「套图图位对不上，不能自动上架」）。mooya 自己的预检按来源图认，本来能过。修法：`temu_assets._delivery` 派生场景图按同一套里标题唯一相同的管线场景图补方案 id，mooya 模式交单前本机不查图位（`.pod-slotcheck`，04:46:49 上线，见 `feature-plans/pod-listing-autopilot/progress.md` 同日）。上线后第一轮 77 款全部交出。待看：这批在 Temu 上的图左下角带 2D 标签（验收清单第二、三条）。

## 已完成

- 2026-11-10 mooya：预设 `pod_blanket_2d` + 入包自动加毯子 2D 标签 + `ai_temu_deerflow` 开通下贴 + MIANDUDU 避让，提交 `0915d7e`（零迁移、无环境变量）。干净 worktree 里断言：服务接口 272、下贴 23 组、字标 52、交付排序 39、交付清单 22、路由 344、按图 / 按套计费 90 / 66 全过。
- 2026-11-10 deer-flow（副本 `.pod-label2d-wip`，底稿 `.pod-label2d-base` = 16:47 的线上）：`label2d.py`、`selection_options`、候选表列 / 视图 / 按钮行、五条选中入口读 2D、`scenes.enqueue` 按款选预设、CLI `--label-2d`、doctor、`scenes status`、周迁移、清理、文档（SKILL / guide / usage / example yaml）。新测试 `tests/test_label_2d.py` 11 个；`test_table_template` 跟新视图改了期望。
- 2026-11-10 上线：18:27 排空 5175（`scenes.max_in_flight` 6 → 0，备份 `/work/backups/podflow.yaml.bak-20261110-label2d`）；18:48 deer-flow 拷入（备份 `/work/backups/pod-blanket-skill-20261110-184753.tgz`、`postgres/pod_blanket_20261110_184754.dump`），stage 上 SQLite 全量 814、Postgres 相关 76 过；18:55 mooya 5175 换镜像、改回 6。记录见 deer-flow `.pod-temu-NOTE.md` 11-10 18:48、mooya `DEPLOYMENT.md` 11-10 18:54。
- 2026-11-10 22:22：232 张候选表补齐列（版本 6）、视图到版本 11（同晚 pickview 那次一起升），「待选」「已选中」「全部画册」卡片上有 2D；11-11 新建的 15 张从模板复制，也是这样（共 247 张）。
- 2026-11-30 04:46 2D 款上架放行（`.pod-slotcheck`）：派生场景图按标题补方案 id + mooya 模式交单前本机不查图位；新测试 `tests/test_listing_backlog.py`（conftest 假 mooya 加 `mooya_delivery_derived`）。04:53 第一轮交出的 133 款里 2D 77 款。
- 2026-11-11 15:40 「N店已选」卡片也放 2D（用户要「2D 标签也加到选款的画册中」，选了每家店的画册也加；副本 `.pod-storeboard2d-wip`）：`views.Layout.beside` → `store_cards`，`VIEWS_VERSION` 12；版本 11 起的表重摆不重写筛选（`candidates._FILTERS_SINCE`，用户 11-11 定人手改的不改回）；`_views_pending` 没归档的、新建的先摆。SQLite 全量 818、Postgres 相关 82，6 项变异全抓到。备份 `/work/backups/pod-blanket-skill-20261111-153909.tgz`、`postgres/pod_blanket_20261111_153910.dump`；15:40:41 SIGINT 了旧代码的 `table sync`，15:51 起新代码重摆，16:55 247 张全部到 12（中途撞 token 过期的一批由下一次同步补上）。只读读回 S271 / S147 / S03（已归档）：4 个「N店已选」都是「素材、这家店、2D 标签」，「已选中」筛选没被改。记录见 `.pod-temu-NOTE.md` 11-11 15:40。

## 下一步

1. 验收（见下）。前端那点改动（ai_temu_deerflow 交付管理里显示「添加下贴」按钮）随下次 5175 前端重建上。

## 待手测

- [ ] 候选表（新表和老表）：「2D 标签」在店铺列后面，「待选」「已选中」「全部画册」和每家店的「N店已选」卡片上都有（「N店已选」里在这家店的勾后面）；列说明对。
- [ ] 勾店铺 + 2D 的一款：5 分钟后定为选中，`podctl scenes status` 这一套 `label_2d: true`；mooya 5175 交付管理（ai_temu_deerflow）里这个包 7 张场景图左下角带标、07 / 08 和尺码图不带，版本条能切回原图。
- [ ] 同一款 deer-flow「下载套图」压缩包、批次交付包里是带标的图；Temu 上架图带标且 MIANDUDU 不压标签。
- [ ] 只勾店铺的一款照旧不带；只勾 2D 不选中；按钮行上勾 2D 等于点了按钮并被清掉。

## 阻塞项

- 无。
