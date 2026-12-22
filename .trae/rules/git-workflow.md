---
description: 分支与合并规范——分支名 <类型>/<修改内容>-<负责人>-<YYYYMMDD>；不在 main 上开发；feature 分支完成后本地 merge 进 main 再 push，禁止强推 main；不走 PR。
alwaysApply: true
---
# 分支与合并（fork）

- 不在 `main` 上开发。开工前 `git switch main && git pull --ff-only origin main`，再建任务分支。
- 分支名：`<类型>/<修改内容>-<负责人>-<YYYYMMDD>`，全小写、连字符分隔（类型 `feat` / `fix` / `hotfix` / `chore`；修改内容英文 kebab-case；负责人 `willthefabulous`；日期为创建当天北京时间）。
  - 例：`feat/add-job-retry-willthefabulous-20261210`、`chore/upstream-sync-willthefabulous-20261210`。
- 一个分支只做一件事；范围或负责人变了就新建分支。
- 提交信息按 `type(scope 可选): 中文简述` 写，简述不超过 50 字。
- **合并方式：不走 PR。** 任务分支完成后在本地合并进 `main` 再推送：
  1. 在任务分支上提交、跑完受影响检查（后端 `cd backend && make test`、`make lint`；前端 `cd frontend && pnpm check && pnpm test`；fork 代码另跑对应 fork 测试）。
  2. `git fetch origin && git rebase origin/main`（只对尚未共享的自己的分支），重跑检查。
  3. `git switch main && git pull --ff-only origin main`，再 `git merge --no-ff <任务分支> -m "<type(scope 可选): 中文简述>"`。
  4. 在 `main` 上再跑一遍检查，通过后 `git push origin main`；推送成功后删除本地与远程任务分支（`git branch -d <分支>`、`git push origin --delete <分支>`）。
- 禁止强推 `main`、禁止删除 `main`、禁止 `reset --hard` 丢历史；只 rebase 自己没共享出去的分支；共享分支用 merge 同步。解决冲突后重跑受影响的检查。
- **上游同步例外**：同步 `upstream/main` 按 `.cursor/rules/Upstream-Sync-Protocol.mdc` 的固定流程执行（含 `git push --force-with-lease origin main`），这是唯一允许改写 `origin/main` 的场景。
- 合并前在汇报里写清：改了什么、为什么、验证命令与结果、风险与未执行项。
- 完整规范见 `CONTRIBUTING-fork.md`；上游通用贡献流程见 `CONTRIBUTING.md`（仅作上游参考）。
