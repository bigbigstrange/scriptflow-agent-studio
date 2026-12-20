# AI 留学口播文稿创作平台（Study Abroad Spoken Script Studio）

面向留学自媒体运营团队打造的**局域网多人协同口播文稿生产与规则自进化平台**。前端采用 Next.js 16 + Linear 纯净灰极简工作台，后端采用 FastAPI + Pydantic 强契约引擎，实现 **「输入选题 → 选择语气风格与多架构 → 共享三源实时调研 → 单次结构化直出 → 批注/微调沉淀写稿规则 → 一键导出提词器 Word」** 的完整生产闭环。

---

## 核心特性

### 1. 确定性主写稿引擎（高并发、低延迟、成本可控）
- **多架构并行出稿**：支持一次选题同时勾选多套小Lin说隐性叙事架构（剥洋葱四层、多实体对比、侦探倒叙、搭积木进化、理想模型+现实摩擦），默认 **16 并发线程池**（可配 `BATCH_MAX_WORKERS`），同批次共享 1 次调研结果。
- **三源共享调研与事实护栏**：融合 **本地权威政策账本（YAML）+ 本地知识库（188 篇文档，严格执行 `fact_only_isolation` 仅取事实不抄旧文风）+ `Gemini 3.5 Flash` 实时官网 Google Search Grounding**，显式执行 `official_live_overrides_local` 冲突裁决，过期旧值自动拉黑。
- **单次结构化直出**：主力模型采用 **`Gemini 4 Hydrogen (Medium)`**，配合 Pydantic `response_json_schema` 单次直出终稿，融合黄金口语标杆与口语衔接词库动态轮换，消除多轮过度润色带来的“AI 味”（实测单篇均价约 **¥0.66**）。
- **0-Token 确定性红线体检**：后端 `critic.py` 与前端 `redline-checker.ts`（5ms 实时标红）同步执行标题字数（`<20` 字）、正文字数（`650–850` 字）、真实案例上限（`≤2`）、书面词/黑话/小红书合规违禁词与立场检查，支持一键清理与提词器 Word（`.docx`）导出。

### 2. 二期：轻量可控规则进化 Agent（V2.2 黄金混合版）
不动已跑稳的主写稿引擎，在成稿编辑页旁挂载旁路规则进化系统，实现 **“改稿即沉淀规则、免重启热生效、绝不改 `.py` 源码”**：
- **双模式反馈采集**：
  - **批注模式（Word 式划词批注）**：选中标题或正文任意词句挂出右侧批注卡片，Agent 抽象出结构化规则后**强制先走「试写对比」验证效果**（内存沙盒隔离、不影响线上规则），对比满意再提交审批，不满意可直接放弃。
  - **微调稿子（并排直改）**：左侧保留原稿不覆盖，右侧直接改到满意；后端用 Python `difflib` 自动提取精确变更块反推写作手法，**无需重复试写**，附带原稿/修改稿对照直接提交审批。
- **原生 Function Calling 受控自愈循环（`max_steps=3`）**：
  - 精简活跃规则快照（~1,500 tokens）首轮直注；挂载 2 个零副作用工具——**`validate_and_simulate_rule_ops`**（0-Token 确定性试算，超 12 条或 1,200 字上限时触发自动反思改写为 `merge_l1_rules` 合并蒸馏）与 **`lookup_rule_history_or_kb`**（按需只读查历史版本或知识库）；内置步数熔断、费用熔断、参数哈希去重、收敛性早停与人工降级兜底。
- **四分流治理与热加载**：
  - **禁用词与字数规范（0-Token 层）**：词表可自由扩展至 300+ 词，前后端 5ms 免重启同步拦截，零写稿费用增长；
  - **全局写作规则（L1）**：硬锁 `≤ 12 条 / ≤ 1,200 字`，支持按国家/架构 `tags` 精准挂载；
  - **语气风格包（L2）**：内置 `标准均衡版`、`犀利拆坑版`、`温和顾问版`（每次仅挂载选中的 1 套，彻底隔离主观语气冲突）；
  - **个人偏好（L3）**：每位运营最多 3 条，本人保存直接生效不影响同事；
  - **版本快照与一键回滚**：所有全局变更通过管理员「写稿规则库」一键批准发布（`.local_data/dynamic_rules.json` 原子替换 + `mtime_ns` 热加载），支持任意历史版本 1 秒回滚。

