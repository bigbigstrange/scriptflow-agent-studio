---
name: cli-anything-scriptflow
description: Operate ScriptFlow Agent Studio (AI study-abroad script generation, daily hot-news bridging, rule-evolution Agent, history library, 188-doc KB, and Word .docx export) via deterministic CLI-Anything commands with --json output and stateful Undo/Redo sessions.
---

# ScriptFlow Agent Studio — CLI-Anything Skill

Use `cli-anything-scriptflow` whenever an AI agent or developer needs to drive the running ScriptFlow Agent Studio platform from the terminal without GUI clicks or loading 17 MCP schemas into context.

## Connection & Auth

- Auto-reads `SCRIPTFLOW_URL` (default `http://127.0.0.1:3088`, LAN `http://192.168.61.213:3088`), `SCRIPTFLOW_API_KEY` / `MCP_API_KEY` (auto-loaded from `.env`), and `SCRIPTFLOW_OPERATOR`.
- Always pass `--json` before the subcommand for machine-readable structured JSON output.

## Core Commands (Agent Quick Reference)

```bash
# 1. Inspect platform catalog & daily cost guardrails (¥0, instant)
cli-anything-scriptflow --json catalog
cli-anything-scriptflow --json guard

# 2. Fetch or refresh daily breaking news for 3-1-6 study-abroad bridging
cli-anything-scriptflow --json news list
cli-anything-scriptflow --json news refresh

# 3. Generate a spoken script (optionally bound to a hot news ID)
cli-anything-scriptflow --json script generate "双非均分85申香港硕士值不值" --arch onion_four_layers --country HK --style sharp_debunker
cli-anything-scriptflow --json script generate "美元跌到6块7，去美国留学真省钱了？" --hot-news-id <news_id>

# 4. Run multi-architecture parallel generation and wait for completion
cli-anything-scriptflow --json script batch "英国留学一年花多少钱" --arch onion_four_layers --arch multi_entity_comparison --wait

# 5. Revise current session script (supports title-only, body-only, or both) + Undo/Redo
cli-anything-scriptflow --json script revise "只修改标题，更有反差感（18字内），正文一字不改"
cli-anything-scriptflow --json session undo
cli-anything-scriptflow --json session redo

# 6. Export real Word (.docx) teleprompter file to local disk
cli-anything-scriptflow --json script export ./output/script.docx

# 7. History library & 188-doc local knowledge base
cli-anything-scriptflow --json history list --keyword 英国
cli-anything-scriptflow --json history get <script_id> --load
cli-anything-scriptflow --json kb search "帝国理工"

# 8. Rule-Evolution Agent & dynamic rules (hot reload + 1s rollback)
cli-anything-scriptflow --json rules overview
cli-anything-scriptflow --json rules extract --comment "写澳洲留学禁止一上来就说水硕"
cli-anything-scriptflow --json rules approve <proposal_id>
cli-anything-scriptflow --json rules rollback 2

# 9. Audit logs & members
cli-anything-scriptflow --json audit logs --limit 10
cli-anything-scriptflow --json audit members
```

## Guardrail Discipline

- If a command exits non-zero with `"code": "MCP_DAILY_BUDGET_EXCEEDED"`, `"MCP_DAILY_CALL_LIMIT_EXCEEDED"`, `"MCP_CONCURRENCY_LIMIT_EXCEEDED"`, or `"MCP_RATE_LIMIT_EXCEEDED"`, **stop immediately** and report the message to the user — never retry in a loop.
