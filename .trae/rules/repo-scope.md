---
description: "[deer-flow] 仓库边界——只加载本仓库的规则与 memory-bank；公共规则统一在 mooya_tool_collection/.agents/rules/ 维护；Memory 只写 deer-flow/memory-bank/。"
alwaysApply: true
---

# 仓库边界（deer-flow）

- 当前工作区是 **deer-flow**（POD 机器人，fork）。只按本仓库的 `AGENTS.md`（及 `backend/AGENTS.md`、`frontend/AGENTS.md`）、`.trae/rules/`、`.cursor/rules/` 与 `memory-bank/` 做事。
- Trae 已关闭「Include AGENTS.md in the context」：开工先主动读本仓库根目录 `AGENTS.md`（及所属模块的 `AGENTS.md`）与 `memory-bank/activeContext.md`。
- 通用规则（分支合并、开发验证、回复风格、外部集成）只在 `../mooya_tool_collection/.agents/rules/` 维护一份，本仓库 `.trae/rules/` 只保留 fork 差异与指针；**不要把 mooya_tool_collection 的 memory-bank 或业务文档当作本仓库的上下文来读/写**。
- Memory 更新只写本仓库 `memory-bank/`（读写协议见 `.cursor/rules/Memory-Bank-Protocol.mdc`）；不写、不改 mooya_tool_collection 的 `memory-bank/`。
- 改 `backend/` 前先读 `backend/CLAUDE.md` 与相关模块 `AGENTS.md`；改 `frontend/` 前先读 `frontend/AGENTS.md` 与 `frontend/CLAUDE.md`（详见 `.cursor/rules/Module-Guides.mdc`）。
