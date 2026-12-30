# ScriptFlow Agent Studio · 全领域 AI 口播创作、企业知识库 V2、对标拆解与规则自进化平台（`dev` 分支）

> **分支说明**：本 README 对应最新 **`dev` 开发分支**（全领域 IP 口播创作 + **全领域企业知识库 V2** + 团队/成员/IP 三级数据隔离 + 对标博主一键链接拆解 + 去 AI 活人感引擎 + 规则自进化）。主分支 `master` 的原「留学文稿内部生产平台」及其 README 保持原样不变、物理双环境完全隔离。

面向个人 IP、MCN 机构与多行业企业团队的全栈 AI 单人口播生产平台，融合 **全领域 IP 身份空间与三级权限隔离**、**全领域企业知识库 V2（7 种格式语义分块、单向零重复脱敏与 6 类提卡、省额度官网探活、BM25+本地向量双路选材与双轨引用核查）**、**创作首页一键拆解对标博主（SocialDataX + 本机 RTX 3080 FunASR + Skill 同源精拆）**、**全领域去 AI 活人感写稿引擎**、**全平台今日热点借势**、**旁路轻量可控规则进化 Agent** 与 **企业级 MCP 开放服务**。

![Python](https://img.shields.io/badge/Python-3.12%2F3.14-3776AB.svg)
![Next.js](https://img.shields.io/badge/Next.js-16%20%2B%20TypeScript-111827.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688.svg)
![Ollama](https://img.shields.io/badge/Ollama-Local%20Embedding%20%26%20Anonymize-111827.svg)
![FunASR](https://img.shields.io/badge/FunASR-RTX%203080%20Local%20GPU-76B900.svg)
![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP%20(17%20Tools)-0078BD.svg)
![Tests](https://img.shields.io/badge/Automated%20Tests-173%20Passed-brightgreen.svg)

| 核心指标 | 实测表现 |
|---|---|
| 覆盖领域 | **全领域通用**（汽车、法律、财经、职场、房产、商业、医美等 10 类行业预设 + 完整保留「留学规划 · 李颖博士」1 号预设空间） |
| 企业知识库 V2 | 支持 **7 种格式**（PDF/Word/Excel/PPT/MD/TXT/CSV）语义分块；60 块跨行业黄金集实测 **分类准确率 100.0%、一致率 98.0%、隐私/机密漏拦 0%、误分 0%** |
| 官网核验省额度 | 四级省额度漏斗 + `ETag`/SHA-256 免费直连分层探活（AI 自动判定 24h / 7天 / 30天），90%+ 场景 **0 Search 消耗**，搜索核验 URL 自动沉淀至第 1 级池 |
| 博主拆解能力 | 粘贴小红书 / 抖音主页链接 → 自定义读取 **1–100 条**按点赞降序抓取 → 本机 RTX 3080 FunASR **¥0.00/条**缓存转写 → Skill 同源精拆入库 |
| 单篇成稿成本 | 均价 **¥0.55–0.89 / 篇**（单次结构化直出），批量最高 **16 篇并发**共享 1 次联网调研，支持 SQLite 任务持久化与失败单篇重试 |
| 规则治理与隔离 | 全局底线硬封顶 **≤12 条 / ≤1,200 字**（50 版本 1 秒回滚）；团队 / 成员 / IP 三级物理隔离，普通成员永不可见企业原件 |
| 自动化测试覆盖 | **173 项**全栈自动化测试 + **60 块跨行业黄金评测集**全部通过 |

---

## 一、核心升级亮点（相对原留学专用版）

1. **全领域 IP 身份空间（四层正交解耦，零行业串台）**
   - 内置 **「全领域通用（不限行业）」** 与 **「李颖博士 · 留学规划」**（完整保留原 9 国 61 校资产与全部留学能力）两大预设空间，并支持每位登录成员按账号隔离创建/编辑多个自定义行业 IP 档案（含出镜称谓、身份定位、目标受众、私有业务资料/真实案例、个人避讳词、默认结尾模式）。
   - 写稿、AI 改稿与联网检索全部按当前 IP 行业动态路由：留学空间走 9 国 61 校权威白名单与留学本地库；其他行业与通用空间自动跳过留学数据，走**全领域权威公开信源实时联网检索 + 当前 IP 私有资料**，杜绝跨行业串台。
   - 前台按身份动态适配：非留学身份自动隐藏「国家 / 地区」「目标院校」「留学知识库」与留学红线体检条，选题示例与输入框提示随领域即时切换。

2. **创作首页「一键拆解对标博主」全自动闭环**
   - 创作首页并排提供 **`✍️ 写口播稿`** 与 **`🔬 拆解对标博主`** 两个模式，所有登录成员可用。
   - **极简交互**：只需粘贴小红书或抖音博主主页链接（支持手机分享文案自动提取），点击「开始拆解」即可全自动运行；「读取设置」（默认收起，支持 10/15/20/30 快捷档及 **1–100 条**自由输入自定义、按点赞/综合热度排序、个人/共享可见范围）与报告次要详情全部采用居中单栏折叠排版，零开发术语。
   - **本机 RTX 3080 FunASR 单队列转写**：后端自动通过独立 GPU 环境（`.venv-asr`）单队列批量拉起 `paraformer-zh + fsmn-vad + ct-punc` 语音转写，整批仅加载 1 次模型并按 `note_id` 永久缓存（¥0 转写费、严禁用视频配文冒充口播）。
   - **Skill 同源精拆与个人/共享知识库双写**：实时加载 `skills/creator-disassembly/` 规范执行多原型诊断（深度知识拆解 / 短平快犀利避坑 / 案例反转拆局），锁定纯单人口播提词器形态，示范稿全面去留学化；确认后原子双写 Markdown 架构手册与热插拔 4 件套风格包（普通成员仅自己可见，管理员可设全团队共享）。

3. **全领域「去 AI 活人感」口播引擎 + 自然流双结尾模式**
   - 完整将留学版验证成熟的去 AI 口语化体系同步至全领域：
     - **全领域活人聊天语感标杆**（`app/assets/universal_conversational_anchors.json`，按原型匹配并自动避开同题材）；
     - **专业术语大白话翻译铁律**：把政策通稿、技术参数、行业黑话实时翻译成普通人买单算账的大白话；
     - **反“情况一/二”清单体 + 节制口癖槽**：全篇衔接词克制在 2–3 处，长短句自然错落有呼吸感；
     - **自然流双结尾模式**：支持 `纯自然流（无钩子，零私信推销）` 与 `自然流（仅末句极轻互动）`，并配套全链路红线校验。

4. **全领域企业知识库 V2（团队独立 SQLite + 极简 2-Tab 工作台）**
   - **7 种格式结构保真解析与语义分块**：支持 `.docx / .xlsx / .csv / .pdf（文字型）/ .pptx / .md / .txt`，完整保留章节路径、表格表头、PPT 讲者备注、Q&A 问答对、步骤清单与完整案例段，解决「一文多类混杂上传」难题。
   - **单向零重复脱敏与 6 类稳态提卡**：先在本机执行唯一一次确定性硬安检（抹除手机/微信/wxid/QQ/邮箱/证件/姓氏称谓，拦截底价返佣与提示词注入），再交由 `gemini-3.5-flash` 纯文本（0 Search 额度，支持纯本机 Ollama 离线模式切换）精准拆分为 6 类资产卡片（`官方与行业 / 企业与产品 / 专业经验 / 真实案例 / 客户痛点 / 表达素材`）；仅对「真实案例」执行本机 Ollama 深度组合特征匿名化与二次复检，通过即强制第三人称免审启用。
   - **最低 Search 额度官网核验**：支持自动从上传文档抽取候选官网链接、一键单卡/全列表逐个核验（带实时进度条与停止按钮）及全分类一键启用；优先免费 HTTPS 直连抓取并按 `ETag`/SHA-256 指纹分层探活（AI 自动识别 24h / 7天 / 30天周期，未变更 0 模型调用），Search 额度达日/月上限自动优雅降级。
   - **双路混合选材与双轨引用核查**：写稿时按权限 + 行业/市场硬过滤，再以 BM25 + 本机免费 `qwen3-embedding:0.6b` 向量做 RRF 融合并按口播架构配额装配证据简报；成稿页自动回溯标出 `🟢 原文一致 / 🔵 依据改写 / 🟡 偏移提醒` 来源分级及推算/断言防错提醒。

5. **团队 / 成员 / IP 三级权限隔离与任务持久化**
   - 每团队独立工作空间与 SQLite 任务表（支持多篇生成中断恢复与失败单篇重试）；企业知识库原件、成员账号管理、团队规则与操作审计严格仅管理员可见，普通成员仅在授权 IP 写稿时由后端只读调用已启用知识卡片。

---

## 二、整体架构

```mermaid
flowchart TB
    WEB["全领域创作工作台（Next.js 16 · 3090）<br/>创作身份切换 · 写口播稿 · 一键拆解对标博主 · 批注/直改 · 费用审计"]
    BOT["企业微信 AI 员工 / 外部 MCP 客户端<br/>API Key 鉴权调用"]

    subgraph IP["① 用户 IP 身份空间（按成员隔离）"]
        PROF["全领域通用 / 留学规划 1 号空间 / 成员自定义多 IP<br/>人设定位 · 私有业务资料 · 个人避讳词 · 权威参考域名"]
    end

    subgraph Disassembly["② 一键拆解对标博主流水线（锁定单人口播）"]
        COL["SocialDataX 自动采集<br/>小红书/抖音宽扫 · 按点赞降序取 Top 1–100"]
        ASR["本机 RTX 3080 FunASR (.venv-asr)<br/>单队列限流 · note_id 永久缓存 · 0 转写费"]
        SKILL["Skill 同源四维精拆 & 校验<br/>多原型路由 · 跨行业去留学化示范稿"]
        PACKS["4 件套热插拔风格包 + 架构手册知识库<br/>个人私有 / 管理员团队共享隔离"]
        COL --> ASR --> SKILL --> PACKS
    end

    subgraph Main["③ 全领域确定性写稿与去 AI 引擎"]
        RES["分域实时事实检索<br/>留学：9 国 61 校官网 + 留学库<br/>其他行业：全网权威信源 + 当前 IP 私有资料"]
        HOT["全平台今日热点借势<br/>6 大社媒热榜 + 全网新闻日缓存"]
        GEN["单次结构化直出 + AI 改稿<br/>活人语感标杆 · 术语翻人话 · 纯自然流/轻互动"]
        RES --> GEN
        HOT -. "可选挂载热点" .-> GEN
        PROF -. "注入身份与私有资料" .-> RES
        PROF -. "注入人设与避讳词" .-> GEN
        PACKS -. "注入纯骨架与口语节奏" .-> GEN
    end

    subgraph Agent["④ 旁路可控规则进化 Agent + MCP 网关"]
        LOOP["划词批注 / 并排直改 → 四分流动态规则库（≤12条 / 1秒回滚）"]
        GUARD["MCP 17 工具 Streamable HTTP + 外层防烧钱护栏"]
    end

    WEB --> IP
    WEB --> Disassembly
    WEB --> Main
    WEB --> LOOP
    BOT --> GUARD --> Main
    LOOP -. "热加载生效" .-> GEN
```

---

## 三、核心内置风格包与可扩展能力

- **3 套跨行业基准风格包**（内置于 `style_packs/`，热插拔切换，含商业化 4 维气质坐标与去名化标签）：
  - `xiaolin`（深度知识拆解 · 700–850 字 · 5 套架构）
  - `yuanzhongxiaoxu`（短平快犀利避坑 · 280–450 字 · 3 套架构）
  - `bubugao`（案例反转拆局 · 450–650 字 · 3 套架构，纯单人口播提词器形态）
- **成员按需扩展**：任意成员均可在创作首页粘贴小红书/抖音对标博主主页链接，一键拆解生成属于自己的私有风格包与 Markdown 架构手册，立即切回写稿使用。
- **企微 MCP 与 CLI-Anything**：完整保留 17 项管理级 MCP 工具、双层防烧钱护栏（外层日预算 ¥20 / 30 次 / 5 并发 / 5 分钟防重 + 内层 3 步 / ¥3.8 / 120s 早停）与本机 CLI-Anything 命令行接口。

---

## 四、技术栈与开发站启动（与生产站双环境隔离）

- **前端**：Next.js 16（Turbopack）、React、TypeScript、同源反代服务（开发站端口 `3090`）
- **后端**：Python 3.12 / 3.14（`.venv`）、FastAPI（开发站端口 `8010`）、SQLite（每团队独立 `kb.sqlite3` & `tasks.sqlite3`）、Gemini 系列模型、本机 Ollama（`qwen3-embedding:0.6b` / `qwen3:4b`）、SocialDataX OpenAPI、Streamable HTTP MCP
- **本地 GPU 转写**：独立 CUDA 环境 `.venv-asr` + PyTorch + FunASR（`paraformer-zh` / `fsmn-vad` / `ct-punc`）
- **测试覆盖**：173 项全栈自动化测试 + 60 块跨行业黄金评测集（`scripts/eval_kb_v2_golden_benchmark.py`）

### 本地开发站启动命令（`dev` 分支，不触碰生产 `3088 / 8000`）

```powershell
# 1. 安装后端主环境依赖并构建前端
uv sync --extra dev
Set-Location web; npm.cmd install; npm.cmd run build; Set-Location ..

# 2. 复制环境变量模板并填入 GEMINI_API_KEY / SOCIALDATAX_API_KEY
Copy-Item .env.example .env

# 3. 启动开发站后端 (8010) 与前端 (3090)
$env:APP_ENV='dev'; $env:SCRIPTGEN_API_ORIGIN='http://127.0.0.1:8010'
.\.venv\Scripts\python.exe -m uvicorn app.server:app --host 127.0.0.1 --port 8010

# 另开终端启动前端 (3090)
Set-Location web
$env:PORT='3090'; $env:HOST='127.0.0.1'; $env:SCRIPTGEN_API_ORIGIN='http://127.0.0.1:8010'
node.exe server.mjs

# 4. 运行全量自动化测试与前端生产构建校验
.\.venv\Scripts\python.exe -m pytest tests -q
Set-Location web; npm.cmd run build; Set-Location ..
```

### 相关文档

- 企微 AI 员工 MCP 接入指南：[docs/MCP_INTEGRATION_GUIDE.md](docs/MCP_INTEGRATION_GUIDE.md)
- CLI-Anything 命令行与 Agent 接入指南：[docs/CLI_ANYTHING_HARNESS.md](docs/CLI_ANYTHING_HARNESS.md)
- 环境变量配置模板：[.env.example](.env.example)

MIT © 2026 张艳
