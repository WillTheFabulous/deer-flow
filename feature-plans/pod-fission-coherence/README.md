# POD 裂变方向合理性治理（主题绑定 + 出图前三道校验）

[Last Updated: 2026-11-25]

> **2026-11-25 节日图例外**（`feature-plans/pod-fission-holiday-text/`）：S02H 认出是公共节日主题图的，主题 / 叙事 / 季节大改不再「换成另一种主题、可以跳出原主题」，改成在同一个节日里换场景、情节、地点或时段（字段字典 `holiday_change`，`plan_group.holiday_lock`）；theme_bound 里属于这个节日的单元多半写 compatible。P18 多第 6 类冲突「换了节日」，P19 多「换了节日」「还留着汉字」两项。下面的主题绑定规则对非节日图照旧。

## 起因

用户 11-19 报三张不合理的裂变图，只读查库后确认矛盾都在 P05 策划时就写定，P06 只是照编：

| 图 | 参考图 | 方向 | 矛盾 |
| --- | --- | --- | --- |
| IMG38835 | S445 雪人 + 垂耳兔冬日节庆 | V23972 季节场景大改（图生图） | 策划写「两位换夏装去海边营地」，自己补「雪人以童话角色出现在夏日、不画融化」 |
| IMG37911 | S434 唯一主体是圣诞树 | V23238 主题改万圣节（文生图） | 保留「深浅绿分层针叶树」和「红色底面，不另换配色」，只换挂饰和文字 |
| IMG39341 | S433 可乐瓶罐冰饮 | V24495 二次大变化，底图 IMG38249（V23347 小变化） | 底图文字整段改成 "COFFEE DAYS KEEP ME Smiling"，17 个瓶罐只能换格纹；二次大变化又把瓶罐列为保留 |

根因：

- 字段字典 D05 / D06 / D07 与 P05 要求「主体的身份、数量和画法保留」，示例还写着「圣诞换成万圣节或海边夏日」「雪夜换成夏日海滩」；配色算另一个字段，主题大改时策划默认不动。
- 换皮（覆盖改动）不许换主体，文字却能随构思整段换题材。
- 二次大变化自动拿没人看过的小变化图当底图。
- 合理性只有 P05 自查（coherence_checks），P07 只抽三成小变化。
- 系列规则（P04）其实留了口子（F410「仍以一个植物大类主视觉」、F425「冬装转为相应装扮」），卡死主体的是字典与 P05 那句。

## 用户已定（2026-11-19）

- 带主题的主体：**优先换成新主题里的对应物**（同一大类，位置、大小、姿态、数量、画法不变），没有合适对应物才改选兼容主题。
- 校验放在**出图前**：程序硬校验 + 独立复核（P18）+ 二次大变化底图把关（P19）；出图后不加抽检。

## 方案

```mermaid
flowchart LR
    P13["P13 画面档案（theme_tie）"] --> P05["P05 策划"]
    P05 --> HardCheck["theme_fit 核对"]
    HardCheck -->|"不全：退回一次"| P05
    HardCheck --> P18["P18 合理性复核"]
    P18 -->|"rewrite / drop：退回一次"| P05
    P18 -->|"第二次仍不过"| Dropped["丢弃 coherence_rejected"]
    P18 -->|"pass"| Confirm["自动确认 → P06 → 出图"]
    SmallImgs["小变化成图"] --> P19["P19 底图检查（按图缓存）"]
    P19 -->|"pass"| Derived["二次大变化策划"]
```

