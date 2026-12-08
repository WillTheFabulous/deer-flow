# 既有角色原创化 + P06 容错（pod-blanket）

[Last Updated: 2026-11-04]

## 背景

2026-11-04 一天 P06（生成指令编译）失败 44 个，三类原因：

- **既有角色冲突（约 32 个）**：F102（S110 圣诞骷髅群像 =《圣诞夜惊魂》）、F101（S107 圣诞绿怪 = 格林奇）。项目约束 `default_positioning` 写着「不出现可识别的既有角色」，策划出的方向却要求原角色照留，P06 按优先级判冲突写 blocked——判得没错，错在上游没有任何环节标记「这个单元本身就是 IP 角色」。F102 还在自动开新批次。
- **输出断尾（7 个）**：18:30–19:05 上游返回的外壳写到 `"next_action": "…",` 就停了，少最外层的 `}`；这段时间被退回 95 次（平时一天最多 1 次），81 份原文补一个 `}` 全部能解析。LiteLLM 无报错、`llm.max_tokens` 为 null，不是长度截断。
- **个别（5 个）**：1 个被提示词里「未取得预算批准令牌时只返回指令」带偏，自己要预算令牌；另 4 个（二次大变化保留项与底图不符 2、换主体清单不够 1、原因为空 1）这次不处理。

另外：每个被拦的任务都花 2 次调用——`_validate_p06` 在 blocked 时仍要求写满提示词，逼模型重答一次，第二次照样 blocked。

## 用户决定

- 2026-11-04：IP 参考图「照样做，但角色都换成原创」：每个方向都必须把这些角色换掉，只沿用构图、配色和画风；小变化会因此变成「换掉角色 + 两处改动」。（备选「拆解完就拦下」「放宽保留原角色」未选。）
- 2026-11-05：作品关联文字（格林奇台词这类）也像角色一样识别、每个方向强制改写成原创文字；改之前出的 7 张残留原角色的图由用户自己在候选表里处理。

## 范围与做法

1. **断尾容错**（`llm._closed_tail` / `_parse_objects`）：整段解析失败时，截断点在外壳顶层（括号只差最外层 `}`、不在字符串里）才去掉结尾逗号补 `}`；补出来的照常走外壳与 result 校验，记事件 `stage_output_repaired`（`closed_tail: true`）。截在字符串里、截在 result 里的不补。
2. **blocked 不再重答**（`llm.run_stage(skip_extra_when_blocked=…)`，只有 P06 打开）：外壳 status 是 blocked / failed 时不跑 `extra_validate`，`step_s06` 直接带原因停下。
3. **P06 收尾段**：删掉「预算批准令牌」那句；写明预算、计费、提交由程序负责，不检查审批回执 / 新系列版本，`rights_status: unknown` 不是 blocked 理由。
4. **S02K 既有角色识别（P16，`stages/known.py`）**：画面描述之后，把角色 / 物件单元（`unit_id / name / kind / object_ids / parent / en`）和图案图给 P16，返回 `known_units: [{unit_id, source, evidence}]`；通用形象（圣诞老人、雪人、骷髅、南瓜灯……）不算。按拆解存 `known_characters`（只加表）；拆解时没识别成不挡拆解，正式策划前 `known.ensure` 补一次（预览不补、不花钱）。`podctl seed known S01 [--show] [--force]`、`--set U02,U03 / --clear --by <人>`（人改过的不被自动识别覆盖）。`subjects.inventory` 给命中的单元带 `known`。
5. **策划强制换主体（`stages/plan.py`）**：
   - `unit_pools`：known 单元（组和成员都标了只取组，`known_units`）和与它们成员重叠的单元上的组合从小变化 / 三处组合池拿掉；`forced` = 这些单元的 D09（`subjects.forced_pair`，不受系列锁定、单元否决、小档限制）。
   - `plan_slots`：小变化、单字段大改、三处组合每个槽位带 `forced`（不算在 `FIELDS_PER_KIND` 里）。
   - P14：有强制换主体就调（不再只看 `small_swap_ratio`）；known 单元只要 `plan.known_cast_count`（缺省 6）套、带 `known_character`，备用的只拿来和做过的去重，槽位轮流用；强制换主体不参与 `duplicate_swap`。
   - `_fit_task`：先挑出强制换主体（按 unit_id；只有一处强制、槽位里没别的 D09 时没写 unit_id 的也算），少一处丢弃（`known_not_swapped`）；对上的接在 changed_fields 最后（标 `forced`），另写 `originalize: [{unit_id, unit_name, unit_en, to, drop_traits}]`。
   - 二次大变化：底图已换过，方向照抄父方向的 `originalize`（`in_base: true`），不再强制换。
   - `variant_view` 带 `originalize` 给 P06 / P07；批次 plan_json 记 `known`（单元、出处、几套原创主体、`off_roster`、补做的识别）。
   - 提示词：P05（强制换主体的写法、不算在几处里、preserve 不写原角色）、P06（originalize 优先于保留项，不写作品名角色名，drop_traits 图生图写明不留，不要因为有既有角色写 blocked）、P07（还认得出原角色判 fail）、P14（known 单元给原创、不是换皮）；`plan_group.forced_rule` 每次调用也带一份。
6. **回退**：`plan.known_characters: false`（拆解不识别、策划不强制换；识别结果留着不用）。
7. **作品关联文字（2026-11-05）**：P16 的 units 加上文字单元（`known.KNOWN_KINDS = character / object / text`），只标台词、角色名、作品名，通用节日祝福不算；`plan.forced_field(unit)`：文字单元强制 D49（文字内容，`REWRITE_FIELD`），角色 / 物件仍是 D09；`_forced_info` 按字段补字段信息；`swap_spots` 只收 D09 的强制改动（文字不要 P14 清单）；`_take_forced` 按「unit_id + 字段」对，没写 unit_id 的那处按字段认；`originalize` 每项带 `kind` / `field_id`；`_group_input` 的文案库把强制字段算上；预览标「…·改写成原创」。提示词：P16（文字判断规则）、P05（D49 强制改写：照文案库风格、行数长短排版相近、原文字的词一个不留、to 写全加引号）、P06（kind text 的换成新文字、图生图写明原文字整段换掉）、P07（还能读出原来的词判 fail）。

## 不在范围

- 识别之外的 IP 风险（品牌标识、商标、文字）仍由系列排除项和 P06 / P07 管。
- 没有可变单元清单的图（按字段策划）不识别、不强制换。
- 已经出的方向不追溯；F102 / F101 已出的图要人工看有没有残留原角色。

## 关键文件

`scripts/podflow/stages/known.py`（新）、`prompts/P16.md` + `schemas/P16.result.schema.json`（新）、`scripts/podflow/{llm,subjects,db,maintenance,cli}.py`、`scripts/podflow/stages/{plan,seed,job,common}.py`、`prompts/P05/P06/P07/P14.md`、`schemas/P05.result.schema.json`、`config/podflow.example.yaml`；测试 `tests/test_known_characters.py`（新）、`tests/test_p06_tolerance.py`、`tests/test_reference_profile.py`、`tests/conftest.py`（假 P16）。
