# 分支与合并规范（fork 专属）

> 本文件是 fork（`WillTheFabulous/deer-flow`）自己的协作规范；上游 `CONTRIBUTING.md` 保持原样，上游同步时不冲突。团队统一使用 Trae：通用分支流程统一在 `../mooya_tool_collection/.agents/rules/git-workflow.md` 维护，本仓库 `.trae/rules/git-workflow.md` 只保留 fork 差异与指针。

- 不在 `main` 上开发。开工前 `git switch main && git pull --ff-only origin main`，再建任务分支。
- 分支名：`<类型>/<修改内容>-<负责人>-<YYYYMMDD>`，全小写、连字符分隔。
  - 类型：`feat`（功能）、`fix`（缺陷）、`hotfix`（生产紧急修复）、`chore`（依赖、工具、构建、文档等维护）。
  - 修改内容：英文 kebab-case，说清改了什么；不用 update / changes / test 这类笼统词。
  - 负责人：GitHub 用户名小写（`willthefabulous`）。日期：创建分支当天（北京时间）。
  - 例：`feat/add-job-retry-willthefabulous-20261210`、`fix/handle-provider-timeout-willthefabulous-20261210`。
  - `release/<版本>` 只在需要冻结发布时临时建，发布后打 tag 并删除。
- 一个分支只做一件事；范围或负责人变了就新建分支。
- 提交信息按 `type(scope 可选): 中文简述` 写，简述不超过 50 字。
- **任务分支保留**：合并进 `main` 后，本地与远端的任务分支都不删，留作 git 记录；已合并的分支不再追加提交（新任务新建分支）。
- **日常：只推任务分支，push 前先同步 `main`**：
  1. 在任务分支上提交、跑完受影响检查（后端 `cd backend && make test`、`make lint`；前端 `cd frontend && pnpm check && pnpm test`；改了 fork 代码另跑对应 fork 测试）。
  2. 每次 push 任务分支前：`git fetch origin && git merge origin/main`（把最新 `main` 合进任务分支；有冲突就解决，再重跑受影响检查）。
  3. `git push -u origin <任务分支>`（首次）或 `git push origin <任务分支>`。默认只推任务分支，不推 `main`。
  4. 同步分支一律用 merge，不用 rebase（分支已推送并保留，rebase 需要强推）；不强推。
- **合并进 `main`：必须先征得开发者明确同意。**
  - 跑完检查并汇报（改了什么、为什么、验证命令与结果、风险、未执行项）后，**明确问开发者「是否合并进 main 并推送？」并等答复**。
  - 只有开发者明确同意（「合并」「可以合并到 main」等）后才执行：`git switch main && git pull --ff-only origin main` → `git merge --no-ff <任务分支> -m "<type(scope 可选): 中文简述>"` → 在 `main` 上再跑一遍检查 → `git push origin main`，再 `git switch <任务分支>`（分支保留）。
  - 没有明确同意（没回复、「继续」等含糊答复）时，**不切 `main`、不 `git merge`、不 `git push origin main`**，只做任务分支上的提交与推送。
- 禁止强推 `main`、禁止删除 `main`、禁止 `reset --hard` 丢历史；共享分支用 merge 同步。解决冲突后重跑受影响的检查。
- **上游同步例外**：同步 `upstream/main` 时按 `feature-plans/upstream-sync-2026-09/README.md` 与 `.cursor/rules/Upstream-Sync-Protocol.mdc` 的固定流程（备份 tag → 临时 worktree 重建 → 跑 lint + 全量单测 → 用户确认后 `git push --force-with-lease origin main`），这是唯一允许改写 `origin/main` 的场景。
- 合并前在汇报里写清：改了什么、为什么、验证命令与结果、风险与未执行项（未跑的写「未执行」及原因）。
- 新增、修改或删除 fork 补丁时，同步更新 `feature-plans/upstream-sync-2026-09/README.md` 的「fork 补丁清单」。
- 服务器只部署 `main`；部署与运维见 `DEPLOYMENT.md`。上游通用贡献流程见 `CONTRIBUTING.md`（仅作上游参考）。