1. **档案层**：P13 给每个可变单元写 `theme_tie`（单元本身绑定的主题 / 季节 / 节日 / 题材），`palette.theme_tie` 写配色绑定的主题。`profile.theme_tags` 规范化（去重、≤12 字、≤4 个）；`subjects.inventory` / `_pair` / `unit_for_prompt` / 覆盖池 / P14 输入都带上。旧描述没有时为空（零足迹），`doctor` 列出，补用 `podctl seed describe S --force`。
2. **规则层**：字典 D05 / D06 / D07 的 `big_change` 去掉跨节日、跨季节示例，主体是否保留身份按 `theme_tie` 分流；小变化层规则与 `COVERAGE_RULE`：文字只写画面上真画了的东西；`BIG_RULE` / `DERIVED_RULE` / P05 加主题绑定与 `theme_fit`，二次大变化要修掉底图里与新主题冲突的残留、文字与主体题材不一致不当保留项；P14 带主题的单元候选守同一主题；P06 把 `theme_fit` 的 converted 写成替换；P07 认 `theme_fit`。
3. **程序硬校验**：改主题叙事（D05 / D06 / D07）的单字段大改与二次大变化槽位带 `theme_bound`（绑定的单元，组与成员都绑定只列组；二次大变化去掉底图已换掉主体的单元、底图改过整体配色不列配色）与 `plan_group.theme_rule`；P05 每项都要在 `theme_fit` 写 converted（to）或 compatible（reason）。和覆盖核对合在 `GroupCheck` 里退回一次，仍不全丢弃 `theme_conflict`。
4. **P18 合理性复核**：`CoherenceReviewer` 挂在 `GroupCheck.review` 上，每次 P05 输出通过校验就复核一次（带同一张底图），五类冲突；第一次 rewrite / drop 的意见随退回说明给 P05，第二次仍不过丢弃 `coherence_rejected`；复核调用失败放行（事件 `coherence_review_failed`）。配置 `plan.coherence_review {enabled, kinds}`，模型走 `llm.stage_models.P18`。
5. **P19 底图检查**：`derived_parents(check=run|cached|off)` → `gate_bases`：没查过的并发调 P19，结论记 `base_checks` 表（按图缓存），fail 的不当底图（批次 `base_check.excluded`）；手动 `--parents` 不查；调用失败放行、不记缓存。开关 `plan.derived.base_check`。
6. **试策划**：`podctl plan --family F --dry-run [--fields D05,D07] [--kinds …]`、`plan --derive-from B --dry-run`：真调 P14 / P05 / P18（二次大变化另有 P19），返回方向与丢弃原因，不建批次、不写方向、不编 DNA。

## 契约（代码）

- `stages/profile.py`：`theme_tags(value)`、`palette_theme(data)`、`THEME_TAG_CHARS` / `THEME_TAGS_MAX`。
- `subjects.py`：单元 `theme_tie`；`missing_theme_tags(ctx)`。
- `stages/plan.py`：`THEME_KINDS` / `PALETTE_TARGET` / `THEME_CONFLICT` / `THEME_RULE`、`theme_slot` / `_base_swaps` / `theme_bound_for` / `attach_theme_bound` / `theme_shortfall` / `clean_theme_fit`；`REVIEW_*` / `COHERENCE_REJECTED`、`review_feedback`、`GroupCheck` / `group_check`（取代 `coverage_validator`）、`coherence_settings`、`CoherenceReviewer`、`_coherence_record`；`_run_groups(review_for=, checks=)`、`_collect_tasks(checks=)`；`BASE_CHECK_*`、`base_check_enabled` / `base_checks` / `check_base` / `gate_bases`、`derived_parents(check=, fam=, excluded=)`；`plan_batch(dry_run=, only_fields=)` / `plan_derived(dry_run=, only_fields=)`、`dry_run_result`、`DRY_PREFIX`。
- `stages/common.variant_view` 带 `theme_fit`；`db.py` 新表 `base_checks`（`maintenance.purge_old` 跟着删）；`ui.DROP_REASON_LABELS` 加两个原因；`doctor._coherence_checks`；`cli plan --dry-run --fields`。
- 批次 `plan_json`：`theme_bound {槽位: [单元名]}`、`coherence {flagged, theme_conflict, rejected, review{groups, rounds, calls, errors}}`、二次批次 `base_check.excluded`。

## 范围外

- 出图后的抽检（用户定只在出图前）。
- 老画面档案批量补标 `theme_tie`（按需 `seed describe --force`）。
- mooya Pattern DNA 的 6 张（不经 P05 / P06）。
