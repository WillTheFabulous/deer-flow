# Progress — POD 裂变 50 张升级

[Last Updated: 2026-11-20]

## 当前阶段

**11-20 裂变出图改走 c 线路的验收**（mooya `test-runs/runs/2026-11/20261120-pod-fission-sunburst-c-probe`）：c key 上的 `gpt-image-2.5-sunburst-c` 跑候选图文生图 / 图生图 / 图案提取，26/26 成功、全部 1856x2304、p90 不超过 146 秒，每张 $0.019854，是 2.5 key 同一请求的 59%–83%。但 15/26 次落在 output_tokens 160–230 的低档渠道，1:1 看纹理发软、小字乱码，按冻结判据 E / F 不过。用户看完对照表定：**图生图与图案提取换 c、文生图留 2.5**。21:39 引擎上线 fanout 条目的 `modes`，21:42 配置改为 sunburst `[t2i]` + sunburst-c `[i2i]`、`pattern_extract.models: [gpt-image-2.5-sunburst-c]`；21:46 后图生图全走 c，c 第一级 46/47 成功、p90 101 秒（详见 memory-bank progress 同日条目）。**待看**：明天对账单（c key 调用涨、2.5 key 降，算实际省多少）；两三天内看候选表选中率与 c 线路低档渠道占比（output_tokens 160–230），明显变差就按 DEPLOYMENT 回退。

线上按 50 张在跑：16:02 修好 S06（每方向 1 张、DNA 读得到提示词），17:30 上 DNA 与 P05 同时编 + 编不成补批，18:13 mooya 6 条并发编译上 5175（单次 230 → 55 秒）。**11-17 DNA 输出意图改为跟随识图**（修单幅参考图出 2×2 四宫格）。剩下：看第一批新 DNA 图、手测候选表行数与占比、第一次真实补批。

## 已完成

- mooya：`services/service_pattern_dna.py` + `POST /api/service/v1/pattern-dna/compile`；scope `pattern_dna`；`assert_service_api` 298 项过
- POD：`podflow/dna.py`、`mooya.compile_pattern_dna`、plan 接入 DNA + 2:1 抽签、`step_s06` DNA 跳过 P06；DNA 走 `submit_client`
- 线上 `podflow.yaml`：S9/B22/D13 + DNA6 + `round_image_cap: 50`；备份 `podflow.yaml.bak-20261113-fission50`
- 5175：热拷三文件 + restart；deerflow 令牌 + S320 种子图 compile → 6 条（04:56 另一会话换的 ossdirect 镜像已带上这三个文件）
- 2026-11-13 13:43 热修（`.pod-autoretry-wip`）：DNA 编译单独等 `plan.dna.timeout_seconds`（缺省 600，14:19 线上调到 1800）；`doctor._round_images_text` 导入修正
- 第一轮真实裂变（热修后重跑）：F298 37 个方向、F299 31、F303 33、F304 36、F305 37、F307 33；F301（S331）只出 10 个（P05 照系列联动规则 S331-F01-C10 拒绝，见 `.pod-temu-NOTE.md` 14:30 条）
- 2026-11-13 16:02 修复 A（`.pod-fission-wip`，只上 `stages/job.py`）：
  - 14:00 查库发现：S06 读 `variant_view`（没有 `gen_mode` / `dna`），大变化 / 组合 / 二次大变化每个方向又补成文生图 + 图生图 2 张（一轮约 79 张），DNA 方向全部「没有编译好的提示词」失败
  - `step_s06` 改读方向原始 plan（`_variant_plan`）给 `sync_slots` 和 `_dna_render_spec`；抽中图生图后授权才受限的改出文生图
  - 线上验证：16:02 后 `slots_synced` 0 次、新进 S06 的都是 1 个槽位；DNA 16:02–17:20 出完 59 个、0 失败；`job redo` 重出 24 个失败的 DNA 任务（B600 / B601 / B603 / B604）
- 2026-11-13 17:30 修复 B（`.pod-fission-wip`，17 个文件 + 新 `dna_backfill.py`，新表 `dna_backfills`）：
  - DNA 编译在 `plan_batch` 开头放 daemon 线程，P05 后 `wait()`；编不成普通方向照常落库、记补批，巡检到点拉起单实例 `plan --dna-due` 补一批只有 DNA 的方向（`plan.dna.backfill`：3 次、10 分钟起翻倍）
  - DNA 计划指纹带提示词（不修的话 29 个带 DNA 的系列下一轮就撞唯一约束）；DNA 提示词写给槽位里每个模型家族
  - `plan.mode_ratio: null` = 不抽签（回退开关）；测试默认配置这样写，老用例按双开跑
  - 挑选卡写「1 张图（文生图或图生图）」；doctor 一轮约 50 张（含 DNA 6，二次大变化约 13）、新项「Pattern DNA 补批」
  - 测试：`test_fission_upgrade.py` 7 个新用例；SQLite 全量 875 过 0 失败（底稿那 11 个也好了）；Postgres 33 过；7 项变异全抓到
