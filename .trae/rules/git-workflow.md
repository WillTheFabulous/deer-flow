---
description: "[deer-flow] 分支与合并规范（fork，薄规则）——通用流程以 mooya_tool_collection/.agents/rules/git-workflow.md 为准；本仓库保留验证命令、上游同步例外与 fork 文档指针。"
alwaysApply: true
---

# 分支与合并（deer-flow fork）

通用流程统一维护在 `../mooya_tool_collection/.agents/rules/git-workflow.md`（若路径不可读，按下面要点执行）：

- 不在 `main` 上开发；分支名 `<类型>/<修改内容>-<负责人>-<YYYYMMDD>`（`feat` / `fix` / `hotfix` / `chore`，全小写连字符，负责人 `willthefabulous`）；开工前 `git switch main && git pull --ff-only origin main` 再建任务分支。
- 提交信息按 `type(scope 可选): 中文简述`，不超过 50 字。
- 任务分支推到远端并保留，不删除已合并分支；每次 push 任务分支前 `git fetch origin && git merge origin/main`，冲突解决后重跑受影响检查；只用 merge 同步，不用 rebase，不强推。
- 默认只推任务分支；**合并进 `main` 必须先征得开发者明确同意**（汇报后问「是否合并进 main 并推送？」并等明确答复），同意后才 `git switch main && git merge --no-ff <任务分支>` → 在 `main` 上跑检查 → `git push origin main` → 切回任务分支。不走 PR；禁止强推 `main`、删除 `main`、`reset --hard` 丢历史。

本仓库（fork）差异：

- 受影响检查：后端 `cd backend && make test`、`make lint`；前端 `cd frontend && pnpm check && pnpm test`；fork 代码另跑对应 fork 测试。
- **上游同步例外**：同步 `upstream/main` 时按 `feature-plans/upstream-sync-2026-09/README.md` 与 `.cursor/rules/Upstream-Sync-Protocol.mdc` 的固定流程（备份 tag → 临时 worktree 重建 → 跑 lint + 全量单测 → 用户确认后 `git push --force-with-lease origin main`），这是唯一允许改写 `origin/main` 的场景。
- 新增、修改或删除 fork 补丁时，同步更新 `feature-plans/upstream-sync-2026-09/README.md` 的「fork 补丁清单」。
- 服务器只部署 `main`；部署与运维见 `DEPLOYMENT.md`；上游通用贡献流程见 `CONTRIBUTING.md`（仅作上游参考）。
