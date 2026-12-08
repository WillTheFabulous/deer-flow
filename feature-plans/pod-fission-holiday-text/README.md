# POD 裂变：节日锁 + 不出中文字

[Last Updated: 2026-11-25]

## 起因

用户 11-25：「在裂变的时候，如果是节日主题相关的，就不要变换节日。如果参考图有中文字，裂变也不要出现中文字。」

原来的规则和需求冲突的地方：

- 字段字典 D05 主题 / D07 季节场景的大改写法是「换成另一种主题（别的节日……）」「可以跳出参考图原来的主题范围」：圣诞图每轮约 4 个主题 / 叙事 / 季节类方向会换成万圣节、夏日海滩；小变化的「换皮」也可能换季。
- P06「小变化照输入图保留原文字」：没被挑中改写的中文字原样留下；文生图照画面档案也会把中文字写回去。
- mooya Pattern DNA 的文字契约把节日祝福（`festive_greeting`）逐字锁住、不许翻译：「新年快乐」会照画。
- 画面档案里的文字和节日都写在中文说明里，程序没法直接判断「有没有中文字」「是不是节日图」。

## 用户已定（2026-11-25）

- **中文字换成意思相近的英文**：位置、行数和字体风格照原样（「福」→ Good Fortune、「新年快乐」→ Happy New Year）。判定按汉字算，日文汉字也会被换掉。
- **节日图的主题 / 叙事 / 季节类方向保留、张数不变**：只在同一个节日里换场景、情节、地点或时段，不换成别的节日、不带到冲突的季节；小变化、三处组合、二次大变化和 DNA 6 张都守这个节日。
- 什么算节日图：公共节日是画面主要内容（圣诞、万圣、复活节、感恩节、情人节、春节、中秋、独立日……）；生日、婚礼、单纯季节不算；角落一两个节日小元素不算。
- 这一轮的附言明确点名换节日（「做成万圣节版」）时听人的，P18 也不拦。

## 方案

```mermaid
flowchart LR
    Intake["拆解 S02 / 画面档案 P13 / S02K"] --> S02H["S02H 节日与中文字识别 P20"]
    S02H --> Locks["表 fission_locks（每份拆解一条）"]
    Locks --> Plan["plan_batch / plan_derived"]
    Plan -->|"holiday_lock + D05/D06/D07 holiday_change"| P05["P05 策划"]
    Plan -->|"中文文字单元强制 D49 改英文"| P05
    P05 --> P18["P18 复核：第 6 类 换了节日"]
    P18 --> P06["P06 编译：no_chinese_text；提示词有汉字退回"]
    Plan -->|"节日要求 + english_text_only"| DNA["mooya /pattern-dna/compile"]
    SmallImgs["小变化成图"] --> P19["P19 底图：换了节日或残留汉字判 fail"]
```

1. **识别（S02H / P20）**：拆解流程在 S02K 之后看节日（name / name_en / evidence）与中文字（原文、位置、对上的文字单元）；程序丢掉没有汉字的条目、核对单元编号。按拆解存 `fission_locks`；没识别成不挡拆解，`plan_batch` / `plan_derived` / DNA 补批开头 `locks.ensure` 补（老图在下一次策划前补上）。人用 `podctl seed locks <S> --holiday 中文名:英文名 | --no-holiday --by` 改节日，人改过的不被自动识别覆盖。
2. **节日锁**：每一组 `plan_group.holiday_lock`（`HOLIDAY_RULE`）；主题叙事字段的 `big_change` 换成字典的 `holiday_change`；P18 `review_group.holiday` + `user_direction_request`，第 6 类冲突「换了节日」；P19 `reference_summary.holiday`。
3. **中文字**：对得上文字单元的每个槽位强制 D49（`slot.forced`，理由 `chinese_text`，不算在几处里、不经 P14）；`plan_group.chinese_text`（`CHINESE_RULE`，没对上单元的写进联动）；`to` 引号里是汉字或漏写的退回一次、仍不合格丢弃 `chinese_text_left`；方向记 `no_chinese_text`、`originalize.reason = chinese_text`，P06 照它改写；P06 提示词出现汉字一律退回（对所有图）；P19 `reference_summary.no_chinese_text`。
4. **DNA**：deer-flow 在 `user_requirement` 后加一句英文节日要求，有中文字时带 `english_text_only`；mooya（11-25 20:41 上 5175）开着时含汉字的文字改成「译成英文」、编译后删汉字并追加英文句。

## 契约（代码）

- `stages/locks.py`：`LOCKS_STAGE` S02H / `LOCKS_PROMPT` P20、`settings` / `enabled`、`get_record` / `for_analysis` / `for_seed`、`chinese_by_unit`、`check_seed(force=)` / `check_quietly` / `ensure`、`parse_holiday` / `set_holiday`、`show`、`summary_text`、`HAN`、`has_han`。
- 表 `fission_locks`（`analysis_id` 主键，`holiday_json` / `chinese_json` / `detail_json` / `source` / `decided_by` …）；`db.TABLES`、`maintenance.purge_old` 跟着删。
- `fields.holiday_change(fid)`；字段字典 D05 / D06 / D07 `holiday_change`。
- `stages/plan.py`：`FORCED_CHINESE`、`CHINESE_RULE`、`HOLIDAY_RULE`、`CHINESE_TEXT_LEFT`；`chinese_units`、`_forced_label`、`chinese_shortfall`（`GroupCheck.chinese`）、`_forced_missing`、`mark_locks`、`_locks_record`；`_group_input(..., locks)`、`_slot_for_prompt(slot, holiday)`、`_field_for_prompt(info, kind, holiday)`；`CoherenceReviewer(holiday=, hint=)`；`_reference_summary(profile, locks)`；批次 / 预览 / 试策划带 `locks`。
- `subjects.inventory` 文字单元带 `chinese_text`；`forced_pair` 带 `chinese_text`。
- `stages/common.variant_view` 带 `no_chinese_text`；`stages/job._validate_p06` 查汉字。
- `dna.py`：`holiday_requirement`、`lock_request`、`compile_image(locks=)`（批次 `dna.locks`）；`mooya.Client.compile_pattern_dna(english_text_only=)`。
- CLI `seed locks`、`seed show` 的 `fission_locks`；doctor「裂变节日锁与中文字」；`ui.DROP_REASON_LABELS` 加 `chinese_text_left`。
- 配置 `plan.fission_locks: {holiday, chinese_text}`（缺省全开）。

## 范围外

- 候选表第一行的「原图案」（从参考图提取的那张）仍保留原来的中文字。
- 已经策划好的方向（排队中的）不重做。
- 出图后不做抽检（沿用 11-19 的决定）；P19 只看二次大变化的底图。
