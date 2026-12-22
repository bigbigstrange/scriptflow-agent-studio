# Link AI 留学文稿平台 · MCP 与 API 接入指南（企微 AI 员工管理员版）

本文档供内部 AI 员工 / Agent 项目直接通过 **标准 MCP（Streamable HTTP）** 或 **HTTP API** 调用本网站全部能力（管理员权限）。

---

## 1. 接入地址与鉴权

- **局域网 MCP 端点（推荐，标准 Streamable HTTP，无状态 JSON 响应）**：
  `http://192.168.61.213:3088/mcp`
- **局域网 HTTP API 前缀（可直接用于导出 Word 等二进制接口）**：
  `http://192.168.61.213:3088/api`
- **鉴权方式（二选一，均拥有管理员权限）**：
  - `Authorization: Bearer <MCP_API_KEY>`
  - `X-API-Key: <MCP_API_KEY>`
- **可选调用人归属头（强烈建议企微 AI 员工传入）**：
  - `X-Operator-Name: <URL 编码后的企微发指令人姓名>`（不传则默认记为 `AI员工(MCP)`）
  - 每次写稿、改稿、规则变更都会自动记入网站后台的「操作记录与费用」，便于统计每人调用次数与人民币花费。

> 密钥位置：宿主机 `code/.env` 中的 `MCP_API_KEY` 字段。

---

## 2. 标准 MCP 客户端配置示例

适用于任意支持 Streamable HTTP 的 MCP Client / Agent 框架（Claude、Cursor、Dify、自研 Python/TS Agent）：

```json
{
  "mcpServers": {
    "link-study-abroad-studio": {
      "type": "streamable-http",
      "url": "http://192.168.61.213:3088/mcp",
      "headers": {
        "Authorization": "Bearer <填入 MCP_API_KEY>",
        "X-Operator-Name": "%E4%BC%81%E5%BE%AEAI%E5%91%98%E5%B7%A5"
      }
    }
  }
}
```

---

## 3. 已开放的全部 18 个管理员级 MCP 工具

### 〇、防死循环护栏与配额查询（免费只读）
| 工具名 | 作用 |
|---|---|
| `get_mcp_guard_status` | 查看今日已用预算（默认上限 ¥20/天）、今日已调次数（默认 30 次/天）、当前并发（默认上限 5）、5 分钟同题防重配置 |

> **内置防死循环烧钱护栏（服务端硬熔断，0 Token 拦截）**：
> - **每日预算熔断**：默认 **¥20 / 天**（`.env` 中 `MCP_DAILY_BUDGET_CNY` 可调，重启动不丢账）；
> - **每日计费次数熔断**：默认 **30 次 / 天**（`MCP_DAILY_CALL_LIMIT`）；
> - **最大同时并发**：默认 **5 个任务**（`MCP_MAX_CONCURRENT_JOBS`）；
> - **5 分钟同题防抖去重**：相同选题+架构+热点在 **5 分钟（300 秒）内**重复调用，正在跑时直接提示等待、刚跑完时直接复用现成稿件（**¥0、不重复扣费**）；
> - **每分钟速率限制**：默认最多 **10 次/分钟**（`MCP_MAX_CALLS_PER_MINUTE`）；
> - **紧急总开关**：`.env` 设 `MCP_ENABLED=false` 重启即可 1 秒全局掐断。
>
> 若工具返回 `blocked: true` 或 `deduplicated: true`，AI 员工应直接将提示内容反馈给用户，**严禁继续循环重试**。

### 一、目录与今日热点借势
| 工具名 | 作用 | 企微群典型用法 |
|---|---|---|
| `get_platform_catalog` | 查询 5 套小Lin架构、9 个国家/61 所院校、3 套语气风格、当前规则版本与主力模型 | AI 员工启动或需要列选项时调用 |
| `get_today_hot_news` | 获取今日缓存的 6～8 条财经职场 / AI科技 / 留学政策热闻（含推荐选题与切入角，29ms 秒回、¥0） | “今天有什么适合借势写留学的真新闻？” |
| `refresh_today_hot_news` | 强制重新联网抓取今日最新热闻并更新全团队缓存 | “帮我重新拉一批今天的最新热点” |

### 二、核心写稿、改稿与红线体检
| 工具名 | 作用 | 企微群典型用法 |
|---|---|---|
| `generate_script` | **企微最常用！** 一键生成单篇完整口播终稿（约 35～60 秒），支持传 `hot_news_id` 自动按 3-1-6 热点借势节奏成稿，默认顺手存入网站历史文稿库，返回 `title`、`body`、`word_count`、`critic_score`、`cost_cny`、`history_id` | “帮我写一篇双非均分85申港硕的口播稿” |
| `start_batch_scripts` | 异步发起多架构并行生成任务（一次 2～5 套），立即返回 `job_id` 不超时 | “同一个选题用 3 种不同架构各写一篇” |
| `get_batch_scripts_status` | 按 `job_id` 轮询多架构批量任务进度与全部成稿 | 配合 `start_batch_scripts` 使用 |
| `revise_script` | 按自然语言修改意见精修一整篇文稿，返回改后正文、评分与费用 | “把刚刚那篇开头改得更犀利，结尾再短一点” |
| `check_script_redlines` | 5 毫秒红线体检（标题 < 20 字、篇幅、违禁词、书面腔、圈内黑话） | “帮我体检一下这段自己写的口播稿” |

### 三、历史文稿库管理（与网页端实时同步）
| 工具名 | 作用 |
|---|---|
| `list_history_scripts` | 按关键词搜索历史已保存文稿 |
| `get_history_script` | 按 `script_id` 读取历史文稿完整正文与官网核验记录 |
| `save_history_script` | 将文稿保存/更新到网站历史库（网页端立即可见与导出 Word） |
| `delete_history_script` | 删除指定历史文稿（管理员权限） |

### 四、本地 188 份留学知识库检索
| 工具名 | 作用 |
|---|---|
| `search_knowledge_base` | 搜索本地 4 大类知识库（历史稿件事实、文书存档、留学资料库、顾问培训） |
| `read_knowledge_document` | 读取指定知识库文档正文（最多 12,000 字） |

### 五、写稿规则库与全站管理（管理员权限）
| 工具名 | 作用 |
|---|---|
| `get_writing_rules_overview` | 查看生效版本、L1 全局规则、L2 风格包、禁用词库、版本历史与待审批提案 |
| `manage_writing_rules` | 一站式规则管理：`extract_and_publish`（按改稿意见/改稿对比抽象规则并可选直接发布）、`approve_proposal`、`reject_proposal`、`rollback`、`toggle_l1`、`delete_l1` |
| `get_audit_and_members` | 查看全员操作记录与人民币费用统计（`view="audit"`）或成员账号列表（`view="members"`） |

---

## 4. 企微 AI 员工接入注意事项

1. **长耗时超时设置**：调用 `generate_script` / `revise_script` 时，请把 MCP Client 的单次工具调用超时设为 **≥ 120 秒**（正常 35～60 秒返回）；如果一次要生成 3～5 个架构版本，推荐用 `start_batch_scripts` + `get_batch_scripts_status` 异步轮询，彻底避免企微回调超时。
2. **导出 Word 发送企微群**：若需把生成的稿子转成 `.docx` 发到企微群，用同一个 `X-API-Key` 直接调用 HTTP 接口 `POST http://192.168.61.213:3088/api/export/docx` 即可拿回二进制 Word 文件流。
3. **快速连通自测（无需 MCP SDK，curl / Python 均可）**：

```bash
curl -X POST http://192.168.61.213:3088/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer <MCP_API_KEY>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```
