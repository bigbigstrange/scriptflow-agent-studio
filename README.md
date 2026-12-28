# ScriptFlow Agent Studio · 全领域 AI 口播创作、对标拆解与规则自进化平台（`dev` 分支）

> **分支说明**：本 README 对应最新 **`dev` 开发分支**（全领域 IP 口播创作 + 对标博主一键链接拆解 + 去 AI 活人感引擎 + 规则自进化）。主分支 `master` 的原「留学文稿内部生产平台」及其 README 保持原样不变、物理双环境完全隔离。

面向个人 IP、MCN 机构与多行业自媒体团队的全栈 AI 单人口播生产平台，融合 **全领域 IP 身份空间**、**创作首页一键拆解对标博主（SocialDataX + 本机 RTX 3080 FunASR + Skill 同源精拆）**、**全领域去 AI 活人感写稿引擎**、**全平台今日热点借势**、**旁路轻量可控规则进化 Agent** 与 **企业级 MCP 开放服务**。

![Python](https://img.shields.io/badge/Python-3.12%2F3.14-3776AB.svg)
![Next.js](https://img.shields.io/badge/Next.js-16%20%2B%20TypeScript-111827.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688.svg)
![FunASR](https://img.shields.io/badge/FunASR-RTX%203080%20Local%20GPU-76B900.svg)
![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP%20(17%20Tools)-0078BD.svg)
![Tests](https://img.shields.io/badge/Automated%20Tests-150%20Passed-brightgreen.svg)

| 核心指标 | 实测表现 |
|---|---|
| 覆盖领域 | **全领域通用**（汽车、法律、财经、职场、房产、商业、医美等 10 类行业预设 + 完整保留「留学规划 · 李颖博士」1 号预设空间） |
| 博主拆解能力 | 粘贴小红书 / 抖音主页链接 → 自定义读取 **1–100 条**按点赞降序抓取 → 本机 RTX 3080 FunASR **¥0.00/条**缓存转写 → Skill 同源精拆入库 |
| 单篇成稿成本 | 均价 **¥0.66 / 篇**（单次结构化直出），批量最高 **16 篇并发**共享 1 次联网调研 |
| 热点日缓存开销 | 融合 6 大社媒热榜 + 全网新闻，全团队按日共享仅 **¥0.16/天**，二次访问 **29ms** |
| 规则治理上限 | 全局底线硬封顶 **≤12 条 / ≤1,200 字**，支持 **50 版本 1 秒回滚**与成员规则隔离 |
| 自动化测试覆盖 | **150 项**后端、全领域 IP 隔离、博主拆解、MCP 与 CLI-Anything 自动化测试全部通过 |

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
- **后端**：Python 3.12 / 3.14（`.venv`）、FastAPI（开发站端口 `8010`）、Gemini 系列模型、SocialDataX OpenAPI、Streamable HTTP MCP
- **本地 GPU 转写**：独立 CUDA 环境 `.venv-asr` + PyTorch + FunASR（`paraformer-zh` / `fsmn-vad` / `ct-punc`）
- **测试覆盖**：150 项自动化测试（含原 147 项全套留学与平台回归测试 + 新增全领域 IP 隔离、拆解与去 AI 专项测试）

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