### 3. 局域网多人协同、RBAC 权限与成本审计
- **一键局域网部署**：`web/server.mjs` 绑定 `0.0.0.0:3088` 并内网代理 `/api/*` 至本机 `127.0.0.1:8000`，同 Wi-Fi 同事直接浏览器访问零跨域报错。
- **账号与权限体系（RBAC）**：支持 PBKDF2 密码哈希成员账号、管理员口令登录与一键升降级管理员；管理员专属「写稿规则库」「操作记录与费用」「成员账号管理」面板，普通成员调用管理接口统一返回 `403`。
- **细粒度计费与操作留痕**：`UsageTracker` 精确统计 `input / cached / output / thoughts` 四类 Token 并实时换算人民币，`AuditStore` 留存全部生成/精修/规则抽象/试写/发布/回滚动作及成稿快照。

---

## 系统架构概览

```text
浏览器（运营 / 管理员 · Linear 纯净灰工作台 · :3088）
   │  同源 HTTP 代理（web/server.mjs，HTML 禁用缓存防旧包）
   ▼
FastAPI 应用服务（app/server.py · 127.0.0.1:8000）
   ├── 主写稿引擎（确定性 Workflow · 16 并发）
   │     ├── LiveOfficialResearcher（YAML 政策账本 + 188 篇本地 KB + Gemini 3.5 Flash 联网）
   │     ├── select_prompt_rules()（热加载 L1 标签规则 + 1 套 L2 风格包 + 本人 L3 偏好）
   │     ├── GeminiScriptProvider（Gemini 4 Hydrogen Medium 单次结构化直出）
   │     └── ScriptCritic（0-Token 词表与 4+1 红线校验）
   │
   ├── 旁路规则进化 Agent（app/pipeline/rule_agent.py · Gemini 4 Neon High）
   │     ├── 批注模式（Word 划词批注 → 强制内存沙盒试写对比）
   │     ├── 微调稿子（并排直改 → Python difflib 差异反推，保留原稿、免试写）
   │     └── Function Calling 自愈循环（≤3 步：0-Token 试算校验 + 按需查历史/KB）
   │
   └── 本地原子持久化层（.local_data/ · RLock + Windows 5 次原子替换重试）
         ├── dynamic_rules.json（版本化动态规则库 + 不可变历史快照）
         ├── rule_proposals.json（待审批提案队列）
         ├── history_scripts.json / audit_logs.json / member_accounts.json
```

---

## 项目目录结构

```text
.
├── app/
│   ├── server.py                 # FastAPI 主入口（写稿、知识库、规则进化、审批回滚、RBAC、审计 API）
│   ├── rule_store.py             # 动态规则库（四分流硬上限校验、mtime_ns 热加载、版本快照与回滚）
│   ├── account_store.py          # PBKDF2 成员账号与管理员角色存储
│   ├── audit_store.py            # 身份提取（extract_actor）与全链路操作/费用审计存储
│   ├── history_store.py          # 历史文稿存储（读写锁 + 原子替换）
│   ├── kb_repository.py          # 本地知识库扫描、预览、全文检索与上传
│   ├── exporter.py               # 提词器 Word（.docx）导出器
│   ├── assets/                   # 小Lin架构、政策事实账本、口语衔接词库、黄金语感标杆
│   └── pipeline/
│       ├── engine.py             # 写稿主流程编排（run_direct 单次直出）
│       ├── providers.py          # Gemini SDK / Antigravity CLI / Mock 生成器
│       ├── rule_agent.py         # V2.2 规则进化 Agent（双模式 + Function Calling 自愈循环）
│       ├── writing_rules.py      # V1.4 Python 固化规则 + 动态按标签筛选与 0-Token 检查
│       ├── researcher.py         # 三源事实调研与官网优先冲突裁决
│       ├── critic.py             # 4+1 出厂红线与动态词表质检引擎
│       └── cost_tracker.py       # 多模型 Token 与人民币成本实时核算
├── web/                          # Next.js 16 + TypeScript 前端工作台
│   ├── server.mjs                # 局域网生产服务器（0.0.0.0:3088 + /api/* 反向代理）
│   └── src/
│       ├── app/page.tsx          # 工作台主路由、登录鉴权与元信息热同步
│       ├── components/
│       │   ├── create-studio.tsx                 # 3 步创作中心（含语气风格选择与多架构编辑台）
│       │   ├── script-annotation-workspace.tsx   # 批注模式（Word 式划词批注工作区）
│       │   ├── script-direct-edit-workspace.tsx  # 微调稿子（并排对照直改工作区）
│       │   ├── rule-proposal-modal.tsx           # 规则建议确认与试写对比抽屉
│       │   ├── rules-admin-view.tsx              # 管理员「写稿规则库」（审批/启停/一键回滚）
│       │   ├── audit-log-view.tsx                # 管理员「操作记录与费用」看板
│       │   ├── member-accounts-view.tsx          # 管理员「成员账号管理」
│       │   └── knowledge-base-view.tsx           # 知识库浏览、搜索与上传
│       └── lib/
│           ├── api-client.ts     # 全量后端 API 类型定义与请求封装
│           └── redline-checker.ts # 前端 5ms 动态红线与禁用词实时体检
├── scripts/
│   ├── start_lan.ps1             # PowerShell 一键启动局域网前后端服务
│   └── stop_lan.ps1              # PowerShell 一键安全停止服务
├── start_lan_server.bat          # Windows 双击一键启动入口
├── stop_lan_server.bat           # Windows 双击一键停止入口
├── tests/                        # 124 项后端单元测试与并发/RBAC/规则进化集成测试
└── dev_bridge/                   # 早期 Gemini → Codex CLI 确定性开发桥接工具
```

