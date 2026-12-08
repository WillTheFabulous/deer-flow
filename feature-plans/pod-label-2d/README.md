# 候选表「2D 标签」→ 套图带「2D flat printing」

[Last Updated: 2026-11-11]

## 目标

选款时在飞书候选表里和店铺一起勾「2D 标签」，这一款的 mooya 套图（9 张；2026-11-11 起每套随机点缀版或浓烈版）里 7 张场景图左下角带上「2D flat printing」小标签——就是 mooya 交付工作台里 ai_temu 用的那枚「毯子 2D 标签」。选项跟选款同步：选中那一刻勾了才送到出套图那一步。

## 口径（用户 2026-11-10 定）

- **以选中那一刻为准**：勾店铺后 5 分钟犹豫期内、或点「选款完成」之前勾上都算；套图交给 mooya 以后再改勾不影响已出的那一套（不自动补贴、不自动重出）。
- **加标范围**与 mooya 现有「毯子 2D 标签」一致：7 张场景图加；07 机洗、08 适用场景两张版式卖点图和尺码图不加。
- 默认不勾 = 不加；只勾 2D 不算选中；聊天框里选的款、套图行上的勾不带 2D。
- **画册里也有**（2026-11-11 用户定）：「待选」「已选中」「全部画册」和每家店的「N店已选」卡片上都有「2D 标签」，「N店已选」里排在这家店的勾后面。

## 方案

```mermaid
flowchart LR
  tick["候选表: 勾店铺 + 2D 标签"] --> decide["选款落定: 犹豫期到点 / 选款完成"]
  decide --> save["selection_options 记下 2D"]
  save --> enqueue["scenes.enqueue 按款选预设"]
  enqueue --> submit["_submit: preset=pod_blanket_2d"]
  submit --> job["mooya 图案管线出图"]
  job --> deliver["deliver_task_idempotent 建包 + 钉序"]
  deliver --> caption["ensure_service_caption: 7 张落派生版本"]
  caption --> manifest["交付清单 file-N"]
  manifest --> collect["deer-flow 拉图 / 打包 / 上架取图"]
```

- **deer-flow**（`skills/public/pod-blanket/scripts/podflow/`）
  - 新模块 `label2d.py`：列 spec、`columns`（按候选表列版本判表里有没有这一列）、`remember`（只记最近一套不在出 / 没出完的款）/ `decide`（手动直接改）、`wanted`、`for_records`、`preset`。
  - 新表 `selection_options`（款 → 2D 开关、谁、哪个入口、时间），只加表。
  - 候选表：`FIELDS_VERSION` 6 补列（老表补在最后），`VIEWS_VERSION` 10 把它摆到店铺列后面（表格「全部」+「待选」「已选中」「全部画册」卡片）；`VIEWS_VERSION` 12（11-11）每家店的「N店已选」卡片也放，在这家店的勾后面（`views.Layout.beside` → `store_cards`，表里没有这一列的老表不放）；按钮行 / 交付包行上它算「任意一个勾选框」，`cleared` 一并清掉；`picks` / 「算已选」不含它。
  - 读值：犹豫期到点 `process_pending`、当场定 / 已选款新勾店 `apply_ticks`、巡检 `poll`（只认原图行）、选款完成 `accept`、运维 `dispatch`，都在入队前 `label2d.remember`。
  - `scenes.enqueue` 按款选 `mooya.preset_2d`（缺省 `pod_blanket_2d`）或 `mooya.preset`，记在 `scene_sets.preset`；自愈 / 手动重出沿用记下的选择；`podctl scenes start --asset … --force --label-2d on|off` 手动改。
  - `doctor` 查 mooya 有没有 2D 预设；`scenes status` 每套带 `label_2d`。
- **mooya**（`feature-plans/service-api/`，提交 `0915d7e`）
  - `SERVICE_PRESETS['pod_blanket_2d']` = `pod_blanket` + `caption: 'blanket'`；`TENANT_CAPTIONS` 开通 `ai_temu_deerflow`。
  - 新 `services/delivery_caption_apply.py`：页面「添加下贴」与服务接口共用 `apply_caption`；`ensure_service_caption` 挂在 `deliver_task_idempotent`（场景出图步入包钩子在任务标成完成之前跑）和 `_ensure_package`（查进度兜底），savepoint 里做、出错不挡入包。
  - 带标的图是派生版本（原图在版本条里可切回），交付清单里是 `file-N`、`role` / `title` 跟原图；mooya 上架引擎和 deer-flow 都按交付清单 / 包内条目取图，下游不用改。
  - MIANDUDU 导出字标：带 `captionBar` 的图不落下边、竖边停在下贴上方，不压标签。

## 关键决策

- 用新预设而不是给 `meta` 加字段：守住 mooya 服务接口「调用方只传预设名」的原则，`create_showcase_job` 不改，`/health` 能查到。
- 在交付阶段加（派生版本）而不是出图时烘进原图：可重复调用不叠加、原图保留、计费归原图、版本条可切回，与 ai_temu 手动下贴同一条路径。
- 2D 选择单独存表（`selection_options`），不改老表；预设记在每一套上，交出去的那一套不跟着改。
- 视图版本一升，所有候选表都要重摆（一张约 15 秒，232 张约 1 小时）：`candidates._views_pending` 让没归档的、新建的表先摆，归档的排最后（11-11 起）。
- 版本 12 只摆「N店已选」的卡片，不重写筛选：用户 11-11 定「人手改的筛选不让程序自动改回」，所以版本 11 起的表重摆时（`candidates._FILTERS_SINCE`）「已选中」「待选」和已有的「N店已选」筛选都不动，只给新建的店铺画册写。

## 不做

- 交出去以后再勾的自动补贴 / 重出；「选中的款」表的 2D 列；聊天框选款的 2D 选项。
