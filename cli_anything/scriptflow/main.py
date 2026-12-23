"""ScriptFlow Agent Studio — CLI-Anything 风格 Agent-Native CLI 与有状态 REPL。

遵循 HKUDS/CLI-Anything 规范：
- 任意子命令均支持 `--json` 机器可读结构化输出（零上下文膨胀）；
- 无子命令启动即进入有状态交互式 REPL，内置当前文稿上下文与 Undo/Redo 撤销栈；
- 全部命令直连运行中的真实 ScriptFlow 网站后端（复用 API Key 鉴权与五层防烧钱护栏），并支持本地导出真实 .docx 提词器文件。
"""

from __future__ import annotations

import json
import shlex
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import click

from cli_anything.scriptflow import __version__
from cli_anything.scriptflow.client import ScriptFlowClient, ScriptFlowClientError
from cli_anything.scriptflow.session import DraftSnapshot, SessionStore


@dataclass
class CliContext:
    client: ScriptFlowClient
    session: SessionStore
    json_mode: bool = False


def _emit(ctx_obj: CliContext, data: Any, human_lines: list[str] | None = None) -> None:
    if ctx_obj.json_mode:
        click.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if human_lines is not None:
        for line in human_lines:
            click.echo(line)
        return
    click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _fail(ctx_obj: CliContext, message: str, *, code: str = "CLI_ERROR", details: Any = None) -> None:
    if ctx_obj.json_mode:
        payload: dict[str, Any] = {"ok": False, "code": code, "error": message}
        if details is not None:
            payload["details"] = details
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        click.secho(f"[错误] {message}", fg="red", err=True)
    raise click.exceptions.Exit(1)


