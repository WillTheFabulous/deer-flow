# Progress — POD 裂变节日锁 + 不出中文字

[Last Updated: 2026-11-25]

## 当前阶段

**2026-11-25 21:43:25 已上线**：mooya 侧（`english_text_only`）20:41 已上 5175；deer-flow 副本 `.pod-locks-wip`（底稿 `.pod-locks-base` = 20:44:13 的线上，期间线上没变）拷入线上，备份 `/work/backups/pod-blanket-skill-20261125-214324-before-locks.tgz`，worker 自动交接（384713 → 391679），线上 doctor「裂变节日锁与中文字」ok、`fission_locks` 表已建。线上 `podflow.yaml` 没改（缺省全开）。

## 已完成

- 用户定口径（11-25）：中文字换成意思相近的英文；节日图的主题 / 叙事 / 季节类方向保留、只在同一个节日里换（见 README）。
- **mooya**（详见 mooya `feature-plans/service-api/progress.md` 11-25 条）：`/pattern-dna/compile` 的 `meta.english_text_only`：含汉字的文字改成「译成英文」（中文节日祝福不再逐字锁），编译后删汉字并追加英文句；关着时逐字不变。断言 `assert_pattern_festive_text` 18 → 36（挂上 CI）、`assert_service_api` 324 → 329，变异 10 项全红。20:41:05 热拷 HUP 上 5175；deerflow 令牌 + 合成图（「福」「新年快乐」）真调 67 秒，6 条提示词都没有汉字、4 条写成 FORTUNE / HAPPY NEW YEAR。
- **deer-flow 识别**：S02H / P20（`stages/locks.py`、`prompts/P20.md`、`schemas/P20.result.schema.json`），表 `fission_locks`，拆解流程接在 S02K 之后，`plan_batch` / `plan_derived` / DNA 补批前 `ensure`；`podctl seed locks`（`--holiday 中文名:英文名` / `--no-holiday` / `--force` / `--show`）；`seed show` 带 `fission_locks`；doctor 一行；样例 `plan.fission_locks: {holiday: true, chinese_text: true}`。
- **节日锁**：字段字典 D05 / D06 / D07 `holiday_change`；`plan_group.holiday_lock`（`HOLIDAY_RULE`）；P05 节日锁一段；P18 第 6 类冲突（`review_group.holiday` + `user_direction_request`）；P19 第 5 项（`reference_summary.holiday`）。
- **中文字**：文字单元强制 D49（理由 `chinese_text`）、`plan_group.chinese_text`（`CHINESE_RULE`）、`chinese_shortfall` 退回一次 / 丢弃 `chinese_text_left`、`originalize.reason`、方向 `no_chinese_text`；P05 中文字一段、P06「中文字除外」与 `no_chinese_text` 一条；`_validate_p06` 提示词有汉字退回（对所有图）；P19 第 6 项（`no_chinese_text`）。
- **DNA**：`user_requirement` 后加英文节日要求、有中文字带 `english_text_only`；批次 `dna.locks`。
- **文档**：SKILL（命令表一行 + S02H 一段）、guide（阶段表、4.2「节日锁与中文字」、参数表）、usage、SOURCE、`feature-plans/pod-blanket-agent/excel-sync-2026-11-25.md`。
- **测试**：新 `tests/test_fission_locks.py` 24 个；`test_variant_rules.py::test_p06_validator_rules` 的断言随汉字检查改成 3 条错误。

## 下一步 / 待手测

- [x] 上线（21:43:25，`/work/tmp/locks-deploy.sh`；`.pod-temu-NOTE.md` 11-25 21:43 一节）。
- [x] 隔离环境真调（`/work/tmp/locks-dry-home`，S785 圣诞雪人 +「圣诞快乐」）：P20 认出圣诞节、中文对上 U02；主题 / 叙事 / 季节 6 个方向都在圣诞里，中文都改成英文（Merry Christmas、Happy Holidays……），P18 全过；小变化 S06 提示词 0 个汉字、写明整段换成 "Merry and Bright"、避免项带 Chinese characters。
- [x] 上线后读回（21:49–21:55）：S935、S936 都被认成圣诞节（没有中文字）；S935 的二次大变化 B1812 带 `locks: {holiday: 圣诞节}`、12 个方向全在圣诞里（彩线街坊圣诞、裁缝的圣诞礼物雪橇、黑白朱红提琴圣诞……），P18 全过。
- [ ] 上线后第一批（续）：看 `fission_locks` 识别结果（`doctor`「裂变节日锁与中文字」：节日图几张、有中文字几张）、批次 `plan_json.locks`、`coherence.chinese_text_left` 与 P18 第 6 类的退回，候选表里节日图方向不再换节日、中文字都成了英文。
- [ ] 老图在下一次策划前补识别（二次大变化、DNA 补批、继续裂变）：抽看一两张老的节日图的二次大变化。

## 阻塞项

- 无。