---

## 快速启动

### 1. 环境要求
- Python `3.12+`（推荐使用 `uv` 管理虚拟环境 `.venv`）
- Node.js `20+` 与 `npm`

### 2. 安装依赖
```powershell
# 后端依赖
uv sync --extra dev

# 前端依赖与生产构建
Set-Location web
npm.cmd install
npm.cmd run build
Set-Location ..
```

### 3. 配置环境变量（`.env`）
复制 `.env.example` 为 `.env`，按需配置以下核心项（**请勿提交 `.env` 到仓库**）：

```dotenv
# 主写稿与检索配置（多人局域网生产推荐使用商用 Gemini API）
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_WRITER_MODEL=gemini-4-hydrogen
GEMINI_THINKING_LEVEL=MEDIUM
GEMINI_SEARCH_MODEL=gemini-3.5-flash

# 二期规则进化 Agent 配置
GEMINI_RULE_AGENT_MODEL=gemini-4-neon
GEMINI_RULE_AGENT_THINKING_LEVEL=HIGH
RULE_AGENT_MAX_STEPS=3

# 并发、权限与计费
BATCH_MAX_WORKERS=16
ADMIN_PASSCODE=link2026
USD_TO_CNY_RATE=7.25
```

### 4. 一键启停（本机 + 局域网同事共享）
- **启动**：双击根目录 `start_lan_server.bat`（或执行 `powershell -ExecutionPolicy Bypass -File .\scripts\start_lan.ps1`）
- **停止**：双击根目录 `stop_lan_server.bat`
- **访问地址**：
  - 本机（默认管理员）：`http://localhost:3088`
  - 同 Wi-Fi 内网同事：`http://<你的局域网IP>:3088`

---

## 核心 REST API 概览

| 分类 | 接口 | 说明 |
| :--- | :--- | :--- |
| **系统与元信息** | `GET /api/health`、`GET /api/meta` | 健康状态、登录身份、国家院校、架构、风格包与动态禁用词 |
| **文稿生成与精修** | `POST /api/generate-batch`、`GET /api/generate-batch/{job_id}`、`POST /api/revise-script`、`POST /api/check-redlines`、`POST /api/export/docx` | 多架构并行直出、单篇 AI 精修、动态红线体检与 Word 导出 |
| **规则进化 Agent** | `GET /api/rules/active`、`POST /api/rule-agent/extract`、`POST /api/rule-agent/sandbox-rerun`、`POST /api/rule-agent/proposals` | 双模式规则提取（Function Calling 自愈）、内存沙盒试写、提交审批 / 保存个人偏好 |
| **规则库治理（管理员）** | `GET /api/rules/proposals`、`POST /api/rules/proposals/{id}/approve`、`/reject`、`GET /api/rules/versions`、`POST /api/rules/rollback/{version}` | 审批热发布、驳回、规则启停删除、版本时间轴与一键回滚 |
| **知识库与历史** | `GET/POST /api/kb/*`、`GET/POST/DELETE /api/history` | 本地知识库同步/搜索/上传，历史文稿持久化 |
| **账号与审计（管理员）** | `POST /api/auth/*`、`CRUD /api/admin/members`、`GET /api/audit/logs` | 成员登录、管理员升降级、操作留痕与人民币成本账单 |

---

## 测试与质量验证

```powershell
# 后端全量单测与集成测试（124 项用例：含并发锁、RBAC、审计、红线与 V2.2 规则进化闭环）
.\.venv\Scripts\python.exe -m pytest -q

# 前端 TypeScript 类型检查与生产构建
Set-Location web
npm.cmd run typecheck
npm.cmd run build
```

---

## 附：历史开发桥接工具（`dev_bridge`）
仓库保留早期 `dev_bridge/` 模块（Gemini 规划 + Codex 执行三层校验桥接器），可通过 `uv run bridge doctor` 查看环境状态。
