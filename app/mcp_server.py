"""全功能标准 MCP Server（Streamable HTTP）：供企业微信 AI 员工及各类 MCP 客户端以管理员身份直接调用全站能力。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote
from uuid import uuid4

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app.account_store import AccountStore
from app.assets_loader import ArchitectureId, KnowledgeBase
from app.audit_store import (
    ActorContext,
    AuditAction,
    AuditStore,
    extract_api_key_from_headers,
    verify_mcp_api_key,
)
from app.history_store import HistoryStore, StoredOfficialFinding, StoredParagraph, StoredScriptRecord
from app.hot_news import HotNewsContext, HotNewsStore
from app.kb_repository import LocalKBRepository
from app.mcp_guard import McpCostGuard, McpGuardBlockedError, is_mcp_enabled
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.critic import evaluate_script
from app.pipeline.critic_models import ScriptDraftInput
from app.pipeline.models import TopicRequest
from app.pipeline.rule_agent import RuleEvolutionAgent, compute_script_diff_hunks
from app.rule_store import DynamicRuleStore, RuleProposal, RuleProposalStore, ScriptAnnotation, compute_budget_summary

_MCP_ACTOR: ContextVar[ActorContext] = ContextVar(
    "_mcp_actor",
    default=ActorContext(
        team_id=":service", account_id="mcp-service",
        role="admin",
        is_admin=True,
        client_ip="127.0.0.1",
        operator_name="AI员工(MCP)",
        username="mcp-admin",
        authenticated_member=True,
    ),
)

_VALID_ARCHITECTURES = frozenset({
    "evolution_blocks",
    "detective_flashback",
    "ideal_model_plus_friction",
    "onion_four_layers",
    "multi_entity_comparison",
})


def _current_mcp_actor() -> ActorContext:
    return _MCP_ACTOR.get()


def _header_dict(scope: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_k, raw_v in scope.get("headers") or []:
        out[raw_k.decode("latin1").lower()] = raw_v.decode("latin1")
    return out


class McpAuthASGIApp:
    """ASGI 鉴权包装器：校验 MCP_API_KEY 并把调用者身份注入当前请求的 ContextVar。"""

    def __init__(self, inner_app: Any) -> None:
        self._inner = inner_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._inner(scope, receive, send)
            return

        if not is_mcp_enabled():
            body = json.dumps(
                {"detail": "MCP 服务已被管理员临时关闭（MCP_ENABLED=false）"},
                ensure_ascii=False,
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 503,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        headers = _header_dict(scope)
        token = extract_api_key_from_headers(headers)
        if not verify_mcp_api_key(token):
            body = json.dumps(
                {
                    "detail": "MCP 鉴权失败：请在请求头携带有效的 Authorization: Bearer <MCP_API_KEY> 或 X-API-Key",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        client = scope.get("client")
        peer_ip = str(client[0]) if client else "127.0.0.1"
        forwarded_ip = headers.get("x-real-client-ip") or headers.get("x-forwarded-for", "").rsplit(",", 1)[-1]
        client_ip = (forwarded_ip.strip() or peer_ip).removeprefix("::ffff:")
        operator_name = unquote(headers.get("x-operator-name", "")).strip()[:32] or "AI员工(MCP)"

        actor = ActorContext(
            team_id=":service", account_id="mcp-service",
            role="admin",
            is_admin=True,
            client_ip=client_ip,
            operator_name=operator_name,
            username="mcp-admin",
            authenticated_member=True,
        )
        ctx_token = _MCP_ACTOR.set(actor)
        try:
            await self._inner(scope, receive, send)
        finally:
            _MCP_ACTOR.reset(ctx_token)


def build_mcp_server(
    *,
    kb: KnowledgeBase,
    repo: LocalKBRepository,
    rule_store: DynamicRuleStore,
    proposal_store: RuleProposalStore,
    hot_news_store: HotNewsStore,
    audit: AuditStore,
    accounts: AccountStore,
    history_path: Path | None,
    guard: McpCostGuard,
    make_engine: Callable[..., Any],
    resolve_mode: Callable[[str], str],
    resolve_provider_name: Callable[[], str],
    resolve_active_model: Callable[[str], str],
    revise_script_fn: Callable[..., tuple[str, str, str | None, dict[str, Any]]],
    start_batch_fn: Callable[..., dict[str, Any]],
    poll_batch_fn: Callable[[str], dict[str, Any]],
    body_to_paragraphs: Callable[[str], list[StoredParagraph]],
    findings_from_research: Callable[[Any, str], list[StoredOfficialFinding]],
    log_action: Callable[..., None],
) -> tuple[MCPServer, McpAuthASGIApp]:
    """构建挂载到主服务的全功能管理员 MCP Server。"""

    arch_names = {a.id: a.name for a in kb.xiaolin.architectures}

    mcp = MCPServer(
        name="link-study-abroad-studio",
        title="Link AI 留学文稿创作平台 MCP",
        instructions=(
            "这是 Link AI 留学口播文稿创作平台的管理员级 MCP 服务（内置防死循环护栏：每日预算与次数封顶、并发限制、5分钟同题防重）。"
            "若任意工具返回 blocked=true 或 deduplicated=true，请直接把提示反馈给用户，严禁继续循环重试！"
            "企微群里收到写稿指令时：如需结合今日新闻先调 get_today_hot_news，再调 generate_script（传入 hot_news_id）；"
            "如需一次生成多个架构版本，优先调 start_batch_scripts（秒回 job_id）再用 get_batch_scripts_status 轮询；"
            "如需修改已有稿件调 revise_script；查询资料调 search_knowledge_base / read_knowledge_document。"
        ),
        version="2.4.0",
    )

    def _blocked_payload(exc: McpGuardBlockedError) -> dict[str, Any]:
        return {
            "blocked": True,
            "code": exc.code,
            "message": exc.message,
            "guard_status": exc.details,
        }

    @mcp.tool(description="查看 MCP 防死循环护栏当前状态（今日已花金额/预算上限、今日调用次数/上限、当前并发/上限、5分钟防重窗口）。免费只读。")
    def get_mcp_guard_status() -> dict[str, Any]:
        return guard.get_status()

    def _error_payload(message: str, *, code: str = "INVALID_ARGUMENT") -> dict[str, Any]:
        return {"ok": False, "code": code, "error": message}

    def _resolve_hot_news_context(hot_news_id: str) -> tuple[HotNewsContext | None, str | None]:
        nid = (hot_news_id or "").strip()
        if not nid:
            return None, None
        feed = hot_news_store.get_today_feed(auto_fetch=False)
        match = next((item for item in feed.items if item.id == nid), None)
        if match is None:
            return None, f"找不到今日热点新闻 ID：{nid}，请先调用 get_today_hot_news 获取最新热点列表。"
        return HotNewsContext(
            news_id=match.id,
            platform=match.platform,
            platform_label=match.platform_label,
            category=match.category,
            date=match.date,
            headline=match.headline,
            source=match.source,
            summary=match.summary,
            bridge_angle=match.bridge_angle,
        ), None

    @mcp.tool(description="查询平台基础目录：5套小Lin文稿架构、9个留学国家与61所院校、3套语气风格包、当前动态规则版本与主力写稿模型。")
    def get_platform_catalog() -> dict[str, Any]:
        active_rules = rule_store.load()
        provider_name = resolve_provider_name()
        return {
            "active_model": resolve_active_model(provider_name),
            "rules_version": active_rules.active_version,
            "architectures": [
                {"id": a.id, "name": a.name, "best_for": a.best_for_study_abroad, "stages": a.stages}
                for a in kb.xiaolin.architectures
            ],
            "style_profiles": [
                {"id": p.id, "name": p.name, "description": p.description}
                for p in active_rules.l2_style_profiles
            ],
            "countries": [
                {
                    "code": c.country_code,
                    "name": c.name_zh,
                    "schools": [{"id": u.school_id, "name": u.name_zh} for u in c.universities],
                }
                for c in kb.facts.countries
            ],
        }

    @mcp.tool(description="获取今日缓存的全平台热门借势新闻（覆盖小红书/抖音/微博/今日头条/知乎/快手热榜及全网权威热闻，不限领域）。category 可选 all 或任意题材，platform 可选 all/xiaohongshu/douyin/weibo/toutiao/zhihu/kuaishou/web_news。")
    async def get_today_hot_news(
        category: str = "all",
        platform: str = "all",
        auto_fetch: bool = True,
    ) -> dict[str, Any]:
        feed = await asyncio.to_thread(hot_news_store.get_today_feed, auto_fetch=auto_fetch)
        items = list(feed.items)
        if category and category != "all":
            items = [it for it in items if it.category == category or it.category_label == category]
        if platform and platform != "all":
            items = [it for it in items if it.platform == platform or it.platform_label == platform]
        return {
            "date": feed.date,
            "updated_at": feed.updated_at,
            "cached": feed.cached,
            "source_mode": feed.source_mode,
            "cost_cny": feed.cost_cny,
            "notice": feed.notice,
            "platforms_fetched": feed.platforms_fetched,
            "count": len(items),
            "items": [it.model_dump() for it in items],
        }

    @mcp.tool(description="强制重新联网抓取今日最新财经/AI科技/留学政策热闻并更新全团队缓存。")
    async def refresh_today_hot_news() -> dict[str, Any]:
        def _run() -> dict[str, Any]:
            try:
                guard.acquire(call_units=1)
            except McpGuardBlockedError as exc:
                return _blocked_payload(exc)
            cost_cny = 0.0
            succeeded = False
            try:
                feed = hot_news_store.refresh_today_feed()
                cost_cny = float(feed.cost_cny or 0.0)
                succeeded = True
                return feed.model_dump()
            finally:
                guard.release(call_units=1, cost_cny=cost_cny, succeeded=succeeded, refund_call_if_zero_cost=True)

        return await asyncio.to_thread(_run)

    @mcp.tool(description="一键生成单篇完整小Lin说风格留学口播终稿（约35~60秒）。内置5分钟同题防重与每日预算/并发护栏；支持传 hot_news_id 按3-1-6热点借势节奏成稿，默认自动存入历史库。")
    async def generate_script(
        topic: str,
        architecture_id: ArchitectureId = "onion_four_layers",
        target_countries: list[str] | None = None,
        target_schools: list[str] | None = None,
        target_audience: str = "留学申请学生及家长",
        style_profile_id: str = "standard_balanced",
        hot_news_id: str = "",
        save_to_history: bool = True,
        mode: Literal["auto", "live", "mock"] = "auto",
    ) -> dict[str, Any]:
        actor = _current_mcp_actor()

        def _run() -> dict[str, Any]:
            clean_topic = topic.strip()
            if len(clean_topic) < 2:
                return _error_payload("topic 不能为空且至少需要 2 个字符。")
            hot_ctx, hot_err = _resolve_hot_news_context(hot_news_id)
            if hot_err:
                return _error_payload(hot_err, code="HOT_NEWS_NOT_FOUND")
            dedup_key = guard.make_dedup_key(
                "generate_script",
                {
                    "topic": clean_topic.casefold(),
                    "architecture_id": architecture_id,
                    "countries": sorted(target_countries or []),
                    "schools": sorted(target_schools or []),
                    "style": style_profile_id,
                    "hot_news_id": hot_news_id.strip(),
                },
            )
            try:
                cached_or_running = guard.acquire(call_units=1, dedup_key=dedup_key)
            except McpGuardBlockedError as exc:
                return _blocked_payload(exc)
            if cached_or_running is not None:
                return cached_or_running

            started = time.perf_counter()
            tracker = UsageTracker()
            succeeded = False
            output_payload: dict[str, Any] | None = None
            try:
                resolved_mode = resolve_mode(mode)
                active_rules = rule_store.load()
                countries = list(target_countries or [])
                if hot_ctx is not None and not countries:
                    feed = hot_news_store.get_today_feed(auto_fetch=False)
                    matched_news = next((it for it in feed.items if it.id == hot_ctx.news_id), None)
                    if matched_news:
                        countries = list(matched_news.target_countries)
                engine = make_engine(
                    kb,
                    resolved_mode,
                    repo,
                    usage_tracker=tracker,
                    rule_bundle=active_rules,
                    style_profile_id=style_profile_id,
                    operator_key=f"member:{actor.username}",
                )
                req = TopicRequest(
                    topic=topic.strip(),
                    target_countries=countries,
                    target_schools=list(target_schools or []),
                    target_audience=target_audience.strip() or "留学申请学生及家长",
                    preferred_architecture=architecture_id,
                    style_profile_id=style_profile_id,
                    hot_news_context=hot_ctx,
                )
                result = engine.run_direct(req)
                title = result.final_draft.title.strip() or topic.strip()
                body = result.final_draft.body.strip()
                findings = findings_from_research(result.research, resolved_mode)
                usage = tracker.summary().model_dump()
                provider_name = resolve_provider_name()
                active_model = resolve_active_model(provider_name) if resolved_mode == "live" else "mock"

                history_id = ""
                if save_to_history:
                    record = StoredScriptRecord(
                        id=f"mcp_{uuid4().hex[:10]}",
                        title=title,
                        topic=topic.strip(),
                        country=(result.research.country_codes[0] if result.research.country_codes else (countries[0] if countries else "")),
                        countries=result.research.country_codes or countries,
                        schools=result.research.school_ids or list(target_schools or []),
                        audience=target_audience.strip() or "留学申请学生及家长",
                        architectureId=result.router.architecture_id,
                        paragraphs=body_to_paragraphs(body),
                        officialFindings=findings,
                        criticScore=result.critic_report.overall_score,
                        criticPassed=result.critic_report.passed,
                        modeUsed=resolved_mode,
                        costCny=usage.get("cost_cny"),
                    )
                    saved = HistoryStore(history_path).upsert_script(record)
                    history_id = saved.id

                log_action(
                    actor,
                    "generate_script",
                    started,
                    title=title,
                    topic=topic.strip(),
                    script_body=body,
                    architecture_id=result.router.architecture_id,
                    usage=usage,
                )
                output_payload = {
                    "title": title,
                    "body": body,
                    "word_count": len("".join(body.split())),
                    "title_chars": len("".join(title.split())),
                    "architecture_id": result.router.architecture_id,
                    "architecture_name": result.router.architecture_name,
                    "active_model": active_model,
                    "mode_used": resolved_mode,
                    "critic_score": result.critic_report.overall_score,
                    "critic_passed": result.critic_report.passed,
                    "veto_count": result.critic_report.veto_count,
                    "violations": [v.message for v in result.critic_report.violations],
                    "cost_cny": usage.get("cost_cny", 0.0),
                    "elapsed_seconds": round(time.perf_counter() - started, 1),
                    "history_id": history_id,
                    "hot_news_used": hot_ctx.headline if hot_ctx else "",
                    "official_findings": [f.model_dump() for f in findings[:6]],
                }
                succeeded = True
                return output_payload
            finally:
                guard.release(
                    call_units=1,
                    cost_cny=float(tracker.summary().cost_cny),
                    dedup_key=dedup_key,
                    result=output_payload,
                    succeeded=succeeded,
                    refund_call_if_zero_cost=True,
                )

        return await asyncio.to_thread(_run)

    @mcp.tool(description="异步发起多架构并行写稿任务（推荐企微防超时使用！内置5分钟同题防重与每日预算/并发护栏），立即返回 job_id，随后用 get_batch_scripts_status 查询结果。")
    async def start_batch_scripts(
        topic: str,
        architecture_ids: list[ArchitectureId],
        target_countries: list[str] | None = None,
        target_schools: list[str] | None = None,
        target_audience: str = "留学申请学生及家长",
        style_profile_id: str = "standard_balanced",
        hot_news_id: str = "",
        mode: Literal["auto", "live", "mock"] = "auto",
    ) -> dict[str, Any]:
        actor = _current_mcp_actor()

        def _run() -> dict[str, Any]:
            clean_topic = topic.strip()
            if len(clean_topic) < 2:
                return _error_payload("topic 不能为空且至少需要 2 个字符。")
            unique_archs = list(dict.fromkeys(architecture_ids or []))
            if not unique_archs:
                return _error_payload("architecture_ids 不能为空，请至少选择 1 套文稿架构。")
            hot_ctx, hot_err = _resolve_hot_news_context(hot_news_id)
            if hot_err:
                return _error_payload(hot_err, code="HOT_NEWS_NOT_FOUND")
            units = max(1, len(unique_archs))
            dedup_key = guard.make_dedup_key(
                "start_batch_scripts",
                {
                    "topic": clean_topic.casefold(),
                    "archs": sorted(unique_archs),
                    "countries": sorted(target_countries or []),
                    "schools": sorted(target_schools or []),
                    "style": style_profile_id,
                    "hot_news_id": hot_news_id.strip(),
                },
            )
            try:
                cached_or_running = guard.acquire(call_units=units, dedup_key=dedup_key)
            except McpGuardBlockedError as exc:
                return _blocked_payload(exc)
            if cached_or_running is not None:
                existing_job_id = str(cached_or_running.get("job_id") or "")
                if existing_job_id:
                    try:
                        live_state = dict(poll_batch_fn(existing_job_id))
                        live_state["deduplicated"] = True
                        live_state["dedup_notice"] = "命中 5 分钟内同题防重，已复用现有批量任务（未重复扣费）。"
                        return live_state
                    except Exception:
                        pass
                return cached_or_running

            def _on_batch_done(final_state: dict[str, Any]) -> None:
                total_cost = float(final_state.get("total_cost_cny") or 0.0)
                any_done = any(it.get("status") == "done" for it in (final_state.get("items") or []))
                guard.release(
                    call_units=units,
                    cost_cny=total_cost,
                    dedup_key=dedup_key,
                    result=final_state,
                    succeeded=any_done,
                    refund_call_if_zero_cost=True,
                )

            try:
                job_dict = start_batch_fn(
                    actor=actor,
                    topic=topic.strip(),
                    architecture_ids=unique_archs,
                    target_countries=list(target_countries or []),
                    target_schools=list(target_schools or []),
                    target_audience=target_audience.strip() or "留学申请学生及家长",
                    style_profile_id=style_profile_id,
                    hot_news_context=hot_ctx,
                    mode=mode,
                    on_complete=_on_batch_done,
                )
                guard.attach_batch_job_id(dedup_key, str(job_dict.get("job_id") or ""))
                return job_dict
            except Exception:
                guard.release(call_units=units, cost_cny=0.0, dedup_key=dedup_key, succeeded=False, refund_call_if_zero_cost=True)
                raise

        return await asyncio.to_thread(_run)

    @mcp.tool(description="查询多架构批量写稿任务（job_id）的实时进度与已生成的全部文稿内容。")
    def get_batch_scripts_status(job_id: str) -> dict[str, Any]:
        try:
            return poll_batch_fn(job_id)
        except ValueError as exc:
            return _error_payload(str(exc), code="JOB_NOT_FOUND")

    @mcp.tool(description="按修改意见精修口播稿：支持独立修改标题（保留正文）、独立修改正文、或同时修改标题与正文。受每日预算/并发护栏保护，返回严格分离的 title 与 body、字数、评分与费用。")
    async def revise_script(
        title: str,
        body: str,
        instruction: str,
        style_profile_id: str = "standard_balanced",
        mode: Literal["auto", "live", "mock"] = "auto",
    ) -> dict[str, Any]:
        actor = _current_mcp_actor()

        def _run() -> dict[str, Any]:
            if not body.strip():
                return _error_payload("body（原正文）不能为空。")
            if not instruction.strip():
                return _error_payload("instruction（修改意见）不能为空。")
            try:
                guard.acquire(call_units=1)
            except McpGuardBlockedError as exc:
                return _blocked_payload(exc)
            started = time.perf_counter()
            cost_cny = 0.0
            succeeded = False
            try:
                resolved_mode = resolve_mode(mode)
                active_rules = rule_store.load()
                new_title, new_body, conv_id, usage = revise_script_fn(
                    title=title,
                    body=body,
                    instruction=instruction,
                    style_profile_id=style_profile_id,
                    mode=resolved_mode,
                    rule_bundle=active_rules,
                    operator_key=f"member:{actor.username}",
                )
                cost_cny = float(usage.get("cost_cny") or 0.0)
                report = evaluate_script(
                    ScriptDraftInput(title=new_title, body=new_body),
                    kb=kb,
                    rule_bundle=active_rules,
                )
                log_action(
                    actor,
                    "revise_script",
                    started,
                    title=new_title,
                    script_body=new_body,
                    usage=usage,
                    detail=instruction.strip()[:120],
                )
                succeeded = True
                return {
                    "title": new_title,
                    "title_chars": len("".join(new_title.split())),
                    "body": new_body,
                    "word_count": len("".join(new_body.split())),
                    "critic_score": report.overall_score,
                    "critic_passed": report.passed,
                    "violations": [v.message for v in report.violations],
                    "cost_cny": cost_cny,
                    "conversation_id": conv_id,
                }
            finally:
                guard.release(call_units=1, cost_cny=cost_cny, succeeded=succeeded, refund_call_if_zero_cost=True)

        return await asyncio.to_thread(_run)

    @mcp.tool(description="查询网站历史文稿库，支持按关键词筛选标题或正文，按最近更新时间倒序返回。")
    def list_history_scripts(keyword: str = "", limit: int = 20) -> dict[str, Any]:
        scripts = HistoryStore(history_path).list_scripts()
        kw = keyword.strip().casefold()
        if kw:
            scripts = [
                s for s in scripts
                if kw in s.title.casefold()
                or kw in s.topic.casefold()
                or any(kw in p.text.casefold() for p in s.paragraphs)
            ]
        capped = scripts[: max(1, min(limit, 100))]
        return {
            "total": len(scripts),
            "items": [
                {
                    "id": s.id,
                    "title": s.title,
                    "topic": s.topic,
                    "architecture_id": s.architectureId,
                    "architecture_name": arch_names.get(s.architectureId, s.architectureId),
                    "countries": s.countries,
                    "critic_score": s.criticScore,
                    "cost_cny": s.costCny,
                    "updated_at": s.updatedAt,
                }
                for s in capped
            ],
        }

    @mcp.tool(description="按 script_id 读取某篇历史文稿的完整标题、正文与官网核验记录。")
    def get_history_script(script_id: str) -> dict[str, Any]:
        scripts = HistoryStore(history_path).list_scripts()
        match = next((s for s in scripts if s.id == script_id), None)
        if match is None:
            return _error_payload(f"找不到历史文稿：{script_id}", code="NOT_FOUND")
        body = "\n\n".join(p.text.strip() for p in match.paragraphs if p.text.strip())
        return {
            "id": match.id,
            "title": match.title,
            "topic": match.topic,
            "body": body,
            "architecture_id": match.architectureId,
            "countries": match.countries,
            "schools": match.schools,
            "critic_score": match.criticScore,
            "cost_cny": match.costCny,
            "updated_at": match.updatedAt,
            "official_findings": [f.model_dump() for f in match.officialFindings],
        }

    @mcp.tool(description="将一篇文稿保存或更新到网站历史文稿库，网页端同事可立即查看与导出 Word。")
    def save_history_script(
        title: str,
        body: str,
        architecture_id: ArchitectureId = "onion_four_layers",
        topic: str = "",
        countries: list[str] | None = None,
        schools: list[str] | None = None,
        script_id: str = "",
    ) -> dict[str, Any]:
        if not title.strip() or not body.strip():
            return _error_payload("title 和 body 均不能为空。")
        actor = _current_mcp_actor()
        started = time.perf_counter()
        active_rules = rule_store.load()
        report = evaluate_script(
            ScriptDraftInput(title=title, body=body),
            kb=kb,
            rule_bundle=active_rules,
        )
        c_list = list(countries or [])
        record = StoredScriptRecord(
            id=script_id.strip() or f"mcp_{uuid4().hex[:10]}",
            title=title.strip(),
            topic=topic.strip() or title.strip(),
            country=c_list[0] if c_list else "",
            countries=c_list,
            schools=list(schools or []),
            architectureId=architecture_id,
            paragraphs=body_to_paragraphs(body),
            criticScore=report.overall_score,
            criticPassed=report.passed,
        )
        saved = HistoryStore(history_path).upsert_script(record)
        log_action(actor, "save_script", started, title=saved.title, topic=saved.topic,
                   script_body=body, architecture_id=saved.architectureId)
        return {"saved": True, "id": saved.id, "title": saved.title, "updated_at": saved.updatedAt}

    @mcp.tool(description="删除指定 script_id 的历史文稿（管理员权限）。")
    def delete_history_script(script_id: str) -> dict[str, Any]:
        actor = _current_mcp_actor()
        started = time.perf_counter()
        deleted = HistoryStore(history_path).delete_script(script_id)
        if not deleted:
            return _error_payload(f"找不到要删除的历史文稿：{script_id}", code="NOT_FOUND")
        log_action(actor, "delete_script", started, title=script_id)
        return {"deleted": True, "id": script_id}

    @mcp.tool(description="检索本地 188 份留学知识库文档（覆盖历史稿件事实、文书存档、留学资料库、顾问培训）。category_id 可选留空或 liying_scripts/essay_archive/study_library/consultant_training。")
    def search_knowledge_base(
        query: str,
        category_id: str = "",
        limit: int = 10,
    ) -> dict[str, Any]:
        cat = category_id.strip() or None
        try:
            hits = repo.search_documents(query.strip(), category_id=cat, limit=max(1, min(limit, 30)))
        except ValueError as exc:
            return _error_payload(str(exc))
        return {
            "query": query,
            "count": len(hits),
            "hits": [h.model_dump() for h in hits],
        }

    @mcp.tool(description="读取本地知识库中指定文档的正文内容。")
    def read_knowledge_document(
        category_id: str,
        relative_path: str,
        max_chars: int = 4000,
    ) -> dict[str, Any]:
        try:
            preview = repo.read_document_preview(category_id, relative_path, max_chars=max(200, min(max_chars, 12000)))
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            return _error_payload(f"读取知识库文档失败：{exc}", code="KB_READ_FAILED")
        return preview.model_dump()

    @mcp.tool(description="查看当前写稿规则库总览：生效版本、全局规则(L1)、语气风格包(L2)、禁用词库、预算余量、历史版本与待审批提案。")
    def get_writing_rules_overview() -> dict[str, Any]:
        bundle = rule_store.load()
        proposals = proposal_store.list()
        return {
            "active_version": bundle.active_version,
            "updated_at": bundle.updated_at,
            "updated_by": bundle.updated_by,
            "budget": compute_budget_summary(bundle),
            "l1_global_rules": [r.model_dump() for r in bundle.l1_global_rules],
            "l2_style_profiles": [
                {"id": p.id, "name": p.name, "description": p.description, "rules": [r.model_dump() for r in p.rules]}
                for p in bundle.l2_style_profiles
            ],
            "ban_word_lists": bundle.ban_word_lists.model_dump(),
            "versions": [
                {"version": v.version, "created_at": v.created_at, "operator_name": v.operator_name, "summary": v.summary}
                for v in reversed(bundle.version_history[-10:])
            ],
            "pending_proposals": [
                {
                    "proposal_id": p.proposal_id,
                    "proposer_name": p.proposer_name,
                    "summary": p.summary,
                    "created_at": p.created_at,
                }
                for p in proposals if p.status == "pending_approval"
            ],
        }

    @mcp.tool(description=(
        "管理员写稿规则全功能操作。action 支持："
        "extract_and_publish（根据改稿意见/批注自动抽象并发布或提交提案）、"
        "approve_proposal（批准指定 proposal_id 立即热生效）、"
        "reject_proposal（驳回 proposal_id）、"
        "rollback（回滚至指定 version）、"
        "toggle_l1（启停 rule_id）、"
        "delete_l1（删除 rule_id）。"
    ))
    async def manage_writing_rules(
        action: Literal[
            "extract_and_publish",
            "approve_proposal",
            "reject_proposal",
            "rollback",
            "toggle_l1",
            "delete_l1",
        ],
        proposal_id: str = "",
        version: int = 0,
        rule_id: str = "",
        enabled: bool = True,
        note: str = "",
        original_title: str = "",
        original_body: str = "",
        revised_body: str = "",
        feedback_comment: str = "",
        auto_publish: bool = False,
        mode: Literal["auto", "live", "mock"] = "auto",
    ) -> dict[str, Any]:
        actor = _current_mcp_actor()

        def _run() -> dict[str, Any]:
            started = time.perf_counter()
            if action == "approve_proposal":
                prop = proposal_store.get(proposal_id)
                if prop is None:
                    return _error_payload(f"找不到提案：{proposal_id}", code="NOT_FOUND")
                if prop.status != "pending_approval":
                    return _error_payload(f"提案当前状态为 {prop.status}，无法重复审批")
                try:
                    updated = rule_store.apply_and_publish(
                        prop.operations,
                        operator_name=actor.operator_name,
                        summary=prop.summary or "MCP 管理员批准发布规则",
                    )
                except (ValueError, KeyError) as exc:
                    return _error_payload(f"发布规则失败：{exc}")
                proposal_store.update_status(proposal_id, "approved", reviewed_by=actor.operator_name, review_note=note or "MCP 批准发布")
                log_action(actor, "publish_rule", started, title=prop.summary or f"批准规则提案 {proposal_id}", detail=f"v{updated.active_version}")
                return {"ok": True, "active_version": updated.active_version, "budget": compute_budget_summary(updated)}

            if action == "reject_proposal":
                prop = proposal_store.update_status(proposal_id, "rejected", reviewed_by=actor.operator_name, review_note=note or "MCP 驳回")
                if prop is None:
                    return _error_payload(f"找不到提案：{proposal_id}", code="NOT_FOUND")
                return {"ok": True, "proposal_id": proposal_id, "status": "rejected"}

            if action == "rollback":
                if version <= 0:
                    return _error_payload("请提供要回滚的目标版本号 version（例如 1 或 2）")
                try:
                    restored = rule_store.rollback(version, operator_name=actor.operator_name)
                except (ValueError, KeyError) as exc:
                    return _error_payload(str(exc), code="NOT_FOUND")
                log_action(actor, "rollback_rule", started, title=f"MCP 回滚规则至 v{version}", detail=f"新版本 v{restored.active_version}")
                return {"ok": True, "active_version": restored.active_version, "rolled_back_to": version}

            if action == "toggle_l1":
                if not rule_id.strip():
                    return _error_payload("请提供要启停的全局规则 ID（rule_id）")
                try:
                    updated = rule_store.toggle_l1_rule(rule_id.strip(), enabled, operator_name=actor.operator_name)
                except (ValueError, KeyError) as exc:
                    return _error_payload(str(exc), code="NOT_FOUND")
                log_action(actor, "publish_rule", started, title=f"MCP {'启用' if enabled else '停用'}规则 {rule_id}", detail=f"v{updated.active_version}")
                return {"ok": True, "active_version": updated.active_version, "rule_id": rule_id.strip(), "enabled": enabled}

            if action == "delete_l1":
                rid = rule_id.strip()
                if not rid:
                    return _error_payload("请提供要删除的全局规则 ID（rule_id）")
                if not any(r.id == rid for r in rule_store.load().l1_global_rules):
                    return _error_payload(f"找不到全局规则：{rid}", code="NOT_FOUND")
                updated = rule_store.delete_l1_rule(rid, operator_name=actor.operator_name)
                log_action(actor, "publish_rule", started, title=f"MCP 删除规则 {rid}", detail=f"v{updated.active_version}")
                return {"ok": True, "active_version": updated.active_version, "deleted_rule_id": rid}

            # extract_and_publish（调用大模型提炼规则，受护栏保护）
            use_direct = bool(revised_body.strip())
            if use_direct and not original_body.strip():
                return _error_payload("使用改稿对比模式（revised_body）时，必须同时提供 original_body（原稿正文）。")
            if not use_direct and not feedback_comment.strip():
                return _error_payload("请提供 feedback_comment（批注/意见）或 revised_body（修改后正文）。")
            effective_original_body = (
                original_body.strip()
                if original_body.strip()
                else f"（运营直接提出的通用写稿要求：{feedback_comment.strip()}）"
            )
            annotations = (
                [ScriptAnnotation(target_scope="body", selected_text="", comment=feedback_comment.strip(), author_name=actor.operator_name)]
                if (not use_direct and feedback_comment.strip()) else []
            )
            try:
                guard.acquire(call_units=1)
            except McpGuardBlockedError as exc:
                return _blocked_payload(exc)
            tracker = UsageTracker()
            extract_succeeded = False
            try:
                agent = RuleEvolutionAgent(usage_tracker=tracker)
                resolved_mode = resolve_mode(mode)
                extraction = agent.extract(
                    source_mode="direct_edit" if use_direct else "annotations",
                    topic=original_title.strip() or "通用写稿规则提炼",
                    original_title=original_title.strip(),
                    original_body=effective_original_body,
                    bundle=rule_store.load(),
                    annotations=annotations,
                    revised_title=original_title.strip(),
                    revised_body=revised_body,
                    user_note=note,
                    operator_key=f"member:{actor.username}",
                    local_kb_repo=repo,
                    mode=resolved_mode,  # type: ignore[arg-type]
                )
                usage = tracker.summary().model_dump()
                log_action(actor, "extract_rule", started, title=extraction.summary or "MCP 提炼规则", usage=usage)
                extract_succeeded = True
            finally:
                guard.release(
                    call_units=1,
                    cost_cny=float(tracker.summary().cost_cny),
                    succeeded=extract_succeeded,
                    refund_call_if_zero_cost=True,
                )

            if not extraction.operations:
                return {"ok": True, "summary": extraction.summary, "operations": [], "published": False, "cost_cny": usage.get("cost_cny", 0.0)}

            proposal = RuleProposal(
                status="approved" if auto_publish else "pending_approval",
                source_mode="direct_edit" if use_direct else "annotations",
                proposer_name=actor.operator_name,
                proposer_username=actor.username,
                proposer_key=f"member:{actor.username}",
                source_topic=original_title.strip(),
                original_title=original_title.strip(),
                original_body=effective_original_body,
                annotations=annotations,
                revised_title=original_title.strip(),
                revised_body=revised_body,
                diff_hunks=compute_script_diff_hunks(original_title, effective_original_body, original_title, revised_body) if use_direct else [],
                user_note=note,
                summary=extraction.summary,
                operations=extraction.operations,
                conflict_report=extraction.conflict_report,
                agent_trace=extraction.agent_trace,
                reviewed_by=actor.operator_name if auto_publish else "",
                review_note="MCP 管理员自动发布" if auto_publish else "",
            )
            if auto_publish:
                try:
                    updated = rule_store.apply_and_publish(
                        extraction.operations,
                        operator_name=actor.operator_name,
                        summary=extraction.summary or "MCP 管理员发布规则",
                    )
                except (ValueError, KeyError) as exc:
                    return _error_payload(f"自动发布规则失败：{exc}")
                proposal_store.create(proposal)
                log_action(actor, "publish_rule", started, title=extraction.summary or "MCP 发布规则", detail=f"v{updated.active_version}")
                return {
                    "ok": True,
                    "published": True,
                    "active_version": updated.active_version,
                    "proposal_id": proposal.proposal_id,
                    "summary": extraction.summary,
                    "operations": [op.model_dump() for op in extraction.operations],
                    "cost_cny": usage.get("cost_cny", 0.0),
                }
            proposal_store.create(proposal)
            return {
                "ok": True,
                "published": False,
                "proposal_id": proposal.proposal_id,
                "summary": extraction.summary,
                "operations": [op.model_dump() for op in extraction.operations],
                "cost_cny": usage.get("cost_cny", 0.0),
            }

        return await asyncio.to_thread(_run)

    @mcp.tool(description="管理员查询工具：view='audit' 查看操作记录与费用统计（含今日/本月汇总）；view='members' 查看成员账号列表。")
    def get_audit_and_members(
        view: Literal["audit", "members"] = "audit",
        date_from: str = "",
        date_to: str = "",
        operator: str = "",
        limit: int = 30,
    ) -> dict[str, Any]:
        if view == "members":
            members = accounts.list_accounts()
            return {"count": len(members), "members": [m.model_dump() for m in members]}
        return audit.query(
            date_from.strip() or None,
            date_to.strip() or None,
            operator.strip() or None,
            None,
            max(1, min(limit, 200)),
        )

    streamable_app = mcp.streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return mcp, McpAuthASGIApp(streamable_app)
