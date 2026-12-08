# Progress — POD 裂变方向合理性治理

[Last Updated: 2026-11-19]

## 当前阶段

2026-11-19 21:25:29 已上线（29 个文件，以 21:02:33 的线上为底三方合并到 `.pod-coherence-merge` 再拷入），线上 `podflow.yaml` 已开 `plan.coherence_review` 与 `plan.derived.base_check`。下一步看上线后第一批策划与候选表。

## 已完成

- 只读查库定位三张图的根因（见 README「起因」），用户定：带主题的主体优先换成新主题里的对应物；校验放在出图前（硬校验 + P18 + P19）。
- 档案层：P13 `theme_tie`（单元 + 配色）、schema、`profile.theme_tags` / `palette_theme`、单元 / 组合 / 覆盖池 / P14 输入带上。
- 规则层：字典 D05 / D06 / D07 `big_change` 重写（去掉跨节日、跨季节示例），小变化 / 大变化层规则、`BIG_RULE` / `DERIVED_RULE` / `COVERAGE_RULE`、P05（主题绑定段、`theme_fit` 输出、换容器时装的东西跟着换）、P06、P07、P14 同步。
- 程序：`theme_bound` / `theme_fit` 核对与 `theme_conflict`；`GroupCheck` 取代 `coverage_validator`（覆盖 / 主题 / 复核合在一次退回）；P18 `CoherenceReviewer`（失败放行）；P19 `gate_bases` + 表 `base_checks`；批次记录 `theme_bound` / `coherence` / `base_check`；`doctor` 一项；`plan --dry-run [--fields]`。
- 测试：新 `tests/test_theme_coherence.py` 19 个；conftest 默认关掉复核与底图检查，假 P18 / P19 默认 pass。
  - 副本 SQLite 全量 948 过；合并副本 SQLite 全量 970 过（303 / 337 / 330，含 longretry 新增的用例）。
  - Postgres（网关容器，两把锁）：合并副本 theme_coherence / coverage / derived_big / maintenance_purge / db_retry / theme_scope / auto_retry 77 过。
  - 42 项变异全抓到（`/work/tmp/coherence-mutate.py`、`coherence-mutate2.py`；补了「复核不过却没写意见要退回」一个用例）；ruff check 干净；SkillScan 与底稿相同（8 项）。
- 隔离环境真调（`/work/tmp/coh-dry-home`，SQLite，复制 S433 / S434 / S445、F408 / F410 / F425 的行；用完已删，重搭用 `/work/tmp/coh-dry-setup.py`，结果 `/work/tmp/coh-dry-*.json`）：
  - S434 / F410 `--fields D05`：海滨夏日问候（棕榈、太阳、贝壳、SUMMER / hello、海洋配色）、秋日苹果丰收，theme_fit 全、P18 过，不再有圣诞树留在新主题里。
  - S445 / F425 `--fields D07`：雪人换成浇水壶角色（花田）/ 面包角色（秋雨面包房），13 项 theme_fit 全 converted，兔子与「大物件角色 + 小动物」的卖点保留。
  - S433 / F408 小变化：S2 被 P18 退回重写仍不过、丢 `coherence_rejected`，其余文字与主体一致。
  - `plan --derive-from B814 --dry-run`：P19 排除 V23340；P18 / P19 加「普通买家第一眼」原则后，P19 判 IMG38249（咖啡文字配可乐瓶）不过，IMG38121 / IMG38168 过。
  - 耗时：P05 一组 1–6 分钟，P18 16 秒–2 分钟，P19 每张 20–50 秒。
- 上线：备份 `/work/backups/pod-blanket-skill-20261119-212528-before-coherence.tgz`、`podflow.yaml.bak-20261119-coherence`；21:26:34 worker 交接，之后出图 / 套图 / Temu 照常；线上 doctor「裂变合理性核对」ok（P18 用 gpt-6.1-sol-high），`base_checks` 表已建。

## 下一步 / 待手测

- [ ] 上线后第一批新策划：`plan_json.coherence` 的 flagged / rejected / theme_conflict 占比、`review.errors`（P18 调用失败数）、二次大变化 `base_check.excluded`；丢弃过多时看 `dropped` 的 issues 调 P18。
- [ ] 候选表里主题大改的图不再出现原主题标志物，文字和主体是一类。
- [ ] 595 张参考图的档案是 11-19 前写的、没有 `theme_tie`（doctor 列出）：主题叙事槽位没有 theme_bound 硬核对，只靠新规则 + P18；常用的按需 `podctl seed describe <S> --force` 补。

## 阻塞项

- 无。
