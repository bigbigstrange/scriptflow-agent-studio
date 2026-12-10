# Gemini → Codex CLI 确定性开发桥接器（dev_bridge）

本仓库用于落地 **Gemini（结构化规划 & 复核）→ 固定 JSON Schema → Codex CLI（强约束执行器）** 的三层校验开发闭环，为后续阶段性开发「AI 生成留学文稿平台」提供零跑偏、可回滚的工程基础设施。

## 架构与三层校验闭环

1. **上下文自动打包（`context_packer.py`）**：自动汇总目录树、核心配置、Python AST 符号骨架；若 Gemini 返回 `need_more_context`，桥接器自动补读指定文件并重跑规划，严禁脑补。
2. **Layer 1 前置自检**：Gemini 生成 `TaskPlan` 后先自我审查锚点、约束与验收命令；高危操作（删除文件/破坏性命令）强制人工审批。
3. **Codex 强约束执行**：永久铁律写入 `.codex/AGENTS.md`，调用 `codex exec --sandbox workspace-write --output-schema <strict_schema> -o <last_message>` 并通过 `stdin` 传计划，防止 Windows 命令行长度/引号问题。
4. **Layer 2 Python 硬越界拦截 + 独立本地验收**：不轻信 Codex 自述！由 Python 直接比对 `git status` 与计划 `steps[].target`，**多改 1 个未授权文件即刻拦截回滚**，并由本地独立复跑每一步 `verification` 命令。
5. **Layer 3 Gemini 后置复核**：基于客观 `git diff` 与真实退出码判定 `PASS` / `REPLAN_DELTA`（最多重试 `BRIDGE_MAX_RETRIES` 次） / `ESCALATE_TO_HUMAN`。

---

## 快速准备（首次运行前只需做一次）

### 1. 安装依赖并运行环境体检
```powershell
uv sync --extra dev
uv run bridge doctor
```

### 2. 配置 Gemini API Key
复制 `.env.example` 为 `.env`，填入你的 `GEMINI_API_KEY`（默认模型 `gemini-2.5-pro`，可在 `.env` 修改）：
```powershell
Copy-Item .env.example .env
```

### 3. 安装并登录 Codex CLI（Windows 避开 PowerShell 脚本策略拦截，用 `npm.cmd` / `codex.cmd`）
```powershell
npm.cmd install -g @openai/codex
codex.cmd login
uv run bridge doctor
```

---

## 常用命令

```powershell
# 1. 离线演练整条状态机（不消耗任何 API 额度）
uv run bridge run "创建一个测试文件验证桥接闭环" --mock --auto-approve

# 2. 仅生成并自检计划（不调用 Codex 写代码）
uv run bridge run "阶段一 Task-01：搭建 4 个留学资产库配置文件与加载校验单测" --plan-only

# 3. 正式运行完整闭环（含人工确认 + PASS 后自动 git commit 检查点）
uv run bridge run "阶段一 Task-01：搭建 4 个留学资产库配置文件与加载校验单测" --commit

# 4. 【模式 A 推荐，免 GEMINI_API_KEY】由对话中的 Gemini 下发 plan.json，交给本地 Codex CLI 执行 + Layer 2 硬校验
uv run bridge execute-plan .bridge_runs/TASK-001/approved_plan.json --local-only

# 5. 【模式 B】直接执行已审批的计划 JSON 并调外部 Gemini API 复核
uv run bridge execute-plan .bridge_runs/TASK-xxx/approved_plan.json --commit

# 6. 每次新里程碑必须走特性分支 + Gitee PR 合并流程
uv run bridge start-task stage1-task-01
# ...执行计划并三层核验通过后...
uv run bridge push-pr --commit-all --title "[STAGE1-TASK-01] 搭建 4 个留学资产库"
# 若 .env 已填 GITEE_TOKEN，可追加 --merge 一键自动合并 PR 并同步最新 master

# 7. 运行桥接器自身单元测试
uv run pytest -v
```
