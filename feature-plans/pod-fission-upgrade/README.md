# POD 裂变一轮 50 张 + Pattern DNA

[Last Updated: 2026-11-17]

## 目标

把每轮裂变出图压到 **50 张**，并接入 mooya Pattern DNA：

- 每方向只出 **1 张**（取消大变化 / 二次大变化同方向 t2i+i2i 双开）
- 固定 **DNA 6 张**（`low/medium/high` × `dna_only` / `dna_plus`）
- 原方向按 `16:38:22` 同比缩到 **S9 + B22 + D13**
- 整体 **图生图 : 文生图 ≈ 2 : 1**（小变化固定图生图）

## 范围

| 侧 | 内容 |
| --- | --- |
| mooya | `POST /api/service/v1/pattern-dna/compile`：识图 + 编译 6 条提示词，**不出图** |
| deer-flow | DNA kind、单 mode fanout、`plan.round_image_cap` / `mode_ratio` / `dna`、数量配置 |

## 关键决策

- DNA **不移植**进 deer-flow：mooya 编译、POD sunburst 出图（跳过 P05/P06）
- DNA 进同一候选表；类型列写「大变化 · Pattern DNA · …」（飞书选项只认小/大变化）
- 旧方向没有 `gen_mode` 时仍可双开，避免在跑任务被砍半
- 出图方式以方向落库时的 `gen_mode` 为准：S06 读方向的原始 plan（`_variant_plan`），不读给 P06 看的 `variant_view`（11-13 下午因此每方向又补成 2 张、DNA 全失败）
- mooya 编译同步做完才回（6 条约 3 分钟，mooya 侧改并发后约 1 分钟）：客户端只给这一个请求单独等 `plan.dna.timeout_seconds`（缺省 600 秒，线上 1800），不用 `mooya.timeout_seconds`（60）
- 编译在 `plan_batch` 开头放后台线程，和换主体清单、P05 同时跑，P05 后再取结果
- **编译没做成（11-13 用户定）：普通方向照常出图，DNA 之后单独补一批 6 条**（`dna_backfills` + 巡检拉起单实例 `plan --dna-due`，`plan.dna.backfill` 退避 / 次数）；一个普通方向都没出时整批 empty，带 `dna_error` 交 `batch.auto_retry` 重新策划
- DNA 方向的计划指纹带编好的提示词：每一轮的 DNA 都是新方向，不撞 `variants` 唯一约束
- **DNA 输出意图跟随识图（11-17 用户定）**：`plan.dna.output_intent: auto`（缺省）时请求不带 `output_intent`，由 mooya 识图后按 `pattern_organization` 定（单幅 → 独立图案、花型 → 四方连续、其他 → 按识图的组织方式），与 mooya 单独工具、图案管线同一判据；实际用的意图记进批次与方向 plan 的 `dna.output_intent`。写成具体值才整批强制。11-13 至 11-17 线上写死 `seamless_pattern`：单幅参考图（约一半）的 DNA 被编成四方连续，sunburst 把整幅画面平铺成 2×2 四宫格
- 回退：`plan.mode_ratio: null`（大变化回到双开；只删这一行会用样例的 2:1）、`plan.dna.enabled: false`；数量换回 `podflow.yaml.bak-20261113-fission50`

## 数量（适中）

| 种类 | 张数 |
| --- | --- |
| Pattern DNA | 6 |
| 小变化 | 9 |
| 大变化（单字段 13 + 组合 9） | 22 |
| 二次大变化 | 13 |
| **合计** | **50** |

主体少：DNA6 + S6 + B23 + D15 = 50。