def _call_tool_or_fail(ctx_obj: CliContext, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        result = ctx_obj.client.call_tool(tool_name, arguments)
    except ScriptFlowClientError as exc:
        _fail(ctx_obj, str(exc), code="BACKEND_ERROR", details=exc.payload)
        raise AssertionError("unreachable")
    if result.get("blocked") is True:
        _fail(ctx_obj, str(result.get("message") or "触发护栏拦截"), code=str(result.get("code") or "BLOCKED"), details=result)
    if result.get("ok") is False and result.get("error"):
        _fail(ctx_obj, str(result["error"]), code=str(result.get("code") or "TOOL_ERROR"), details=result)
    return result


def _run_repl(cli_group: click.Group, ctx: click.Context) -> None:
    ctx_obj: CliContext = ctx.obj
    click.secho(f"ScriptFlow Agent Studio · CLI-Anything REPL (v{__version__})", fg="cyan", bold=True)
    click.echo(f"后端地址: {ctx_obj.client.base_url}  |  操作人: {ctx_obj.client.operator}")
    click.echo("输入任意子命令（如 catalog / news list / script generate \"选题\" / session undo），输入 help 查看帮助，exit 退出。\n")

    while True:
        state = ctx_obj.session.load()
        draft_tag = f" [{state.current.title[:12]}]" if state.current else ""
        try:
            raw = input(f"scriptflow{draft_tag}> ").strip()
        except (EOFError, KeyboardInterrupt):
            click.echo("")
            break
        if not raw:
            continue
        if raw.lower() in {"exit", "quit", "q"}:
            break
        if raw.lower() in {"help", "?"}:
            click.echo(cli_group.get_help(ctx))
            continue
        try:
            args = shlex.split(raw)
        except ValueError as exc:
            click.secho(f"命令解析失败：{exc}", fg="red")
            continue
        if not args:
            continue
        base_args: list[str] = []
        if ctx_obj.json_mode and "--json" not in args:
            base_args.append("--json")
        try:
            cli_group.main(
                args=[*base_args, *args],
                prog_name="cli-anything-scriptflow",
                standalone_mode=False,
                obj=ctx_obj,
            )
        except click.ClickException as exc:
            exc.show()
        except click.exceptions.Exit:
            pass
        except SystemExit:
            pass


@click.group(invoke_without_command=True)
@click.option("--json", "json_mode", is_flag=True, help="输出机器可读的严格 JSON（供 AI Agent / 脚本调用）。")
@click.option("--url", default=None, help="网站服务地址（默认读取 SCRIPTFLOW_URL 或 http://127.0.0.1:3088）。")
@click.option("--api-key", default=None, help="MCP API Key（默认自动读取环境变量或项目 .env）。")
@click.option("--operator", default=None, help="操作人标识（写入网站审计与费用记录，默认 CLI-Anything）。")
@click.option("--session-file", type=click.Path(path_type=Path), default=None, help="自定义会话状态文件路径。")
@click.version_option(version=__version__, prog_name="cli-anything-scriptflow")
@click.pass_context
def cli(
    ctx: click.Context,
    json_mode: bool,
    url: str | None,
    api_key: str | None,
    operator: str | None,
    session_file: Path | None,
) -> None:
    """ScriptFlow Agent Studio — CLI-Anything Agent-Native 命令行工具。

    无子命令直接运行进入有状态交互式 REPL；所有子命令均支持 --json 结构化输出。
    """
    if isinstance(ctx.obj, CliContext):
        if json_mode:
            ctx.obj.json_mode = True
    else:
        client = ScriptFlowClient(base_url=url, api_key=api_key, operator=operator)
        session = SessionStore(session_file)
        ctx.obj = CliContext(client=client, session=session, json_mode=json_mode)
    if ctx.invoked_subcommand is None:
        _run_repl(cli, ctx)


# ---------------------------------------------------------------------------
# 一、目录与护栏状态
# ---------------------------------------------------------------------------


@cli.command("catalog")
@click.pass_obj
def cmd_catalog(ctx_obj: CliContext) -> None:
    """查看平台基础目录（5 套架构、3 套语气风格、9 国 61 校、当前规则版本与模型）。"""
    data = _call_tool_or_fail(ctx_obj, "get_platform_catalog")
    lines = [
        f"主力模型: {data.get('active_model')}  |  规则版本: v{data.get('rules_version')}",
        "\n【文稿架构】",
        *[f"  - {a['id']}: {a['name']}" for a in data.get("architectures") or []],
        "\n【语气风格包】",
        *[f"  - {p['id']}: {p['name']}（{p.get('description', '')}）" for p in data.get("style_profiles") or []],
        "\n【覆盖国家】",
        "  " + " / ".join(f"{c['name']}({c['code']}, {len(c.get('schools') or [])}校)" for c in data.get("countries") or []),
    ]
    _emit(ctx_obj, data, lines)


@cli.command("guard")
@click.pass_obj
def cmd_guard(ctx_obj: CliContext) -> None:
    """查看防死循环烧钱护栏状态（今日预算、次数、并发与 5 分钟防重配置）。"""
    data = _call_tool_or_fail(ctx_obj, "get_mcp_guard_status")
    lines = [
        f"日期: {data.get('date')}  |  总开关: {'开启' if data.get('enabled') else '已关闭'}",
        f"今日费用: ¥{data.get('today_cost_cny')} / ¥{data.get('daily_budget_cny')}（剩余 ¥{data.get('remaining_budget_cny')}）",
        f"今日次数: {data.get('today_calls')} / {data.get('daily_call_limit')}（剩余 {data.get('remaining_calls')}）",
        f"当前并发: {data.get('active_jobs')} / {data.get('max_concurrent_jobs')}  |  防重窗口: {data.get('dedup_window_seconds')}s",
    ]
    _emit(ctx_obj, data, lines)


# ---------------------------------------------------------------------------
# 二、今日热点借势
# ---------------------------------------------------------------------------


@cli.group("news")
def news_group() -> None:
    """今日热点借势热闻查询与刷新。"""


@news_group.command("list")
@click.option("--category", type=click.Choice(["all", "finance_jobs", "ai_tech", "study_policy"]), default="all", show_default=True)
@click.option("--no-auto-fetch", is_flag=True, help="仅读取本地缓存，不触发首次联网拉取。")
@click.pass_obj
def news_list(ctx_obj: CliContext, category: str, no_auto_fetch: bool) -> None:
    """列出今日缓存的借势热闻（含推荐选题与切入角）。"""
    data = _call_tool_or_fail(ctx_obj, "get_today_hot_news", {"category": category, "auto_fetch": not no_auto_fetch})
    items = data.get("items") or []
    lines = [f"日期: {data.get('date')}  |  共 {data.get('count', len(items))} 条（缓存={data.get('cached')}）"]
    for idx, item in enumerate(items, start=1):
        lines.append(f"\n{idx}. [{item.get('id')}] [{item.get('category_label')}] {item.get('headline')}")
        lines.append(f"   推荐选题: {item.get('suggested_topic')}")
        lines.append(f"   切入角度: {item.get('bridge_angle')}")
    _emit(ctx_obj, data, lines)


@news_group.command("refresh")
@click.pass_obj
def news_refresh(ctx_obj: CliContext) -> None:
    """强制重新联网抓取今日最新热闻并刷新全团队缓存。"""
    data = _call_tool_or_fail(ctx_obj, "refresh_today_hot_news")
    items = data.get("items") or []
    lines = [f"已刷新今日热点，共 {len(items)} 条，本次费用 ¥{data.get('cost_cny', 0)}。"]
    for item in items:
        lines.append(f"  - [{item.get('id')}] {item.get('headline')}")
    _emit(ctx_obj, data, lines)


# ---------------------------------------------------------------------------
# 三、核心写稿、批量并行、改稿与导出 Word
# ---------------------------------------------------------------------------


@cli.group("script")
def script_group() -> None:
    """单篇写稿、多架构并行、精修改稿与提词器 Word 导出。"""


@script_group.command("generate")
@click.argument("topic")
@click.option("--arch", "architecture_id", default="onion_four_layers", show_default=True, help="文稿架构 ID。")
@click.option("--style", "style_profile_id", default=None, help="语气风格 ID（默认沿用当前会话风格）。")
@click.option("--country", "target_countries", multiple=True, help="目标国家代码（可多次传入，如 --country UK --country HK）。")
@click.option("--school", "target_schools", multiple=True, help="目标院校 ID（可多次传入）。")
@click.option("--audience", "target_audience", default="留学申请学生及家长", show_default=True)
@click.option("--hot-news-id", default="", help="绑定今日热闻 ID，自动按 3-1-6 热点借势节奏成稿。")
@click.option("--no-save", is_flag=True, help="不自动保存到网站历史文稿库。")
@click.option("--mode", type=click.Choice(["auto", "live", "mock"]), default="auto", show_default=True)
@click.pass_obj
def script_generate(
    ctx_obj: CliContext,
    topic: str,
    architecture_id: str,
    style_profile_id: str | None,
    target_countries: tuple[str, ...],
    target_schools: tuple[str, ...],
    target_audience: str,
    hot_news_id: str,
    no_save: bool,
    mode: str,
) -> None:
    """一键生成单篇口播终稿，并自动载入当前会话（支持后续 revise / undo / export）。"""
    state = ctx_obj.session.load()
    style_id = style_profile_id or state.active_style or "standard_balanced"
    data = _call_tool_or_fail(
        ctx_obj,
        "generate_script",
        {
            "topic": topic,
            "architecture_id": architecture_id,
            "target_countries": list(target_countries) or None,
            "target_schools": list(target_schools) or None,
            "target_audience": target_audience,
            "style_profile_id": style_id,
            "hot_news_id": hot_news_id,
            "save_to_history": not no_save,
            "mode": mode,
        },
    )
    if data.get("title") and data.get("body"):
        updated_state = ctx_obj.session.set_draft(
            DraftSnapshot(
                title=str(data["title"]),
                body=str(data["body"]),
                topic=topic,
                architecture_id=str(data.get("architecture_id") or architecture_id),
                history_id=str(data.get("history_id") or ""),
                style_profile_id=style_id,
                note="generate_script",
            )
        )
        if hot_news_id:
            updated_state.last_hot_news_id = hot_news_id
            ctx_obj.session.save(updated_state)

    lines = [
        f"标题: {data.get('title')}（{data.get('title_chars', 0)} 字）",
        f"架构: {data.get('architecture_name')}  |  字数: {data.get('word_count')}  |  评分: {data.get('critic_score')}  |  费用: ¥{data.get('cost_cny')}",
        f"历史库 ID: {data.get('history_id') or '未保存'}",
        "",
        str(data.get("body") or ""),
    ]
    _emit(ctx_obj, data, lines)


@script_group.command("batch")
@click.argument("topic")
@click.option("--arch", "architecture_ids", multiple=True, required=True, help="多套架构 ID（可重复传 2~5 次）。")
@click.option("--style", "style_profile_id", default=None, help="语气风格 ID。")
@click.option("--country", "target_countries", multiple=True)
@click.option("--school", "target_schools", multiple=True)
@click.option("--audience", "target_audience", default="留学申请学生及家长", show_default=True)
@click.option("--hot-news-id", default="")
@click.option("--wait", is_flag=True, help="阻塞轮询直到全部架构生成完成。")
@click.option("--poll-interval", type=float, default=2.0, show_default=True)
@click.option("--mode", type=click.Choice(["auto", "live", "mock"]), default="auto", show_default=True)
@click.pass_obj
def script_batch(
    ctx_obj: CliContext,
    topic: str,
    architecture_ids: tuple[str, ...],
    style_profile_id: str | None,
    target_countries: tuple[str, ...],
    target_schools: tuple[str, ...],
    target_audience: str,
    hot_news_id: str,
    wait: bool,
    poll_interval: float,
    mode: str,
) -> None:
    """异步发起多架构并行写稿（加 --wait 可自动等待全部成稿）。"""
    state = ctx_obj.session.load()
    style_id = style_profile_id or state.active_style or "standard_balanced"
    data = _call_tool_or_fail(
        ctx_obj,
        "start_batch_scripts",
        {
            "topic": topic,
            "architecture_ids": list(architecture_ids),
            "target_countries": list(target_countries) or None,
            "target_schools": list(target_schools) or None,
            "target_audience": target_audience,
            "style_profile_id": style_id,
            "hot_news_id": hot_news_id,
            "mode": mode,
        },
    )
    job_id = str(data.get("job_id") or "")
    if job_id:
        state.last_batch_job_id = job_id
        ctx_obj.session.save(state)
    if wait and job_id:
        while data.get("status") == "running":
            time.sleep(max(0.2, poll_interval))
            data = _call_tool_or_fail(ctx_obj, "get_batch_scripts_status", {"job_id": job_id})
    lines = [
        f"批量任务 ID: {job_id}  |  状态: {data.get('status')}  |  总费用: ¥{data.get('total_cost_cny', 0)}",
        *[
            f"  - {it.get('architecture_name')} ({it.get('architecture_id')}): {it.get('status')} / {it.get('stage')}"
            for it in data.get("items") or []
        ],
    ]
    _emit(ctx_obj, data, lines)


@script_group.command("batch-status")
@click.argument("job_id", required=False, default="")
@click.pass_obj
def script_batch_status(ctx_obj: CliContext, job_id: str) -> None:
    """查询多架构批量任务进度与全部成稿（不传 job_id 默认查最近一次）。"""
    target_id = job_id.strip() or ctx_obj.session.load().last_batch_job_id
    if not target_id:
        _fail(ctx_obj, "请提供 job_id，或先运行 script batch 创建批量任务。")
    data = _call_tool_or_fail(ctx_obj, "get_batch_scripts_status", {"job_id": target_id})
    lines = [
        f"批量任务 ID: {data.get('job_id')}  |  状态: {data.get('status')}  |  总费用: ¥{data.get('total_cost_cny', 0)}",
    ]
    for it in data.get("items") or []:
        script = it.get("script") or {}
        title_part = f" -> 《{script.get('title')}》" if script.get("title") else ""
        lines.append(f"  - {it.get('architecture_name')}: {it.get('status')} ({it.get('stage')}){title_part}")
    _emit(ctx_obj, data, lines)


@script_group.command("revise")
@click.argument("instruction")
@click.option("--title", default="", help="原标题（留空则自动使用当前会话文稿标题）。")
@click.option("--body", default="", help="原正文（留空则自动使用当前会话文稿正文）。")
@click.option("--body-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="从本地文件读取原正文。")
@click.option("--style", "style_profile_id", default=None, help="语气风格 ID。")
@click.option("--mode", type=click.Choice(["auto", "live", "mock"]), default="auto", show_default=True)
@click.pass_obj
def script_revise(
    ctx_obj: CliContext,
    instruction: str,
    title: str,
    body: str,
    body_file: Path | None,
    style_profile_id: str | None,
    mode: str,
) -> None:
    """精修改稿：支持独立改标题、独立改正文或同时修改，改后自动入撤销栈（可 session undo）。"""
    state = ctx_obj.session.load()
    resolved_title = title.strip() or (state.current.title if state.current else "")
    resolved_body = body_file.read_text(encoding="utf-8") if body_file else (body or (state.current.body if state.current else ""))
    if not resolved_body.strip():
        _fail(ctx_obj, "当前会话没有文稿，请传 --body / --body-file，或先运行 script generate / history get --load。")
    style_id = style_profile_id or state.active_style or "standard_balanced"
    data = _call_tool_or_fail(
        ctx_obj,
        "revise_script",
        {
            "title": resolved_title,
            "body": resolved_body,
            "instruction": instruction,
            "style_profile_id": style_id,
            "mode": mode,
        },
    )
    if data.get("title") and data.get("body"):
        ctx_obj.session.set_draft(
            DraftSnapshot(
                title=str(data["title"]),
                body=str(data["body"]),
                topic=state.current.topic if state.current else resolved_title,
                architecture_id=state.current.architecture_id if state.current else "onion_four_layers",
                history_id=state.current.history_id if state.current else "",
                style_profile_id=style_id,
                note=f"revise: {instruction[:40]}",
            )
        )
    lines = [
        f"标题: {data.get('title')}（{data.get('title_chars', 0)} 字）",
        f"字数: {data.get('word_count')}  |  评分: {data.get('critic_score')}  |  费用: ¥{data.get('cost_cny')}",
        "",
        str(data.get("body") or ""),
    ]
    _emit(ctx_obj, data, lines)


@script_group.command("export")
@click.argument("output_path", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--history-id", default="", help="直接按历史文稿 ID 导出。")
@click.option("--title", default="", help="指定标题（留空用当前会话文稿）。")
@click.option("--body", default="", help="指定正文（留空用当前会话文稿）。")
@click.pass_obj
def script_export(ctx_obj: CliContext, output_path: Path, history_id: str, title: str, body: str) -> None:
    """调用真实后端接口导出提词器 Word (.docx) 文件到本地磁盘。"""
    arch_id = "onion_four_layers"
    topic = ""
    findings: list[dict[str, Any]] = []
    if history_id.strip():
        rec = _call_tool_or_fail(ctx_obj, "get_history_script", {"script_id": history_id.strip()})
        resolved_title = str(rec.get("title") or "")
        resolved_body = str(rec.get("body") or "")
        topic = str(rec.get("topic") or resolved_title)
        arch_id = str(rec.get("architecture_id") or arch_id)
        findings = list(rec.get("official_findings") or [])
    else:
        state = ctx_obj.session.load()
        resolved_title = title.strip() or (state.current.title if state.current else "")
        resolved_body = body.strip() or (state.current.body if state.current else "")
        topic = (state.current.topic if state.current else "") or resolved_title
        arch_id = (state.current.architecture_id if state.current else "") or arch_id
    if not resolved_body.strip():
        _fail(ctx_obj, "没有可导出的文稿，请提供 --history-id / --body，或先生成/载入一篇文稿。")
    try:
        docx_bytes = ctx_obj.client.export_docx(
            title=resolved_title or "留学口播稿",
            body=resolved_body,
            topic=topic,
            architecture_id=arch_id,
            official_findings=findings,
        )
    except ScriptFlowClientError as exc:
        _fail(ctx_obj, str(exc), code="EXPORT_FAILED")
        raise AssertionError("unreachable")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(docx_bytes)
    payload = {
        "ok": True,
        "output_path": str(output_path.resolve()),
        "bytes": len(docx_bytes),
        "title": resolved_title or "留学口播稿",
    }
    _emit(ctx_obj, payload, [f"已导出提词器 Word：{payload['output_path']}（{payload['bytes']} 字节）"])


# ---------------------------------------------------------------------------
# 四、历史文稿库
# ---------------------------------------------------------------------------


@cli.group("history")
def history_group() -> None:
    """历史文稿库增删改查（与网页端实时同步）。"""


@history_group.command("list")
@click.option("--keyword", default="", help="按标题/选题/正文关键词筛选。")
@click.option("--limit", type=int, default=20, show_default=True)
@click.pass_obj
def history_list(ctx_obj: CliContext, keyword: str, limit: int) -> None:
    """列出历史已保存文稿。"""
    data = _call_tool_or_fail(ctx_obj, "list_history_scripts", {"keyword": keyword, "limit": limit})
    lines = [f"共命中 {data.get('total', 0)} 篇（显示 {len(data.get('items') or [])} 篇）："]
    for it in data.get("items") or []:
        lines.append(f"  - [{it.get('id')}] {it.get('title')}  ({it.get('architecture_name')}, 评分 {it.get('critic_score')})")
    _emit(ctx_obj, data, lines)


@history_group.command("get")
@click.argument("script_id")
@click.option("--load", "load_into_session", is_flag=True, help="顺手载入当前会话以便直接 revise 或 export。")
@click.pass_obj
def history_get(ctx_obj: CliContext, script_id: str, load_into_session: bool) -> None:
    """按 ID 读取单篇历史文稿完整正文。"""
    data = _call_tool_or_fail(ctx_obj, "get_history_script", {"script_id": script_id})
    if load_into_session and data.get("body"):
        ctx_obj.session.set_draft(
            DraftSnapshot(
                title=str(data.get("title") or ""),
                body=str(data.get("body") or ""),
                topic=str(data.get("topic") or ""),
                architecture_id=str(data.get("architecture_id") or "onion_four_layers"),
                history_id=str(data.get("id") or script_id),
                note=f"loaded from history {script_id}",
            )
        )
    lines = [
        f"ID: {data.get('id')}  |  标题: {data.get('title')}",
        f"国家: {data.get('countries')}  |  评分: {data.get('critic_score')}  |  更新时间: {data.get('updated_at')}",
        "",
        str(data.get("body") or ""),
    ]
    _emit(ctx_obj, data, lines)


@history_group.command("save")
@click.option("--title", default="", help="标题（留空用当前会话文稿）。")
@click.option("--body", default="", help="正文（留空用当前会话文稿）。")
@click.option("--script-id", default="", help="指定覆盖更新的文稿 ID。")
@click.option("--arch", "architecture_id", default="onion_four_layers", show_default=True)
@click.option("--country", "countries", multiple=True)
@click.pass_obj
def history_save(
    ctx_obj: CliContext,
    title: str,
    body: str,
    script_id: str,
    architecture_id: str,
    countries: tuple[str, ...],
) -> None:
    """将当前会话文稿或指定文稿保存到网站历史库。"""
    state = ctx_obj.session.load()
    resolved_title = title.strip() or (state.current.title if state.current else "")
    resolved_body = body.strip() or (state.current.body if state.current else "")
    resolved_arch = architecture_id or (state.current.architecture_id if state.current else "onion_four_layers")
    if not resolved_title or not resolved_body:
        _fail(ctx_obj, "保存需要非空的 title 和 body（可传参或先生成文稿）。")
    data = _call_tool_or_fail(
        ctx_obj,
        "save_history_script",
        {
            "title": resolved_title,
            "body": resolved_body,
            "architecture_id": resolved_arch,
            "countries": list(countries) or None,
            "script_id": script_id,
        },
    )
    _emit(ctx_obj, data, [f"已保存历史文稿 [{data.get('id')}] 《{data.get('title')}》"])


@history_group.command("delete")
@click.argument("script_id")
@click.pass_obj
def history_delete(ctx_obj: CliContext, script_id: str) -> None:
    """删除指定 ID 的历史文稿。"""
    data = _call_tool_or_fail(ctx_obj, "delete_history_script", {"script_id": script_id})
    _emit(ctx_obj, data, [f"已删除历史文稿：{script_id}"])


# ---------------------------------------------------------------------------
# 五、本地 188 份知识库检索
# ---------------------------------------------------------------------------


@cli.group("kb")
def kb_group() -> None:
    """检索与读取本地 188 份留学知识库文档。"""


@kb_group.command("search")
@click.argument("query")
@click.option("--category", "category_id", default="", help="分类过滤：liying_scripts/essay_archive/study_library/consultant_training。")
@click.option("--limit", type=int, default=10, show_default=True)
@click.pass_obj
def kb_search(ctx_obj: CliContext, query: str, category_id: str, limit: int) -> None:
    """按关键词搜索本地知识库。"""
    data = _call_tool_or_fail(ctx_obj, "search_knowledge_base", {"query": query, "category_id": category_id, "limit": limit})
    lines = [f"关键词「{query}」共命中 {data.get('count', 0)} 份文档："]
    for hit in data.get("hits") or []:
        lines.append(f"  - [{hit.get('category_id')}] {hit.get('relative_path')}（匹配分 {hit.get('score')}）")
    _emit(ctx_obj, data, lines)


@kb_group.command("read")
@click.argument("category_id")
@click.argument("relative_path")
@click.option("--max-chars", type=int, default=4000, show_default=True)
@click.pass_obj
def kb_read(ctx_obj: CliContext, category_id: str, relative_path: str, max_chars: int) -> None:
    """读取指定知识库文档正文。"""
    data = _call_tool_or_fail(
        ctx_obj,
        "read_knowledge_document",
        {"category_id": category_id, "relative_path": relative_path, "max_chars": max_chars},
    )
    lines = [
        f"文档: {data.get('name')}（共 {data.get('char_count')} 字，截断={data.get('truncated')}）",
        "",
        str(data.get("excerpt") or ""),
    ]
    _emit(ctx_obj, data, lines)


# ---------------------------------------------------------------------------
# 六、规则进化 Agent 与动态规则库
# ---------------------------------------------------------------------------


@cli.group("rules")
def rules_group() -> None:
    """规则进化 Agent 提炼、审批发布与 1 秒版本回滚。"""


@rules_group.command("overview")
@click.pass_obj
def rules_overview(ctx_obj: CliContext) -> None:
    """查看当前生效版本、L1 全局规则、L2 风格包、禁用词库与待审批提案。"""
    data = _call_tool_or_fail(ctx_obj, "get_writing_rules_overview")
    budget = data.get("budget") or {}
    lines = [
        f"当前版本: v{data.get('active_version')}（更新人: {data.get('updated_by')}）",
        f"L1 预算: {budget.get('l1_count')}/{budget.get('l1_max_count')} 条，{budget.get('l1_chars')}/{budget.get('l1_max_chars')} 字",
        f"待审批提案: {len(data.get('pending_proposals') or [])} 条",
        "\n【L1 全局规则】",
        *[f"  - [{r['id']}] ({'启' if r.get('enabled') else '停'}) {r['text']}" for r in data.get("l1_global_rules") or []],
    ]
    _emit(ctx_obj, data, lines)


@rules_group.command("extract")
@click.option("--comment", "feedback_comment", default="", help="批注/通用写稿意见。")
@click.option("--original-title", default="")
@click.option("--original-body", default="")
@click.option("--revised-body", default="", help="修改后的正文（与原正文做 Diff 反推手法）。")
@click.option("--auto-publish", is_flag=True, help="提炼后立即发布热生效（默认生成待审批提案）。")
@click.option("--note", default="")
@click.option("--mode", type=click.Choice(["auto", "live", "mock"]), default="auto", show_default=True)
@click.pass_obj
def rules_extract(
    ctx_obj: CliContext,
    feedback_comment: str,
    original_title: str,
    original_body: str,
    revised_body: str,
    auto_publish: bool,
    note: str,
    mode: str,
) -> None:
    """触发规则进化 Agent 从意见或改稿对比中抽象结构化规则提案。"""
    state = ctx_obj.session.load()
    eff_title = original_title or (state.current.title if state.current else "")
    eff_body = original_body or (state.current.body if state.current and revised_body else "")
    data = _call_tool_or_fail(
        ctx_obj,
        "manage_writing_rules",
        {
            "action": "extract_and_publish",
            "original_title": eff_title,
            "original_body": eff_body,
            "revised_body": revised_body,
            "feedback_comment": feedback_comment,
            "auto_publish": auto_publish,
            "note": note,
            "mode": mode,
        },
    )
    lines = [
        f"摘要: {data.get('summary')}",
        f"提案 ID: {data.get('proposal_id') or '无'}  |  已发布: {data.get('published')}  |  费用: ¥{data.get('cost_cny', 0)}",
    ]
    _emit(ctx_obj, data, lines)


@rules_group.command("approve")
@click.argument("proposal_id")
@click.option("--note", default="")
@click.pass_obj
def rules_approve(ctx_obj: CliContext, proposal_id: str, note: str) -> None:
    """批准指定提案并热生效。"""
    data = _call_tool_or_fail(ctx_obj, "manage_writing_rules", {"action": "approve_proposal", "proposal_id": proposal_id, "note": note})
    _emit(ctx_obj, data, [f"已批准发布，当前版本：v{data.get('active_version')}"])


@rules_group.command("reject")
@click.argument("proposal_id")
@click.option("--note", default="")
@click.pass_obj
def rules_reject(ctx_obj: CliContext, proposal_id: str, note: str) -> None:
    """驳回指定规则提案。"""
    data = _call_tool_or_fail(ctx_obj, "manage_writing_rules", {"action": "reject_proposal", "proposal_id": proposal_id, "note": note})
    _emit(ctx_obj, data, [f"已驳回提案：{proposal_id}"])


@rules_group.command("rollback")
@click.argument("version", type=int)
@click.pass_obj
def rules_rollback(ctx_obj: CliContext, version: int) -> None:
    """1 秒回滚全局规则到指定历史版本号。"""
    data = _call_tool_or_fail(ctx_obj, "manage_writing_rules", {"action": "rollback", "version": version})
    _emit(ctx_obj, data, [f"已回滚至 v{version}（新版本号 v{data.get('active_version')}）"])


@rules_group.command("toggle")
@click.argument("rule_id")
@click.option("--enable/--disable", "enabled", default=True, show_default=True)
@click.pass_obj
def rules_toggle(ctx_obj: CliContext, rule_id: str, enabled: bool) -> None:
    """启用或停用一条 L1 全局规则。"""
    data = _call_tool_or_fail(ctx_obj, "manage_writing_rules", {"action": "toggle_l1", "rule_id": rule_id, "enabled": enabled})
    _emit(ctx_obj, data, [f"已{'启用' if enabled else '停用'} {rule_id}（当前版本 v{data.get('active_version')}）"])


@rules_group.command("delete")
@click.argument("rule_id")
@click.pass_obj
def rules_delete(ctx_obj: CliContext, rule_id: str) -> None:
    """删除一条 L1 全局规则。"""
    data = _call_tool_or_fail(ctx_obj, "manage_writing_rules", {"action": "delete_l1", "rule_id": rule_id})
    _emit(ctx_obj, data, [f"已删除规则 {rule_id}（当前版本 v{data.get('active_version')}）"])


# ---------------------------------------------------------------------------
# 七、操作审计与成员列表
# ---------------------------------------------------------------------------


@cli.group("audit")
def audit_group() -> None:
    """团队操作审计、人民币费用统计与成员列表。"""


@audit_group.command("logs")
@click.option("--date-from", default="")
@click.option("--date-to", default="")
@click.option("--operator", default="")
@click.option("--limit", type=int, default=20, show_default=True)
@click.pass_obj
def audit_logs(ctx_obj: CliContext, date_from: str, date_to: str, operator: str, limit: int) -> None:
    """查看近期操作记录与费用汇总。"""
    data = _call_tool_or_fail(
        ctx_obj,
        "get_audit_and_members",
        {"view": "audit", "date_from": date_from, "date_to": date_to, "operator": operator, "limit": limit},
    )
    summary = data.get("summary") or {}
    lines = [
        f"今日: {summary.get('today_count', 0)} 次 / ¥{summary.get('today_cost_cny', 0)}  |  本月: {summary.get('month_count', 0)} 次 / ¥{summary.get('month_cost_cny', 0)}",
    ]
    for rec in (data.get("records") or [])[:limit]:
        lines.append(f"  - {rec.get('timestamp', '')[:19]} | {rec.get('operator_name')} | {rec.get('action_label')} | {rec.get('title')} | ¥{rec.get('cost_cny', 0)}")
    _emit(ctx_obj, data, lines)


@audit_group.command("members")
@click.pass_obj
def audit_members(ctx_obj: CliContext) -> None:
    """查看网站成员账号列表。"""
    data = _call_tool_or_fail(ctx_obj, "get_audit_and_members", {"view": "members"})
    lines = [f"共 {data.get('count', 0)} 个成员账号："]
    for m in data.get("members") or []:
        lines.append(f"  - {m.get('username')}（{m.get('display_name')}）| 角色: {m.get('role')} | 状态: {'启用' if m.get('enabled') else '停用'}")
    _emit(ctx_obj, data, lines)


# ---------------------------------------------------------------------------
# 八、有状态会话与 Undo / Redo（CLI-Anything 特色）
# ---------------------------------------------------------------------------


@cli.group("session")
def session_group() -> None:
    """查看当前编辑会话、切换默认风格、改稿撤销（undo）与重做（redo）。"""


@session_group.command("status")
@click.pass_obj
def session_status(ctx_obj: CliContext) -> None:
    """查看当前会话文稿与 Undo/Redo 栈深度。"""
    state = ctx_obj.session.load()
    payload = {
        "has_draft": state.current is not None,
        "current_title": state.current.title if state.current else "",
        "current_history_id": state.current.history_id if state.current else "",
        "active_style": state.active_style,
        "last_batch_job_id": state.last_batch_job_id,
        "undo_depth": len(state.undo_stack),
        "redo_depth": len(state.redo_stack),
    }
    lines = [
        f"当前文稿: {payload['current_title'] or '无'}（历史ID: {payload['current_history_id'] or '无'}）",
        f"默认语气: {payload['active_style']}  |  可撤销: {payload['undo_depth']} 步  |  可重做: {payload['redo_depth']} 步",
    ]
    _emit(ctx_obj, payload, lines)


@session_group.command("show")
@click.pass_obj
def session_show(ctx_obj: CliContext) -> None:
    """输出当前会话中的完整标题与正文。"""
    state = ctx_obj.session.load()
    if state.current is None:
        _fail(ctx_obj, "当前会话尚无文稿。")
    data = asdict(state.current)
    _emit(ctx_obj, data, [f"标题: {data['title']}\n", data["body"]])


@session_group.command("undo")
@click.pass_obj
def session_undo(ctx_obj: CliContext) -> None:
    """撤销上一步改稿/换稿，恢复上一版文稿。"""
    ok, state = ctx_obj.session.undo()
    if not ok or state.current is None:
        _fail(ctx_obj, "没有可撤销的历史版本。")
    payload = {"ok": True, "current": asdict(state.current), "undo_depth": len(state.undo_stack), "redo_depth": len(state.redo_stack)}
    _emit(ctx_obj, payload, [f"已撤销，恢复至：《{state.current.title}》（剩余可撤销 {len(state.undo_stack)} 步）"])


@session_group.command("redo")
@click.pass_obj
def session_redo(ctx_obj: CliContext) -> None:
    """重做刚才撤销的文稿版本。"""
    ok, state = ctx_obj.session.redo()
    if not ok or state.current is None:
        _fail(ctx_obj, "没有可重做的版本。")
    payload = {"ok": True, "current": asdict(state.current), "undo_depth": len(state.undo_stack), "redo_depth": len(state.redo_stack)}
    _emit(ctx_obj, payload, [f"已重做，恢复至：《{state.current.title}》（剩余可重做 {len(state.redo_stack)} 步）"])


@session_group.command("style")
@click.argument("style_profile_id")
@click.pass_obj
def session_style(ctx_obj: CliContext, style_profile_id: str) -> None:
    """设置会话默认语气风格（standard_balanced / sharp_debunker / warm_advisor）。"""
    state = ctx_obj.session.load()
    state.active_style = style_profile_id.strip()
    ctx_obj.session.save(state)
    _emit(ctx_obj, {"ok": True, "active_style": state.active_style}, [f"已切换会话默认风格为：{state.active_style}"])


@session_group.command("clear")
@click.pass_obj
def session_clear(ctx_obj: CliContext) -> None:
    """清空当前本地会话状态与撤销栈。"""
    ctx_obj.session.clear()
    _emit(ctx_obj, {"ok": True, "cleared": True}, ["已清空本地会话状态。"])


if __name__ == "__main__":
    cli()