- 2026-11-13 18:13 mooya 6 条并发编译上 5175：`compile_matrix` 识图一次后 `asyncio.gather` + `MATRIX_COMPILE_CONCURRENCY`（8），顺序按 档位 × 链路；`assert_service_api` 301 项、并发上限改 1 的变异抓到；用户选不排空，等 17:30 前起的旧代码策划进程跑完（18:10）后热拷 + restart，6 个套图按断点续跑；deerflow 令牌实测 55 秒回 6 条

- 2026-11-17 DNA 输出意图跟随识图（用户报 IMG34671 / IMG34703 四宫格重复，单独用 mooya 工具时没有）：
  - 根因：线上 `plan.dna.output_intent: seamless_pattern`，mooya 照着编四方连续，sunburst 把单幅构图整幅平铺成 2×2；IMG34703 的提示词原文是「把非重复的单幅布局改成四方连续」。mooya 单独工具识图后会把意图改成独立图案。11-13 起 888 个 DNA 方向 887 条带 four-way / tileable，S02 拆解约一半参考图是单幅（scene 456）、约两成是混合（mixed 174）
  - deer-flow：`dna_settings` 缺省 `auto` + 取值校验；`compile_pattern_dna` 取值 `auto` 时不带这个键；`dna.batch_record` 收拢两处批次摘要并加 `output_intent`；方向 plan 记 `dna.output_intent`；样例 yaml 改 `auto`。mooya：`/pattern-dna/compile` 缺省 `auto`（识图后 `resolve_output_intent`），返回 `output_intent`
  - 测试：`test_fission_upgrade.py` 新增 3 个用例、另加 1 条断言（缺省请求不带意图且记进批次 / 方向、写具体值时原样透传、非法值 `ConfigError`、缺省读出 `auto`）。SQLite 全量 903 过、0 失败（32 分钟）。6 项变异中 5 项单独变红；没抓到的那项是 `dna.py` 里的缺省改回，被样例 yaml 的 `auto` 兜住，线上也读样例
  - 上线：线上 `podflow.yaml` 17:44 改成 `auto`（备份 `/work/backups/podflow.yaml.bak-20261117-dnaintent`，回退只改回这一行）。mooya 17:43 拷进 5175，17:49 随另一会话排空后的 HUP 生效。真调结果：S347 / S356 → `standalone_pattern`，S476 → `other_organization`
  - 存量：已出的 DNA 候选不动，人工不选即可

## 下一步 / 待手测

- [x] 第一批按新意图出的 DNA 图（11-17 17:58 起的 B910–B917）：批次与方向都记了 `dna.output_intent`。8 批里 `standalone_pattern` 4 批（F455 / F456 / F458 / F459）、`other_organization` 3 批、`seamless_pattern` 1 批（F454），不再一律四方连续。抽看 F455（S480 柯基贴纸风）、F459（S492 酋长与动物单幅）的 4 张独立图案 DNA，都是完整单幅、没有 2×2；F453（S479，其他）6 张是满版宠物头像 + 条纹，也没有四宫格

- [ ] 候选表约 50 行（原图批次 ≤ 37 + 二次大变化 13）、约 2:1 图生图，含 6 条 Pattern DNA 标题（看 11-13 下午殷慧敏那 15 张）
- [ ] 主体少的图：约 S6+B23+D15+DNA6
- [ ] 授权受限参考图：DNA / 小变化不卡死在纯 i2i
- [ ] DNA 补批第一次真实发生时看：原批次照常出图、`plan --dna-due --preview` 有记录、补出的批次任务明细写「补 Pattern DNA」
- [ ] （2026-11-23 从 activeContext「下一步」迁来）第一轮 11-07 新规则（新图或「继续裂变」）：覆盖率分布与 `low_coverage`、P05 单次 token / 时长、主题方向跳出原主题、换主体不跨大类、二次大变化 preserve 条数、`report qc` 判定分布（一两周后决定开不开自动修复）；连带 11-05 的档位 / 配色大改 / 增删元素 / 出图负载；重拆 F01–F22 待用户定（见 pod-blanket-agent progress 顶部两条）。11-04 既有角色 / 11-05 关联文字：F101 新一轮不再因台词跳过或被拦、出图换成原创文字（见 pod-known-characters progress）。11-19 合理性治理一起看：`theme_conflict` / `coherence_rejected` 占比、P18 失败数、`base_check.excluded`（见 `feature-plans/pod-fission-coherence/progress.md`）

## 阻塞项

- ~~业务库角色 `pod_blanket` 连接数常年顶到 60/60~~（11-13 下午一小时十几次「too many connections」，worker / temu 后台启动即失败、二次大变化没拉起来过一次）：2026-11-17 19:26 已修，用户选只改引擎、不限并发也不调上限。拆解 / 策划 / DNA 编译等模型时放下连接（原来只有 worker 放），后台任务连库重试约 2 分钟，连接数满报 `db_busy`。见 `.pod-temu-NOTE.md` 11-17 19:26 一节、`memory-bank/progress.md` 同日条目。待下一批十几张图进来时读回连接数。
