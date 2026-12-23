# ScriptFlow Agent Studio · CLI-Anything 使用手册

基于 [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything) 规范为本网站构建的 **Agent-Native 命令行工具（`cli-anything-scriptflow`）**，与现有网页端和企微 MCP 共享同一套后端、鉴权体系与防烧钱护栏。

---

## 一、它和网页端、MCP 有什么区别？

| 入口 | 最适合谁用 | 特点 |
|---|---|---|
| **网页端（`:3088`）** | 运营日常手动选题、划词批注、审批规则 | 直观可视化操作 |
| **MCP（`/mcp`）** | 同事的企微 AI 员工跨机器远程调用 | 标准 Streamable HTTP，适合多人/多 Bot 协同 |
| **CLI-Anything（`cli-anything-scriptflow`）** | **本机编程 Agent（Claude Code / Codex / Cursor / Antigravity）与自动化批处理脚本** | **零上下文膨胀**（不必把 17 个工具 Schema 常驻上下文）、原生 `--json` 结构化输出、有状态交互式 REPL + **Undo/Redo 撤销重做**、支持直接导出本地 Word `.docx` |

---

## 二、三种使用方式

### 方式 1：单条命令执行（人类 & 脚本常用）

在项目 `code` 目录下（已自动读取 `.env` 中的 `MCP_API_KEY`，本机无需手输密钥）：

```powershell
# 1. 看平台目录与今日防烧钱护栏余量（¥0，秒回）
.\.venv\Scripts\cli-anything-scriptflow.exe catalog
.\.venv\Scripts\cli-anything-scriptflow.exe guard

# 2. 看今日可借势热点新闻（¥0，缓存秒回）
.\.venv\Scripts\cli-anything-scriptflow.exe news list

# 3. 一键生成口播稿（可指定架构、国家、语气，或绑定热点新闻 ID）
.\.venv\Scripts\cli-anything-scriptflow.exe script generate "双非均分85申香港硕士值不值" --country HK --style sharp_debunker
.\.venv\Scripts\cli-anything-scriptflow.exe script generate "美元跌到6块7，去美国留学真省钱了？" --hot-news-id <热点ID>

# 4. 精修改稿（自动沿用刚才生成的文稿，支持只改标题、只改正文或全改）
.\.venv\Scripts\cli-anything-scriptflow.exe script revise "只修改标题，更有反差感（18字内），正文一字不改"

# 5. 不满意？一键撤销 / 重做（CLI-Anything 有状态会话特性）
.\.venv\Scripts\cli-anything-scriptflow.exe session undo
.\.venv\Scripts\cli-anything-scriptflow.exe session redo

# 6. 直接导出真实提词器 Word (.docx) 到本地
.\.venv\Scripts\cli-anything-scriptflow.exe script export .\out\港硕口播稿.docx
```

### 方式 2：交互式有状态 REPL（连续写稿改稿最顺手）

不带任何子命令直接运行，进入交互式控制台（自动记住当前文稿、风格和最近批量任务）：

```powershell
.\.venv\Scripts\cli-anything-scriptflow.exe
```

进入后直接连续敲命令：

```text
scriptflow> news list
scriptflow> script generate "英国留学一年到底花多少钱" --country UK
scriptflow [英国留学一年...]> script revise "开头前两句再犀利一点"
scriptflow [英国留学一年...]> session undo
scriptflow [英国留学一年...]> script export ./out/英国费用.docx
scriptflow [英国留学一年...]> exit
```

### 方式 3：给 AI Agent 调用（`--json` + `SKILL.md`）

1. **任何命令前加 `--json`** 即可输出严格 JSON，方便 Agent 零误差解析：
   ```powershell
   .\.venv\Scripts\cli-anything-scriptflow.exe --json news list
   .\.venv\Scripts\cli-anything-scriptflow.exe --json rules overview
   .\.venv\Scripts\cli-anything-scriptflow.exe --json audit logs --limit 5
   ```
2. **Agent 自动发现说明文件**：位于 `cli_anything/scriptflow/SKILL.md`，可被 Claude Code、Cursor、Codex、Antigravity 等 Agent 直接读取。

---

## 三、连局域网网站或切换操作人

如果同事在局域网其他电脑上使用，只需通过环境变量或命令行参数指定地址与密钥：

```powershell
$env:SCRIPTFLOW_URL = "http://192.168.61.213:3088"
$env:SCRIPTFLOW_API_KEY = "<你的 MCP_API_KEY>"
$env:SCRIPTFLOW_OPERATOR = "张三(CLI)"

cli-anything-scriptflow --json guard
```

所有 CLI 写稿、改稿与规则操作均会按 `SCRIPTFLOW_OPERATOR` 自动计入网站后台「操作记录与费用」，并受同一套日预算/并发/5 分钟同题防重护栏保护。
