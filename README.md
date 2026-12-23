# 留学口播文稿与规则自进化 Agent 平台（ScriptFlow Agent Studio）

> 面向自媒体运营团队的企业级口播文稿生产与 Agent 协作平台：**从 36.2 万字私有知识库与今日实时热闻，到一篇有官网出处、符合团队规则、可审计、可被企微 AI 员工调用的口播成稿。**
>
> 不是「接个大模型写文案」，而是把 **官网事实覆盖、规则自进化闭环、双层防烧钱熔断、Streamable HTTP MCP 服务化** 做成工程约束。

![python](https://img.shields.io/badge/python-3.12-3776AB.svg)
![nextjs](https://img.shields.io/badge/Next.js-16%20%2B%20TypeScript-111827.svg)
![mcp](https://img.shields.io/badge/MCP-Streamable%20HTTP%20(18%20tools)-0078BD.svg)
![tests](https://img.shields.io/badge/tests-132%20passed-brightgreen.svg)
![status](https://img.shields.io/badge/status-LAN%20production%20verified-orange.svg)

---

## 它解决什么问题

垂类留学口播生产有四个现实痛点，直接套通用聊天机器人很快会翻车：

| 现实问题 | 常见做法 | 本项目的做法 |
|---|---|---|
| 学费、签证、录取门槛年年变，大模型容易拿去年旧数据瞎编 | 塞一份静态知识库，靠人工逐句核对 | **三源共享调研**（YAML 政策账本 + 188 份本地文档 + `Gemini 3.5 Flash` 实时官网检索），强制执行 `official_live_overrides_local`，过期旧值自动拉黑 |
| 运营天天提改稿意见，Prompt 越堆越长、不同人审美打架、单篇越来越贵 | 手工改 `.py` 提示词，只增不减 | **V2.2 轻量可控规则进化 Agent**：批注 / 并排直改双驱动 + **四分流治理**（0-Token 词表 / L1≤12条 / L2三档语气 / L3个人隔离）+ 超限自动合并蒸馏 + 50 版本热回滚 |
| 热点新闻难结合、一讲财经/政策就满嘴生僻词 | 强接社媒爬虫，混入水帖噪音或生硬插广告 | **今日热点借势引擎**：按北京日期缓存 6～8 条权威热闻（全天 ¥0.16），按 **3-1-6 节奏**丝滑引流留学，并固化 **L1-10 专业知识通俗化铁律** |
| 外部企微 AI 员工调写稿，一旦 30s 超时重试会死循环刷爆账单 | 裸奔暴露接口，出事才看账单 | **双层纵深防御**：外层 MCP 护栏（¥20/天、30 次/天、5 并发、**5 分钟同题防重**）× 内层 Agent 护栏（3 步 / ¥3.8 / 120s 墙钟 / 0-500 人工降级） |

一句话：**把「靠运营反复调 Prompt」变成「系统用工程约束稳住口径、文风与成本」。**

---

## 架构

```mermaid
flowchart TD
    U1[运营 / 管理员浏览器<br/>Linear 纯净灰工作台 · :3088] --> P[web/server.mjs<br/>0.0.0.0:3088 · 内核防伪 IP · /api 与 /mcp 转发]
    U2[企微 AI 员工 / MCP Client<br/>Bearer / X-API-Key] --> P

    P -->|/mcp| MG[外层 MCP 护栏 app/mcp_guard.py<br/>¥20/天 · 30次/天 · 5并发 · 5分钟同题防重]
    MG --> MS[Streamable HTTP MCP Server<br/>18 个管理员级工具 · 无状态 JSON]

    P -->|/api/*| API[FastAPI 主服务 app/server.py · :8000]
    MS --> API

    API --> HN[今日热点借势 app/hot_news.py<br/>Gemini 3.5 Flash + Google 联网 · 按日缓存]
    API --> ENG[确定性主写稿引擎 · 16 并发]
    API --> RA[旁路规则进化 Agent · Gemini 4 Neon High<br/>Function Calling ≤3步 · 120s/¥3.8 熔断]

    ENG --> RES[LiveOfficialResearcher<br/>9国61校账本 + 188份本地KB + 官网核验]
    RES --> WR[Gemini 4 Hydrogen Medium<br/>单次结构化直出 · 3-1-6 热点借势]
    WR --> CR[0-Token 确定性红线体检<br/>后端 Critic + 前端 5ms 标红]

    RA --> T1[Tool 1: 0-Token 内存试算校验<br/>超限触发 merge_l1_rules 自愈]
    RA --> T2[Tool 2: 按需只读查历史/KB ≤2次]
    T1 --> RS[(本地原子存储 .local_data/<br/>dynamic_rules · proposals · history · audit · mcp_guard)]
    ENG --> RS
```

**为什么不用一个大而全的自由 Agent 管写稿？** 主写稿走 **确定性 16 并发流水线**（稳、快、均价 ¥0.5–¥0.8），只在「改稿沉淀规则」旁路引入 **受控 Function Calling Agent（2 工具 + 3 步上限）**，把自由度关进预算和校验笼子里。

---

## 效果与实测取舍

### 1. 热点借势 + 专业知识通俗化实测（真实运行记录）

针对 2026-12-22 权威财经热闻（人民币对美元中间价报 `6.7060`），加入 **L1-10 小Lin式专业知识通俗化铁律** 前后同题实测对比：

| 维度 | 未加通俗化规则（旧版） | 固化 L1-10 通俗化铁律后（现行线上版） |
|---|---|---|
| 标题与篇幅 | 《汇率到6.70！留美能省18万？》（792 字） | **《美元跌到6块7，去美国留学真省钱了？》**（18 字 · **743 字**） |
| 财经/政策表述 | 原样照念「中间价」「弹性有效期」「30天宽限期」「STEM基础实习满申24个月延期」 | 全部翻成家长秒懂大白话：「美元汇率今天跌到6块7」「社区大学你可以理解成美国名校的公立跳板」 |
| 质检与成本 | 98 分 · ¥0.76 | **100 分 · 0 告警 · ¥0.54** |

### 2. 外部热点数据源盲测取舍（为什么放弃“写稿中自动调小红书 API”）

在接入「今日热点借势」前，对第三方小红书接口（SocialDataX）做了两轮同题双盲 A/B 实测：
- **延迟波动大**：单次小红书笔记搜索实测耗时高达 **23.4s**，严重拖慢出稿；
- **噪音污染**：返回结果混入《如题》及法硕偏科帖，不经人工过滤反而把通用澳洲硕稿件带偏；
- **成本不划算**：单题搜索+拉评论消耗 30 积分，而复用的 `Gemini 3.5 Flash` + Google 实时联网抓全天 7 条权威热闻仅花 **¥0.16**，全团队二次访问仅 **29ms / ¥0**。

---

## 关键数字

> 以下数字均来自仓库当前真实代码、实机运行记录与 `pytest` 验收结果，可直接在本地复现。

| 指标 | 数值 | 出处 / 口径 |
|---|---|---|
| 自动化测试 | **132 passed**（含并发锁、RBAC、规则进化自愈、热点缓存、MCP 与防烧钱护栏） | `pytest -q`（约 23s） |
| 代码规模 | **94 个受控文件**（Python 52 / TS·TSX·MJS 19；`app` 31 / `web` 23 / `tests` 18 / `dev_bridge` 11） | `git ls-files` |
| 私有知识资产 | **36.2 万字**（188 份本地文档可读 168 份 282,422 字 + 8 份结构化资产 78,776 字） | `LocalKBRepository` + `app/assets/` |
| 单篇精准抽样 | 仅注入全库 **~4%**（1.4 万～1.65 万字），最近 15 篇均值 **12,680 input tokens** | `.local_data/audit_logs.json` 实测 |
| 三档模型成本 | 热点全天 **¥0.16**（Flash） / 单篇成稿 **¥0.50–¥0.80**（Hydrogen Medium） / 规则提炼按需（Neon High） | `UsageTracker` 人民币实时核算 |
| 热点缓存性能 | 首次联网拉取 7 条约 46s，全团队二次访问 **29ms · ¥0** | `GET /api/hot-news` 实测 |
| 并发与体检 | 批量写稿 **16 并发**线程池；前端红线实时体检 **~5ms** | `BATCH_MAX_WORKERS=16` |
| MCP 服务化 | **18 个**管理员级工具（Streamable HTTP），内置 **¥20/天 · 30 次/天 · 5 并发 · 300s 防重** | `app/mcp_server.py` + `app/mcp_guard.py` |

---

## 快速开始

> **不需要任何 API Key 即可跑通完整演示**：未配置 `GEMINI_API_KEY` 时自动切换至本地确定性 `mock` 模式，可完整体验写稿、批注/微调规则进化、历史管理与 MCP 联调。

```powershell
# ① 安装后端依赖（Python 3.12+，推荐 uv）
uv sync --extra dev

# ② 安装前端依赖并构建（Node.js 20+）
Set-Location web
npm.cmd install
npm.cmd run build
Set-Location ..

# ③ 配置环境变量（复制模板，按需填入 GEMINI_API_KEY 与 MCP_API_KEY，严禁提交 .env）
Copy-Item .env.example .env

# ④ 一键启动本机 + 局域网协同服务（0.0.0.0:3088 -> 127.0.0.1:8000）
powershell -ExecutionPolicy Bypass -File .\scripts\start_lan.ps1
# 或直接双击 start_lan_server.bat / stop_lan_server.bat
```

启动后访问：
- **本机管理台**：`http://localhost:3088`
- **同 Wi-Fi 局域网协同**：`http://<本机局域网IP>:3088`
- **企微 AI 员工 MCP 端点**：`http://<本机局域网IP>:3088/mcp`

```bash
# ⑤ 一行验证 MCP 服务与防烧钱护栏状态
curl -X POST http://127.0.0.1:3088/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer <MCP_API_KEY>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_mcp_guard_status","arguments":{}}}'
```

---

## 核心设计

### 1. 三档模型路由与三源事实核验

按任务复杂度严格拆分模型：**Flash 跑腿找料**（官网检索 + 每日热闻抓取）→ **Hydrogen Medium 执笔写稿**（Pydantic `response_json_schema` 单次直出 + 口语 6 槽动态轮换，消除多轮润色“AI 腔”）→ **Neon High 坐镇管规则**（仅改稿沉淀时按需触发）。本地历史旧稿严格执行 `fact_only_isolation`（只抽事实、不抄旧文风），官网值自动覆盖并拉黑过期旧值。

### 2. V2.2 轻量可控规则自进化闭环

不改 `.py` 源码，让运营在成稿页通过 **批注模式（Word 划词，强制内存沙盒试写对比）** 或 **微调稿子（并排直改，Python `difflib` 反推手法，保留原稿免试写）** 沉淀团队规范。规则按四层分流治理：
- **0-Token 词表与数值红线**：禁词与字数上限直接进确定性校验，零 Token 开销；
- **L1 全局规则**：硬封顶 `≤ 12 条 / ≤ 1,200 字`，按国家/架构 `tags` 精准注入；
- **L2 语气风格包**：`标准均衡版 / 犀利拆坑版 / 温和顾问版` 互斥挂载，消除主观审美打架；
- **L3 个人偏好**：按登录人隔离，上限 `≤ 3 条 / ≤ 240 字`。

全部全局更新经管理员一键审批热生效（`mtime_ns` 热加载，支持任意历史版本 1 秒回滚）。

### 3. 今日热点借势与「3-1-6」通俗化引擎

`app/hot_news.py` 每日联网拉取 `财经职场 / AI科技 / 留学政策` 三大类 6～8 条近期权威新闻，通过**双重检查锁（Double-Checked Locking）**防并发击穿、白名单防模型幻觉、Windows 原子替换写盘与失败旧缓存降级。点击热点卡片自动填充推荐选题、国家与架构，写稿时自动切换第 3 路新闻核验词并按 **前 30% 大白话热闻破圈 → 中间 1 句自然转折 → 后 60% 官网事实与留资** 生成。

### 4. 企业级 Streamable HTTP MCP 服务

遵循官方最新无状态 Streamable HTTP 规范，将全站能力封装为 **18 个业务粒度清晰的管理员级 MCP 工具**，挂载于现有 `/mcp` 路径（ASGI 中间件自动规范化 `/mcp` 与 `/mcp/` 消除 POST 307 重定向，同步写稿用 `asyncio.to_thread` 防阻塞事件循环）。外部企微 AI 员工传入 `X-Operator-Name` 后，全部调用自动归属并记入网站后台人民币费用账单；详见 [docs/MCP_INTEGRATION_GUIDE.md](docs/MCP_INTEGRATION_GUIDE.md)。

### 5. 双层纵深防御护栏（外层 MCP × 内层 Agent）

- **外层防外部机器人发疯（`app/mcp_guard.py`）**：持久化每日账本（重启不丢账）硬限 **¥20/天**、**30 次/天**、**5 并发**、**10 次/分钟**；核心内置 **5 分钟同题防抖去重**——客户端超时重试时，运行中直接拦住提示等待、刚跑完直接 ¥0 复用成稿；支持 `MCP_ENABLED=false` 一键 503 总闸。
- **内层防大模型自己转圈（`app/pipeline/rule_agent.py`）**：`max_steps=3` + 单次 **¥3.8** + 整轮 **120s 墙钟总超时**三重硬熔断 + 参数哈希去重 + 违规距离收敛早停 + 只读检索限 2 次 + **100% 永不 500 纯 Python 人工降级（HITL）**。两层串行接力、账本联动，绝不冲突也不漏记。

---

## 目录结构

```text
scriptflow-agent-studio/
├── app/
│   ├── server.py                 # FastAPI 主服务（写稿、热点、知识库、规则治理、RBAC、审计、MCP 挂载）
│   ├── hot_news.py               # 今日热点借势引擎（Flash 联网 + 按日缓存 + 双重检查锁 + 3-1-6 提示）
│   ├── mcp_server.py             # Streamable HTTP MCP Server（18 个管理员级工具 + 鉴权中间件）
│   ├── mcp_guard.py              # MCP 防死循环烧钱护栏（持久化预算/次数/并发/限流/5分钟同题防重）
│   ├── rule_store.py             # 动态规则库（四分流硬上限、mtime_ns 热加载、50 版本快照与回滚）
│   ├── account_store.py          # PBKDF2 成员账号与管理员一键升降级
│   ├── audit_store.py            # 身份提取（本地/Cookie/API Key）与人民币费用审计账本
│   ├── history_store.py          # 历史文稿存储（RLock + Windows 原子替换）
│   ├── kb_repository.py          # 188 份本地留学知识库扫描、预览、全文检索与上传
│   ├── exporter.py               # 提词器 Word（.docx）导出器
│   ├── assets/                   # 5 套架构、9 国 61 校事实账本、6 槽口语词库、黄金语感标杆
│   └── pipeline/
│       ├── engine.py             # 主写稿流程编排（run_direct 单次直出）
│       ├── providers.py          # Gemini SDK / Antigravity CLI / Mock 适配器
│       ├── rule_agent.py         # V2.2 规则进化 Agent（Function Calling 自愈 + 五道护栏 + 0-500 降级）
│       ├── writing_rules.py      # Python 固化写稿硬规则（含 L1-10 通俗化铁律与 0-Token 检查）
│       ├── researcher.py         # 三源共享事实调研与官网优先裁决
│       ├── critic.py             # 4+1 出厂红线与动态词表质检引擎
│       └── cost_tracker.py       # 多模型 Token 与人民币实时计费
├── web/                          # Next.js 16 + TypeScript（Linear 纯净灰极简工作台）
│   ├── server.mjs                # 局域网生产服务（0.0.0.0:3088，透明转发 /api/* 与 /mcp）
│   └── src/
│       ├── app/page.tsx          # 全屏登录页、切换账号弹窗与工作台主路由
│       ├── components/           # 创作中心、今日热点卡片、批注/微调工作区、规则库/审计/账号管理台
│       └── lib/                  # API 类型客户端与前端 5ms 实时红线检查器
├── docs/
│   └── MCP_INTEGRATION_GUIDE.md  # 企微 AI 员工 MCP & API 接入指南
├── tests/                        # 132 项自动化单测与端到端集成测试
├── scripts/                      # PowerShell 局域网一键启停脚本
└── dev_bridge/                   # 研发期 Gemini 规划 → Codex 执行确定性校验桥接器
```

---

## 评测与边界（重要）

这份 README 只写**已经发生并验证**的事，当前未做到的边界同样摊开说明：

**已做到**
- **132 项**自动化测试通过（覆盖 16 并发锁、RBAC 权限隔离、规则进化自愈与 120s 墙钟/0-500 降级、今日热点缓存、MCP 18 工具与 5 道防烧钱护栏）
- 局域网内网多用户实机运行验收（`0.0.0.0:3088` + `127.0.0.1:8000`），实时人民币成本与成稿快照审计可查
- 真实模型同题盲测留档（含 4 模型选型盲测、SocialDataX vs 权威新闻盲测、通俗化规则前后复测）
- Streamable HTTP `/mcp` 局域网实机联调通过，可直接对接企业微信 AI 员工

**未做到（不宣称）**
- ❌ **30～50 条离线 Agent Eval 压测集与 `K=1..5` 帕累托拐点曲线尚未系统跑完**：当前 `max_steps=3` 基于生产验证与护栏兜底，不宣称全量离线压测通过率
- ❌ **本地知识库中 19 份 `.xlsx` 与 1 份 `.zip` 暂不解析正文**：当前仅支持 `.docx / .md / .txt / .csv / .json` 全文检索，表格文件仅做目录展示
- ❌ **公网多租户生产加固未上线**：当前定位为公司同 Wi-Fi 内网生产平台；公网所需的 HTTPS/TLS 反向代理、Host/Origin 严格白名单、OAuth 2.1 与按租户隔离历史文稿库尚未启用
- ❌ **小红书第三方接口未自动绑定主写稿链路**：经 A/B 盲测因延迟波动与噪音风险暂不强耦合，保留按需扩展能力

> 这一节的用意：**能说清边界的人，才值得相信他说的数字。**

---

## 文档

| 文档 | 内容 |
|---|---|
| [docs/MCP_INTEGRATION_GUIDE.md](docs/MCP_INTEGRATION_GUIDE.md) | 企微 AI 员工接入指南（Streamable HTTP 配置、18 工具清单、护栏参数与自测命令） |
| [.env.example](.env.example) | 全量环境变量配置模板（三档模型、并发、MCP 密钥与防烧钱护栏） |

---

## License

MIT © 2026 张艳
