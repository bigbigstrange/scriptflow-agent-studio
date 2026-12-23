# ScriptFlow Agent Studio · AI 留学口播文稿与规则自进化平台

> 面向自媒体运营团队的全栈 AI 口播生产与规则自进化工作台（Next.js 16 + FastAPI + Gemini + Streamable HTTP MCP）。主链路采用 **「三源共享调研（UTF-8 字节级溯源防幻觉）+ 16 并发单次直出 + 0-Token 5ms 红线体检」**（单篇均价 ¥0.66）；旁路挂载 **V2.2 轻量可控规则进化 Agent** 与 **企微 AI 员工 MCP 服务（双层防烧钱护栏）**，全量 **132 项**后端自动化测试通过。

![python](https://img.shields.io/badge/python-3.12-3776AB.svg)
![nextjs](https://img.shields.io/badge/Next.js-16%20%2B%20TS-111827.svg)
![mcp](https://img.shields.io/badge/MCP-Streamable%20HTTP%20(18%20tools)-0078BD.svg)
![tests](https://img.shields.io/badge/tests-132%20passed-brightgreen.svg)

---

## 系统架构

```mermaid
flowchart TB
    U["局域网多人前端 Next.js 16 (:3088)<br/>PBKDF2 登录 · 5ms 红线体检 · Word 提词器导出"]
    BOT["企微 AI 员工 / 外部 MCP Client<br/>Bearer / X-API-Key"]

    subgraph MainFlow["M1 · 确定性主写稿引擎 (16 并发 / ¥0.66/篇)"]
        R["三源共享调研 researcher.py<br/>188 篇本地 KB (fact_only 隔离) + 9 国 61 校 YAML 账本<br/>+ Google Search Grounding (UTF-8 字节偏移 value in cited)"]
        HN["今日热点借势 hot_news.py<br/>Flash 联网按日共享缓存 (¥0.16/天 · 29ms) + 3-1-6 节奏"]
        W["单次结构化直出 providers.py + critic.py<br/>Gemini 4 Hydrogen Medium + 6 槽口语动态轮换 + 0-Token 红线校验"]
        R --> W
        HN -. "可选 HotNewsContext" .-> W
    end

    subgraph AgentFlow["M2 · V2.2 轻量可控规则进化 Agent (Neon High · max_steps=3)"]
        M["双模式反馈：Word 划词批注 (强制沙盒试写) / 并排直改 (difflib 提 diff)"]
        AG["rule_agent.py · 原生 Function Calling 自愈循环<br/>2 只读工具 + 五道护栏 (3步 / ¥3.8 / 120s 墙钟 / SHA256 去重 / 0-500 降级)"]
        RS["rule_store.py · 四分流治理与热加载<br/>0-Token 词表 / L1 (≤12条,≤1200字) / L2 三档语气 / L3 个人 (≤3条)<br/>RLock + Windows 5 次原子写 + mtime_ns 热加载 + 50 版本 1 秒回滚"]
        M --> AG --> RS
    end

    subgraph McpFlow["M4 · 企业级 Streamable HTTP MCP (/mcp)"]
        MG["mcp_guard.py · 外层防烧钱护栏<br/>¥20/天 · 30 次/天 · 5 并发 · 5 分钟同题防重 · 10 次/分 · 一键总闸"]
        MS["mcp_server.py · 18 个管理员级工具 (无状态 JSON · 异步批量防超时)"]
        MG --> MS
    end

    U --> MainFlow
    U --> AgentFlow
    BOT --> McpFlow --> MainFlow
    MS --> AgentFlow
    RS -. "mtime_ns 实时生效" .-> W
```

---

## 核心技术模块

| 模块 | 核心源码 | 关键技术实现与工程指标 |
|---|---|---|
| **M1 · 主写稿引擎与三源事实护栏** | `app/pipeline/researcher.py`<br>`providers.py` / `critic.py` | 16 并发同批复用 1 次调研；Google Search Grounding **UTF-8 字节偏移切片 + `value in cited` 逐字存在性校验**防幻觉；`fact_only_isolation` 隔离旧稿文风、`official_live_overrides_local` 官网优先裁决；Hydrogen Medium 单次结构化直出 + 口语 6 槽动态轮换（均价 **¥0.66/篇**）；前后端同源 0-Token 5ms 红线体检 |
| **M2 · V2.2 规则进化 Agent 与四分流治理** | `app/pipeline/rule_agent.py`<br>`app/rule_store.py` | 旁路挂载不改 `.py` 源码；首轮 `O(1)` 活跃规则快照直注（~1,500 tokens）；仅挂 2 个零副作用工具（`validate_and_simulate_rule_ops` 0-Token 试算触发 `merge_l1_rules` 自愈 + `lookup_rule_history_or_kb` 限 2 次）；五道防死循环护栏（`max_steps=3` / ¥3.8 / 120s 墙钟 / SHA256 去重 / 收敛检测 / 0-500 HITL 降级）；10 种原子操作 + 四分流硬上限 + `mtime_ns` 热加载 + 50 版本 1 秒回滚 |
| **M3 · 热点借势与多人协同 RBAC** | `app/hot_news.py`<br>`account_store.py` / `audit_store.py`<br>`web/server.mjs` | `Gemini 3.5 Flash` 联网抓取财经职场 / AI科技 / 留学政策热闻，按北京日期共享缓存（双重检查锁防击穿 + 白名单清洗 + 失败回退旧缓存，全天 **¥0.16**、二次访问 **29ms**）；固化 `L1-10` 专业知识通俗化铁律；PBKDF2 成员账号与管理员升降级、四类 Token 人民币审计、`web/server.mjs` 同源反代 + Windows 5 次退避原子写 |
| **M4 · Streamable HTTP MCP 与双层防线** | `app/mcp_server.py`<br>`app/mcp_guard.py` | 标准无状态 Streamable HTTP 挂载于 `/mcp`（18 个管理员工具，ASGI 规范化防 POST 307，同步耗时工具 `asyncio.to_thread` 防阻塞）；外层护栏持久化每日账本（**¥20/天 · 30 次/天 · 5 并发 · 5 分钟同题防抖去重 · 10 次/分 · `MCP_ENABLED` 总闸**），与内层 Agent 护栏构成账本联动的双层纵深防御 |
| **M0 · 研发期双模型开发闭环** | `dev_bridge/` | Gemini 规划终审 + Python Layer 2 Git 越界硬拦截 + Codex 沙箱执行（模式 A），保障强耦合单仓零越界迭代 |

---

## 核心技术选型摘要

- **三档模型路由**：`Gemini 3.5 Flash`（官网联网核验 + 每日热点聚合）→ `Gemini 4 Hydrogen Medium`（主写稿单次直出 + 精修）→ `Gemini 4 Neon High`（旁路规则抽象与自愈推理）。
- **放弃多轮串联润色与后端 VETO 机械打回**：实测多轮润色会加重 AI 书面腔并使耗时翻倍，改为单次结构化直出 + 口语动态轮换 + 前端 5ms 轻量高亮。
- **放弃写稿中自动注入小红书第三方 API**：实测 SocialDataX 存在搜索延迟波动（高达 23.4s）与噪音帖带偏问题，改为复用现有 Flash 联网做权威新闻借势缓存。

---

## 快速启动与测试

```powershell
# 1. 安装依赖与前端构建
uv sync --extra dev
Set-Location web; npm.cmd install; npm.cmd run build; Set-Location ..

# 2. 配置环境变量（未配 GEMINI_API_KEY 时自动以 mock 模式完整运行）
Copy-Item .env.example .env

# 3. 启动本机与局域网服务（0.0.0.0:3088 -> 127.0.0.1:8000，含 /api/* 与 /mcp）
powershell -ExecutionPolicy Bypass -File .\scripts\start_lan.ps1

# 4. 运行全量后端测试（132 passed）与前端校验
.\.venv\Scripts\python.exe -m pytest -q
Set-Location web; npm.cmd run typecheck; Set-Location ..
```

---

## 相关文档

- 企微 AI 员工 MCP 接入文档：[docs/MCP_INTEGRATION_GUIDE.md](docs/MCP_INTEGRATION_GUIDE.md)
- 环境变量模板：[.env.example](.env.example)

MIT © 2026 张艳
