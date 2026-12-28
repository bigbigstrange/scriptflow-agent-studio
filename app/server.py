"""口播文稿引擎的本地 HTTP 接口（Antigravity 官方 CLI + Gemini 4 Neon 主力架构）。"""

import concurrent.futures
import logging
import os
import re
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from urllib.parse import quote, unquote
from uuid import uuid4

import uvicorn
from docx import Document
from docx.shared import Pt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.account_store import AccountStore
from app.assets_loader import ArchitectureId, KnowledgeBase, load_knowledge_base
from app.audit_store import (
    ADMIN_SESSION_COOKIE, MEMBER_SESSION_COOKIE, ROLE_OVERRIDE_COOKIE, ActorContext, AuditAction, AuditStore,
    extract_actor, is_hidden_audit_operator, issue_admin_token, issue_member_token, verify_admin_passcode,
)
from app.disassembly_studio import (
    DisassemblyStudioManager, FunASRQueueService, PublishStylePackOverrides,
)
from app.exporter import _add_table, _SCORE_COLUMNS, append_formatted_script_lines
from app.history_store import HistoryStore, StoredOfficialFinding, StoredParagraph, StoredScriptRecord
from app.hot_news import HotNewsContext, HotNewsFetcher, HotNewsStore
from app.ip_profile_store import (
    INDUSTRY_PRESETS, STUDY_ABROAD_IP_PROFILE_ID,
    IPProfileCreatePayload, IPProfileStore, IPProfileUpdatePayload,
)
from app.kb_repository import MAX_UPLOAD_BYTES, LocalKBRepository
from app.mcp_guard import McpCostGuard
from app.mcp_server import build_mcp_server
from app.pipeline.cost_tracker import UsageTracker
from app.pipeline.critic import ScriptCritic, evaluate_script
from app.pipeline.critic_models import CriticReport, ScriptDraftInput
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import HookOption, HookOptionId, MergedResearchBundle, RouterOutput, TopicRequest, TrafficMode
from app.pipeline.providers import (
    AgyScriptProvider, DEFAULT_AGY_MODEL, DeterministicMockScriptProvider, GeminiScriptProvider,
    resolve_agy_binary, resolve_llm_provider_name,
)
from app.pipeline.researcher import GeminiGroundedSearchBackend, LiveOfficialResearcher, MockLiveSearchBackend
from app.pipeline.rule_agent import RuleEvolutionAgent, compute_script_diff_hunks
from app.rule_store import (
    AgentTraceStep, BanListName, ConflictReport, DiffHunk, DynamicRuleBundle, DynamicRuleStore,
    ProposalStatus, RuleOperation, RuleProposal, RuleProposalStore, SandboxComparisonResult,
    ScriptAnnotation, SourceMode, apply_operations_to_member_space, build_member_scoped_bundle,
    compute_budget_summary, compute_member_space_budget,
)
from app.style_packs import DEFAULT_STYLE_PACK_ID, FORMAT_LABELS, StylePack, StylePackRegistry


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

Mode = Literal["auto", "live", "mock"]


class AdminLogin(BaseModel):
    passcode: str = Field(min_length=1)


class MemberLogin(BaseModel):
    username: str
    password: str


class MemberCreate(BaseModel):
    username: str
    display_name: str = ""
    password: str
    enabled: bool = True
    role: Literal["admin", "member"] = "member"


class MemberUpdate(BaseModel):
    username: str | None = None
    display_name: str | None = None
    password: str | None = None
    enabled: bool | None = None
    role: Literal["admin", "member"] | None = None


class TopicFields(BaseModel):
    topic: str = Field(min_length=2)
    target_countries: list[str] = Field(default_factory=list)
    target_schools: list[str] = Field(default_factory=list)
    target_audience: str = ""
    traffic_mode: TrafficMode = "pure_organic"
    ip_profile_id: str | None = None
    mode: Mode = "auto"


class PreferredTopic(TopicRequest):
    preferred_hook_id: str | None = None
    preferred_bridge_id: str | None = None


class Prepare(TopicFields):
    preferred_architecture: str | None = None
    preferred_hook_id: str | None = None
    preferred_bridge_id: str | None = None
    style_pack_id: str | None = None


class Generate(TopicFields):
    session_id: str | None = None
    architecture_id: str | None = None
    selected_hook_option_id: HookOptionId
    locked_opening_text: str | None = None
    lock_opening: bool = True
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    hot_news_context: HotNewsContext | None = None


class GenerateBatch(TopicFields):
    architecture_ids: list[str] = Field(min_length=1)
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    hot_news_context: HotNewsContext | None = None


class ReviseScript(BaseModel):
    title: str = ""
    body: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    architecture_id: str | None = None
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    ip_profile_id: str | None = None
    conversation_id: str | None = None
    mode: Mode = "auto"


class RuleExtractPayload(BaseModel):
    source_mode: SourceMode
    topic: str = ""
    original_title: str = ""
    original_body: str = Field(min_length=1)
    annotations: list[ScriptAnnotation] = Field(default_factory=list)
    revised_title: str = ""
    revised_body: str = ""
    user_note: str = ""
    refinement_note: str = ""
    previous_sandbox_result: SandboxComparisonResult | None = None
    architecture_id: str | None = None
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    mode: Mode = "auto"


class RuleSandboxRerunPayload(BaseModel):
    topic: str = Field(min_length=2)
    target_countries: list[str] = Field(default_factory=list)
    target_schools: list[str] = Field(default_factory=list)
    target_audience: str = "留学申请学生及家长"
    architecture_id: str = "onion_four_layers"
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    operations: list[RuleOperation] = Field(min_length=1)
    mode: Mode = "auto"


class RuleProposalCreatePayload(BaseModel):
    source_mode: SourceMode = "annotations"
    source_topic: str = ""
    original_title: str = ""
    original_body: str = ""
    annotations: list[ScriptAnnotation] = Field(default_factory=list)
    revised_title: str = ""
    revised_body: str = ""
    diff_hunks: list[DiffHunk] = Field(default_factory=list)
    user_note: str = ""
    summary: str = ""
    operations: list[RuleOperation] = Field(min_length=1)
    conflict_report: ConflictReport = Field(default_factory=ConflictReport)
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)
    sandbox_result: SandboxComparisonResult | None = None
    publish_immediately: bool = False
    style_pack_id: str = DEFAULT_STYLE_PACK_ID


class RuleProposalReviewPayload(BaseModel):
    note: str = ""


class L1RuleTogglePayload(BaseModel):
    enabled: bool


class BanWordRemovePayload(BaseModel):
    list_name: BanListName
    word: str = Field(min_length=1)


class Rewrite(BaseModel):
    title: str
    paragraphs: list[StoredParagraph]
    target_paragraph_id: str
    instruction: str
    mode: Mode = "auto"


class Check(BaseModel):
    title: str = ""
    body: str
    style_pack_id: str | None = None
    traffic_mode: TrafficMode | None = None


class DisassemblyFromUrlPayload(BaseModel):
    profile_url: str = Field(min_length=4, max_length=600)
    limit: int = Field(default=20, ge=1, le=100)
    sort_by: Literal["likes", "engagement"] = "likes"
    creator_nickname: str = ""
    visibility: Literal["personal", "shared"] = "personal"
    mode: Mode = "auto"


class Export(BaseModel):
    title: str
    topic: str = ""
    architecture_id: str = "onion_four_layers"
    style_pack_id: str | None = None
    paragraphs: list[StoredParagraph]
    official_findings: list[StoredOfficialFinding] = Field(default_factory=list)


@dataclass
class Session:
    mode: str
    request: TopicRequest
    research: MergedResearchBundle
    router: RouterOutput
    conversation_id: str | None = None


@dataclass
class BatchItemState:
    architecture_id: str
    architecture_name: str
    status: Literal["queued", "running", "done", "error"] = "queued"
    stage: str = "等待开始"
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    script: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        now = time.perf_counter()
        elapsed = 0.0
        if self.started_at is not None:
            elapsed = round((self.finished_at or now) - self.started_at, 1)
        return {
            "architecture_id": self.architecture_id,
            "architecture_name": self.architecture_name,
            "status": self.status,
            "stage": self.stage,
            "elapsed_seconds": elapsed,
            "error": self.error,
            "script": self.script,
        }


@dataclass
class BatchJobState:
    job_id: str
    topic: str
    mode_used: str
    active_model: str
    style_pack_id: str = DEFAULT_STYLE_PACK_ID
    style_pack_name: str = ""
    format_type: str = "solo_teleprompter"
    items: list[BatchItemState] = field(default_factory=list)
    created_at: float = field(default_factory=time.perf_counter)

    @property
    def is_finished(self) -> bool:
        return bool(self.items) and all(item.status in {"done", "error"} for item in self.items)

    def to_dict(self) -> dict[str, Any]:
        statuses = {item.status for item in self.items}
        if statuses <= {"done"}:
            overall = "done"
        elif statuses <= {"done", "error"}:
            overall = "done" if "done" in statuses else "error"
        else:
            overall = "running"
        completed_usage = [item.script["cost_usage"] for item in self.items
                           if item.status == "done" and item.script and "cost_usage" in item.script]
        return {
            "job_id": self.job_id,
            "topic": self.topic,
            "mode_used": self.mode_used,
            "active_model": self.active_model,
            "style_pack_id": self.style_pack_id,
            "style_pack_name": self.style_pack_name,
            "format_type": self.format_type,
            "status": overall,
            "total_cost_cny": round(sum((usage["cost_cny"] for usage in completed_usage), 0.0), 4),
            "total_cost_usd": round(sum((usage["cost_usd"] for usage in completed_usage), 0.0), 6),
            "items": [item.to_dict() for item in self.items],
        }


def _resolve_batch_max_workers() -> int:
    raw = os.getenv("BATCH_MAX_WORKERS", "16").strip()
    try:
        value = int(raw)
    except ValueError:
        return 16
    return max(1, min(64, value))


_BATCH_JOB_TTL_SECONDS = 7200.0
_MAX_RETAINED_BATCH_JOBS = 200
_MAX_RETAINED_SESSIONS = 200


def _prune_batch_jobs(batch_jobs: dict[str, BatchJobState], now: float | None = None) -> None:
    """清理超期或超量的已完成批量任务，防止长时间运行内存膨胀，绝不误删运行中任务。"""
    current = time.perf_counter() if now is None else now
    expired_ids = [
        jid for jid, state in batch_jobs.items()
        if state.is_finished and (current - state.created_at) > _BATCH_JOB_TTL_SECONDS
    ]
    for jid in expired_ids:
        batch_jobs.pop(jid, None)
    if len(batch_jobs) <= _MAX_RETAINED_BATCH_JOBS:
        return
    finished_ids = [
        jid for jid, state in sorted(batch_jobs.items(), key=lambda pair: pair[1].created_at)
        if state.is_finished
    ]
    for jid in finished_ids:
        if len(batch_jobs) <= _MAX_RETAINED_BATCH_JOBS:
            break
        batch_jobs.pop(jid, None)


def _live_credential():
    provider = resolve_llm_provider_name()
    if provider == "agy":
        return resolve_agy_binary()
    if provider == "gemini":
        return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    return None


def _active_model(provider_name: str) -> str:
    if provider_name == "agy":
        return os.getenv("AGY_MODEL") or DEFAULT_AGY_MODEL
    if provider_name == "gemini":
        p = GeminiScriptProvider()
        return f"{p.model} ({p.thinking_level.lower()})"
    return "mock"


def _mode(mode: Mode) -> str:
    if mode == "live" and not _live_credential():
        raise HTTPException(400, "live 模式需要安装并登录官方 agy CLI，或配置 GEMINI_API_KEY")
    return ("live" if _live_credential() else "mock") if mode == "auto" else mode


def _operator_key(actor: ActorContext) -> str:
    return (actor.username or actor.operator_name or actor.client_ip or "default").strip()


_CURRENT_RULE_CONTEXT: ContextVar[tuple[DynamicRuleBundle | None, str, StylePack | None]] = ContextVar(
    "current_rule_context", default=(None, "", None)
)
_CURRENT_IP_CONTEXT: ContextVar[tuple[str, dict[str, Any] | None]] = ContextVar(
    "current_ip_context", default=("study_abroad", None)
)


def _engine(kb, mode, local_kb_repo: LocalKBRepository | None = None, conversation_id: str | None = None,
            usage_tracker: UsageTracker | None = None, rule_bundle: DynamicRuleBundle | None = None,
            style_profile_id: str | None = None, operator_key: str = "",
            style_pack: StylePack | None = None):
    provider_name = resolve_llm_provider_name()
    if mode == "live" and provider_name == "agy":
        backend = MockLiveSearchBackend()
        provider = AgyScriptProvider(
            conversation_id=conversation_id,
            rule_bundle=rule_bundle,
            style_profile_id=style_profile_id,
            operator_key=operator_key,
            style_pack=style_pack,
        )
    elif mode == "live" and provider_name == "gemini":
        tracker = usage_tracker or UsageTracker()
        backend = GeminiGroundedSearchBackend(usage_tracker=tracker)
        provider = GeminiScriptProvider(
            usage_tracker=tracker,
            rule_bundle=rule_bundle,
            style_profile_id=style_profile_id,
            operator_key=operator_key,
            style_pack=style_pack,
        )
    else:
        backend = MockLiveSearchBackend()
        provider = DeterministicMockScriptProvider(style_pack=style_pack)
    return ScriptPipelineEngine(
        kb, LiveOfficialResearcher(kb, backend, local_kb_repo=local_kb_repo),
        provider, critic=ScriptCritic(kb, rule_bundle=rule_bundle), max_polish_rounds=0,
        style_pack=style_pack,
    )


@contextmanager
def _model_errors(mode):
    try:
        yield
    except (HTTPException, ValueError):
        raise
    except Exception as exc:
        if mode != "live":
            raise
        raise HTTPException(502, detail=f"AI 模型调用暂时不可用：{exc}") from exc


def _findings_from_research(research: MergedResearchBundle, mode: str) -> list[StoredOfficialFinding]:
    if mode == "mock" or not research.live_evidences:
        targets = research.official_targets
        notice = "离线模式待核验。" if mode == "mock" else "已启用 AI 写稿并核对本地权威政策账本，官网入口可一键直达核验"
        findings = [
            StoredOfficialFinding(domain=d, url=f"https://{d}/", summary=f"政策官网入口，{notice}")
            for d in targets.policy_domains
        ]
        for school in research.school_ids:
            for url in targets.admissions_urls.get(school, []):
                findings.append(StoredOfficialFinding(
                    domain=targets.university_domains[school][0], url=url,
                    summary=f"院校招生入口，{notice}",
                ))
        return findings
    return [StoredOfficialFinding(
        domain=e.domain, url=e.url, summary=e.snippet or e.title,
        conflictNote="；".join(
            f"{c.field_name}：{c.local_value} → {c.official_live_value}"
            for c in research.conflicts_found if c.official_source_url == e.url
        ),
    ) for e in research.live_evidences]


def _findings(session: Session) -> list[StoredOfficialFinding]:
    return _findings_from_research(session.research, session.mode)


def _opening(hook: HookOption) -> str:
    return hook.opening_3s_text + hook.bridge_sentence + hook.core_conclusion_sentence


def _body_to_paragraphs(body: str) -> list[StoredParagraph]:
    chunks = [chunk.strip() for chunk in re.split(r"\n{2,}", body.strip()) if chunk.strip()]
    if not chunks:
        return [StoredParagraph(id="p1", label="正文", text="", locked=False)]
    return [
        StoredParagraph(id=f"p{i}", label="开头" if i == 1 else f"第{i}段", text=chunk, locked=False)
        for i, chunk in enumerate(chunks, 1)
    ]


def _paragraphs(result, inputs: Generate) -> list[StoredParagraph]:
    body = result.final_draft.body.strip()
    opening = _opening(result.outline.selected_hook)
    match = re.match(r"\s*".join(re.escape(c) for c in opening if not c.isspace()), body)
    if match:
        first, rest = body[:match.end()], body[match.end():]
    else:
        sentences = re.split(r"(?<=[。！？!?])", body, maxsplit=3)
        first, rest = "".join(sentences[:3]), "".join(sentences[3:])
    if inputs.lock_opening and (inputs.locked_opening_text or "").strip():
        first = inputs.locked_opening_text
    paragraphs = [StoredParagraph(id="p1", label="开头与承接桥", text=first, locked=inputs.lock_opening)]
    units = [s.strip() for s in re.split(r"\n+|(?<=[。！？!?])", rest) if s.strip()]
    stages = [s.stage_name for s in result.outline.sections[1:]] + ["结尾"]
    count = min(len(units), len(stages))
    for i in range(count):
        group = units[i * len(units) // count:(i + 1) * len(units) // count]
        paragraphs.append(StoredParagraph(id=f"p{i + 2}", label=stages[i], text="\n".join(group)))
    return paragraphs


def _body(paragraphs):
    return "\n\n".join(p.text for p in paragraphs)


def _mock_rewrite(text, instruction, kb):
    dictionary = kb.xiaolin.de_ai_oral_dictionary
    for word in [*dictionary.banned_written_connectors, "总而言之"]:
        choices = dictionary.connector_replacements.get(word)
        text = text.replace(word, choices[0] if choices else "")
    text = text.strip("，、 \n")
    if re.search("短|简|精炼", instruction):
        sentences = re.findall(r"[^。！？\n]+[。！？]?", text)
        if len(sentences) > 1:
            return "".join(sentences[:max(1, len(sentences) // 2)])
        return re.sub(r"我们需要|实际上|大家都知道|可以看到", "", text).replace("，", "。")
    if re.search("比喻|类比|例子", instruction):
        return f"{text}这就像点套餐，得先看清自己选了哪一份。"
    if re.search("问|互动", instruction):
        return f"换成你，会先看哪一点？{text}"
    return f"咱捋一捋。{text}"


def _rewrite_text(item, inputs, kb, mode):
    if mode == "mock":
        text = _mock_rewrite(item.text, inputs.instruction, kb)
        return (text if text != item.text else f"看这点。{text}"), UsageTracker(default_model="mock").summary().model_dump()
    provider_name = resolve_llm_provider_name()
    if provider_name == "agy":
        raw = AgyScriptProvider().rewrite_paragraph(inputs.title, item.text, inputs.instruction, kb)
        provider_label = "Antigravity"
        tracker = UsageTracker(default_model=_active_model(provider_name))
    else:
        provider = GeminiScriptProvider()
        raw = provider.rewrite_paragraph(inputs.title, item.text, inputs.instruction, kb)
        tracker = provider.usage_tracker
        provider_label = "Gemini"
    text = " ".join((raw or "").splitlines()).strip()
    if not text:
        raise HTTPException(502, f"{provider_label} 未返回改写正文")
    return text, tracker.summary().model_dump()


def _revise_full_script(inputs: ReviseScript, kb: KnowledgeBase, mode: str) -> tuple[str, str, str | None, dict]:
    rule_bundle, operator_key, style_pack = _CURRENT_RULE_CONTEXT.get()
    domain_mode, ip_context = _CURRENT_IP_CONTEXT.get()
    if mode == "mock":
        inst = inputs.instruction.strip()
        orig_title = inputs.title.strip() or "口播稿"
        orig_body = inputs.body.strip()
        usage = UsageTracker(default_model="mock").summary().model_dump()
        title_only = ("标题" in inst) and any(
            k in inst for k in ("只改标题", "只修改标题", "保留正文", "正文不变", "不动正文", "不要改正文")
        )
        if title_only:
            quoted = re.search(r"[「《“\"']([^」》”\"']{2,19})[」》”\"']", inst)
            new_title = quoted.group(1).strip() if quoted else (orig_title[:14] + "（新标题）")
            return new_title, orig_body, inputs.conversation_id, usage
        revised_body = _mock_rewrite(inputs.body, inputs.instruction, kb)
        if revised_body == inputs.body:
            revised_body = orig_body + f"\n\n（按要求微调：{inst}）"
        return orig_title, revised_body, inputs.conversation_id, usage
    provider_name = resolve_llm_provider_name()
    if provider_name == "agy":
        provider = AgyScriptProvider(
            conversation_id=inputs.conversation_id,
            rule_bundle=rule_bundle,
            style_profile_id=inputs.style_profile_id,
            operator_key=operator_key,
            style_pack=style_pack,
        )
        out = provider.revise_full_script(inputs.title, inputs.body, inputs.instruction, kb)
        usage = UsageTracker(default_model=_active_model(provider_name)).summary().model_dump()
        return out.title.strip() or inputs.title, out.body.strip(), provider.conversation_id, usage
    provider = GeminiScriptProvider(
        rule_bundle=rule_bundle,
        style_profile_id=inputs.style_profile_id,
        operator_key=operator_key,
        style_pack=style_pack,
    )
    out = provider.revise_full_script(
        inputs.title, inputs.body, inputs.instruction, kb,
        domain_mode=domain_mode, ip_context=ip_context,
    )
    if not out.body:
        raise HTTPException(502, "Gemini 未返回修改后的文稿")
    return out.title, out.body, inputs.conversation_id, provider.usage_tracker.summary().model_dump()


def _document(inputs: Export, report: CriticReport, style_pack: StylePack | None = None) -> bytes:
    doc = Document()
    doc.add_heading(inputs.title, level=0)
    format_type = style_pack.manifest.format_type if style_pack is not None else "solo_teleprompter"
    arch_label = inputs.architecture_id
    if style_pack is not None:
        arch_obj = style_pack.get_architecture(inputs.architecture_id)
        if arch_obj is not None:
            arch_label = f"{arch_obj.name}（{arch_obj.id}）"
    meta_rows = [("选题", inputs.topic)]
    if style_pack is not None:
        meta_rows.append(("对标博主风格", f"{style_pack.display_name}（{style_pack.pack_id}）"))
        meta_rows.append(("呈现形态", FORMAT_LABELS.get(format_type, format_type)))
    meta_rows.extend([
        ("架构", arch_label),
        ("安全体检", f"{'通过' if report.passed else '需关注'}，总分 {report.overall_score}/100"),
    ])
    _add_table(doc, ("项目", "内容"), meta_rows)
    doc.add_heading("官网核验与冲突裁决", level=1)
    _add_table(doc, ("官网", "来源 URL", "核验摘要", "冲突说明"), [
        (f.domain, f.url, f.summary, f.conflictNote) for f in inputs.official_findings
    ])
    body_heading = "分角色口播台本" if format_type == "multi_role_script" else "口播提词器正文"
    doc.add_heading(body_heading, level=1)
    for item in inputs.paragraphs:
        doc.add_heading(item.label, level=2)
        append_formatted_script_lines(doc, item.text, format_type=format_type)
    doc.add_heading("安全体检报告", level=1)
    _add_table(doc, _SCORE_COLUMNS, [
        (c.name, "通过" if c.passed else "未通过", str(c.score),
         "；".join(dict.fromkeys(v.fix_suggestion for v in c.violations)) or "无")
        for c in report.scorecards
    ])
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


class _McpPathNormalizeMiddleware:
    """将 /mcp 无尾斜杠请求直接规范化为 /mcp/，避免 POST 请求遇到 307 重定向。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path") == "/mcp":
            scope = dict(scope, path="/mcp/")
        await self.app(scope, receive, send)


def create_app(history_path: Path | None = None, kb_dir: Path | None = None,
               audit_path: Path | None = None, accounts_path: Path | None = None,
               rules_path: Path | None = None, proposals_path: Path | None = None,
               hot_news_path: Path | None = None,
               hot_news_fetcher: HotNewsFetcher | None = None,
               mcp_guard_path: Path | None = None,
               mcp_guard: McpCostGuard | None = None,
               style_packs_dir: Path | None = None,
               disassembly_jobs_path: Path | None = None,
               creator_kb_dir: Path | None = None,
               asr_cache_dir: Path | None = None,
               ip_profiles_path: Path | None = None,
               socialdatax_collector_factory: Any = None) -> FastAPI:
    mcp_server_ref: dict[str, Any] = {"server": None}

    @asynccontextmanager
    async def _lifespan(_api: FastAPI):
        server = mcp_server_ref["server"]
        if server is not None and not getattr(server.session_manager, "_has_started", False):
            async with server.session_manager.run():
                yield
        else:
            yield

    api = FastAPI(lifespan=_lifespan)
    api.add_middleware(_McpPathNormalizeMiddleware)
    audit = AuditStore(audit_path)
    accounts = AccountStore(accounts_path)
    rule_store = DynamicRuleStore(rules_path)
    proposal_store = RuleProposalStore(proposals_path)
    hot_news_store = HotNewsStore(hot_news_path, fetcher=hot_news_fetcher)
    ip_profiles = IPProfileStore(ip_profiles_path)
    resolved_mcp_guard = mcp_guard if mcp_guard is not None else McpCostGuard(mcp_guard_path)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=[f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (3088, 3090, 3000)],
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?$",
        allow_methods=["*"], allow_headers=["*"],
    )
    kb: KnowledgeBase = load_knowledge_base()
    style_pack_registry = StylePackRegistry(style_packs_dir)
    disassembly_studio = DisassemblyStudioManager(
        registry=style_pack_registry,
        jobs_path=disassembly_jobs_path,
        creator_kb_dir=creator_kb_dir,
        asr_service=FunASRQueueService(asr_cache_dir),
        collector_factory=socialdatax_collector_factory,
    )
    repo = LocalKBRepository(kb_dir)
    countries = kb.facts.countries
    arch_names = {a.id: a.name for a in kb.xiaolin.architectures}
    sessions: dict[str, Session] = {}
    batch_jobs: dict[str, BatchJobState] = {}
    batch_lock = Lock()
    batch_max_workers = _resolve_batch_max_workers()
    batch_pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=batch_max_workers, thread_name_prefix="scriptgen-batch"
    )

    def resolve_pack(pack_id: str | None) -> StylePack:
        cleaned = (pack_id or "").strip()
        if not cleaned:
            return style_pack_registry.get_pack(DEFAULT_STYLE_PACK_ID)
        found = style_pack_registry.find_pack(cleaned)
        if found is None:
            raise HTTPException(400, f"找不到风格包：{cleaned}")
        return found

    def resolve_arch_name(architecture_id: str, pack: StylePack | None = None) -> str:
        if not architecture_id:
            return ""
        if pack is not None:
            arch = pack.get_architecture(architecture_id)
            if arch is not None:
                return arch.name
        all_names = style_pack_registry.all_architecture_names()
        return all_names.get(architecture_id) or arch_names.get(architecture_id, architecture_id)

    def log_action(actor: ActorContext, action: AuditAction, started: float, *,
                   architecture_id: str = "", usage: dict | None = None, **fields):
        try:
            costs = {key: usage[key] for key in ("cost_cny", "cost_usd", "input_tokens",
                     "output_tokens", "thoughts_tokens") if usage and key in usage}
            audit.record(actor, action, elapsed_seconds=time.perf_counter() - started,
                         architecture_id=architecture_id, architecture_name=resolve_arch_name(architecture_id),
                         **costs, **fields)
        except Exception:
            logging.getLogger(__name__).exception("操作审计写入失败")

    def require_kb_admin(request: Request) -> ActorContext:
        actor = extract_actor(request, accounts)
        if not actor.is_admin:
            raise HTTPException(403, "仅管理员可访问或管理知识库")
        return actor

    @api.get("/api/kb/categories")
    @api.post("/api/kb/sync")
    def kb_overview(request: Request):
        require_kb_admin(request)
        return repo.list_overview()

    @api.get("/api/kb/document")
    def kb_document(request: Request, category_id: str, relative_path: str):
        require_kb_admin(request)
        try:
            return repo.read_document_preview(category_id, relative_path)
        except FileNotFoundError as exc:
            raise HTTPException(404, "找不到知识库文件") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/api/kb/upload")
    def kb_upload(request: Request, category_id: str = Form(...), subfolder: str = Form(""),
                  file: UploadFile = File(...)):
        actor = require_kb_admin(request)
        started = time.perf_counter()
        try:
            item = repo.save_uploaded_file(category_id, subfolder, file.filename or "",
                                           file.file.read(MAX_UPLOAD_BYTES + 1))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "upload_kb", started, title=item.name,
                   detail=f"{item.category_id}/{item.relative_path}")
        return {"uploaded": item, "overview": repo.list_overview()}

    @api.get("/api/kb/search")
    def kb_search(request: Request, q: str = "", category_id: str | None = None, limit: int = 30):
        require_kb_admin(request)
        try:
            hits = repo.search_documents(q, category_id=category_id, limit=limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"query": q, "hits": hits}

    @api.get("/api/ip-profiles")
    def list_ip_profiles(request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        profiles = ip_profiles.list_profiles(operator_key=op_key, is_admin=actor.is_admin)
        return {
            "profiles": [p.model_dump(mode="json") for p in profiles],
            "industries": list(INDUSTRY_PRESETS),
        }

    @api.post("/api/ip-profiles")
    def create_ip_profile(inputs: IPProfileCreatePayload, request: Request):
        actor = extract_actor(request, accounts)
        if accounts.has_accounts() and not actor.is_admin and not actor.authenticated_member:
            raise HTTPException(401, "请先登录成员账号后再创建 IP 档案")
        op_key = _operator_key(actor)
        try:
            created = ip_profiles.create_profile(inputs, owner_key=op_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"profile": created.model_dump(mode="json")}

    @api.patch("/api/ip-profiles/{profile_id}")
    def update_ip_profile(profile_id: str, inputs: IPProfileUpdatePayload, request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            updated = ip_profiles.update_profile(profile_id, inputs, operator_key=op_key, is_admin=actor.is_admin)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"profile": updated.model_dump(mode="json")}

    @api.delete("/api/ip-profiles/{profile_id}")
    def delete_ip_profile(profile_id: str, request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            deleted = ip_profiles.delete_profile(profile_id, operator_key=op_key, is_admin=actor.is_admin)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not deleted:
            raise HTTPException(404, "找不到该 IP 档案")
        return {"deleted": True, "profile_id": profile_id}

    @api.get("/api/health")
    def health(request: Request):
        provider = resolve_llm_provider_name()
        return dict(
            status="ok", has_gemini_key=bool(_live_credential()), default_mode=_mode("auto"),
            llm_provider=provider, active_model=_active_model(provider),
            countries_count=len(countries), schools_count=sum(len(c.universities) for c in countries),
            cases_count=len(kb.get_cases()), member_login_required=accounts.has_accounts(),
            **extract_actor(request, accounts).model_dump(),
        )

    @api.get("/api/auth/me")
    def auth_me(request: Request):
        return dict(**extract_actor(request, accounts).model_dump(), member_login_required=accounts.has_accounts())

    @api.post("/api/auth/admin-login")
    def admin_login(inputs: AdminLogin, request: Request, response: Response):
        if not verify_admin_passcode(inputs.passcode):
            raise HTTPException(401, "管理员口令错误")
        actor = extract_actor(request, accounts)
        response.set_cookie(ADMIN_SESSION_COOKIE, issue_admin_token(), httponly=True,
                            samesite="lax", path="/", max_age=60 * 60 * 24 * 30)
        response.delete_cookie(ROLE_OVERRIDE_COOKIE, path="/")
        response.delete_cookie(MEMBER_SESSION_COOKIE, path="/")
        return dict(role="admin", is_admin=True, client_ip=actor.client_ip,
                    operator_name=actor.operator_name or "管理员")

    @api.post("/api/auth/member-login")
    def member_login(inputs: MemberLogin, request: Request, response: Response):
        member = accounts.authenticate(inputs.username, inputs.password)
        if member is None:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        actor = extract_actor(request, accounts)
        response.delete_cookie(ADMIN_SESSION_COOKIE, path="/")
        response.set_cookie(MEMBER_SESSION_COOKIE, issue_member_token(member.id, member.updated_at),
                            httponly=True, samesite="lax", path="/", max_age=60 * 60 * 24 * 30)
        response.set_cookie(ROLE_OVERRIDE_COOKIE, "member", httponly=True,
                            samesite="lax", path="/", max_age=60 * 60 * 24 * 30)
        member_is_admin = member.role == "admin"
        return dict(role=member.role, is_admin=member_is_admin, client_ip=actor.client_ip, username=member.username,
                    operator_name=member.display_name, authenticated_member=True, member_login_required=True)

    @api.post("/api/auth/switch-member")
    def switch_member(request: Request, response: Response):
        actor = extract_actor(request, accounts)
        response.delete_cookie(ADMIN_SESSION_COOKIE, path="/")
        response.delete_cookie(MEMBER_SESSION_COOKIE, path="/")
        response.set_cookie(ROLE_OVERRIDE_COOKIE, "member", httponly=True,
                            samesite="lax", path="/", max_age=60 * 60 * 24 * 30)
        request_name = unquote(request.headers.get("x-operator-name", "")).strip()[:32]
        return dict(role="member", is_admin=False, client_ip=actor.client_ip,
                    operator_name=request_name)

    def require_member_admin(request: Request):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅管理员可管理成员账号")

    @api.get("/api/admin/members", dependencies=[Depends(require_member_admin)])
    def list_members():
        return {"members": [member.model_dump() for member in accounts.list_accounts()]}

    @api.post("/api/admin/members", dependencies=[Depends(require_member_admin)])
    def create_member(inputs: MemberCreate):
        try:
            return accounts.create_account(inputs.username, inputs.display_name.strip() or inputs.username,
                                           inputs.password, inputs.enabled, role=inputs.role)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.put("/api/admin/members/{account_id}", dependencies=[Depends(require_member_admin)])
    def update_member(account_id: str, inputs: MemberUpdate):
        try:
            return accounts.update_account(account_id, **inputs.model_dump(exclude_unset=True))
        except KeyError as exc:
            raise HTTPException(404, "成员账号不存在") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.delete("/api/admin/members/{account_id}", dependencies=[Depends(require_member_admin)])
    def delete_member(account_id: str):
        if accounts.delete_account(account_id) is None:
            raise HTTPException(404, "成员账号不存在")
        return {"deleted": True, "id": account_id}

    @api.get("/api/audit/logs")
    def audit_logs(request: Request, date_from: str | None = None, date_to: str | None = None,
                   operator: str | None = None, action: str | None = None, limit: int = 200):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅管理员本机可查看操作记录与费用统计")
        return audit.query(date_from, date_to, operator, action, limit)

    @api.get("/api/audit/logs/{record_id}")
    def audit_log_detail(record_id: str, request: Request):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅管理员本机可查看操作记录与费用统计")
        record = audit.get_record(record_id)
        if record is None or is_hidden_audit_operator(record.operator_name):
            raise HTTPException(404, "找不到该条操作记录")
        detail = record.model_dump()
        if not record.script_body.strip() and record.title:
            latest = next((script for script in HistoryStore(history_path).list_scripts()
                           if script.title == record.title), None)
            if latest is not None:
                detail["script_body"] = _body(latest.paragraphs)
        detail["has_content"] = bool(detail["script_body"].strip())
        return detail

    @api.get("/api/hot-news")
    def get_hot_news(auto_fetch: bool = True):
        return hot_news_store.get_today_feed(auto_fetch=auto_fetch).model_dump()

    @api.post("/api/hot-news/refresh")
    def refresh_hot_news():
        return hot_news_store.refresh_today_feed().model_dump()

    @api.get("/api/style-packs")
    def list_style_packs(request: Request):
        actor = extract_actor(request, accounts)
        packs = style_pack_registry.list_packs(
            operator_key=_operator_key(actor),
            is_admin=actor.is_admin,
        )
        return {
            "default_pack_id": DEFAULT_STYLE_PACK_ID,
            "style_packs": [pack.to_api_summary() for pack in packs],
        }

    def require_disassembly_actor(request: Request) -> ActorContext:
        actor = extract_actor(request, accounts)
        if accounts.has_accounts() and not actor.is_admin and not actor.authenticated_member:
            raise HTTPException(401, "请先登录账号后再使用对标博主拆解功能")
        return actor

    @api.delete("/api/style-packs/{pack_id}")
    def delete_style_pack_endpoint(pack_id: str, request: Request):
        actor = require_disassembly_actor(request)
        op_key = _operator_key(actor)
        started = time.perf_counter()
        try:
            deleted = disassembly_studio.delete_style_pack(pack_id, operator_key=op_key, is_admin=actor.is_admin)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not deleted:
            raise HTTPException(404, f"找不到风格包：{pack_id}")
        log_action(actor, "publish_style_pack", started, title=f"下线风格包：{pack_id}", detail="delete_style_pack")
        return {
            "deleted": True,
            "pack_id": pack_id,
            "style_packs": [
                p.to_api_summary()
                for p in style_pack_registry.list_packs(operator_key=op_key, is_admin=actor.is_admin)
            ],
        }

    @api.get("/api/disassembly/handbooks")
    def list_creator_handbooks(request: Request):
        actor = require_disassembly_actor(request)
        items = disassembly_studio.list_handbooks(operator_key=_operator_key(actor), is_admin=actor.is_admin)
        return {"handbooks": [item.model_dump(mode="json") for item in items]}

    @api.get("/api/disassembly/handbooks/{pack_id}")
    def read_creator_handbook(pack_id: str, request: Request):
        actor = require_disassembly_actor(request)
        try:
            return disassembly_studio.read_handbook(pack_id, operator_key=_operator_key(actor), is_admin=actor.is_admin)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    @api.get("/api/disassembly/jobs")
    def list_disassembly_jobs(request: Request):
        actor = require_disassembly_actor(request)
        jobs = disassembly_studio.list_jobs(operator_key=_operator_key(actor), is_admin=actor.is_admin)
        return {
            "jobs": [job.model_dump(mode="json") for job in jobs],
            "asr_queue": disassembly_studio.asr_service.status(),
            "socialdatax_configured": bool(os.getenv("SOCIALDATAX_API_KEY", "").strip()),
        }

    @api.get("/api/disassembly/jobs/{job_id}")
    def get_disassembly_job(job_id: str, request: Request):
        actor = require_disassembly_actor(request)
        job = disassembly_studio.get_job(job_id, operator_key=_operator_key(actor), is_admin=actor.is_admin)
        if job is None:
            raise HTTPException(404, "找不到该拆解任务")
        return job.model_dump(mode="json")

    @api.post("/api/disassembly/jobs/from-url")
    def start_disassembly_from_url(inputs: DisassemblyFromUrlPayload, request: Request):
        started = time.perf_counter()
        actor = require_disassembly_actor(request)
        op_key = _operator_key(actor)
        resolved_mode = _mode(inputs.mode)
        effective_visibility: Literal["personal", "shared"] = (
            "shared" if (actor.is_admin and inputs.visibility == "shared") else "personal"
        )
        try:
            job = disassembly_studio.start_url_job(
                profile_url=inputs.profile_url,
                limit=inputs.limit,
                sort_by=inputs.sort_by,
                creator_nickname=inputs.creator_nickname,
                created_by=actor.operator_name or actor.username or "成员",
                owner_key=op_key,
                visibility=effective_visibility,
                mode=resolved_mode,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(
            actor, "disassemble_creator", started,
            title=f"链接拆解博主：{job.creator_nickname}",
            detail=f"url={job.profile_url[:80]} | limit={inputs.limit} | sort={inputs.sort_by} | visibility={effective_visibility}",
        )
        return job.model_dump(mode="json")

    @api.post("/api/disassembly/jobs/{job_id}/publish")
    def publish_disassembly_job(job_id: str, overrides: PublishStylePackOverrides, request: Request):
        started = time.perf_counter()
        actor = require_disassembly_actor(request)
        op_key = _operator_key(actor)
        try:
            job, pack = disassembly_studio.publish_job(
                job_id,
                overrides,
                operator_key=op_key,
                is_admin=actor.is_admin,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(
            actor, "publish_style_pack", started,
            title=f"保存博主风格与知识库：{pack.display_name}",
            detail=f"pack_id={pack.pack_id} | visibility={pack.manifest.visibility} | handbook={pack.manifest.kb_doc_relative_path}",
        )
        return {
            "job": job.model_dump(mode="json"),
            "style_pack": pack.to_api_summary(),
            "handbook_path": pack.manifest.kb_doc_relative_path,
            "style_packs": [
                p.to_api_summary()
                for p in style_pack_registry.list_packs(operator_key=op_key, is_admin=actor.is_admin)
            ],
        }

    @api.delete("/api/disassembly/jobs/{job_id}")
    def delete_disassembly_job(job_id: str, request: Request):
        actor = require_disassembly_actor(request)
        try:
            deleted = disassembly_studio.delete_job(
                job_id,
                operator_key=_operator_key(actor),
                is_admin=actor.is_admin,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        if not deleted:
            raise HTTPException(404, "找不到该拆解任务")
        return {"deleted": True, "job_id": job_id}

    @api.get("/api/meta")
    def meta(request: Request):
        actor = extract_actor(request, accounts)
        active_rules = rule_store.load()
        packs = style_pack_registry.list_packs(
            operator_key=_operator_key(actor),
            is_admin=actor.is_admin,
        )
        return dict(
            countries=[dict(id=c.country_code, name=c.name_zh, schools=[
                dict(id=u.school_id, name=u.name_zh, official_domains=u.official_domains,
                     admissions_urls=u.admissions_urls) for u in c.universities
            ]) for c in countries],
            architectures=[dict(id=a.id, name=a.name, best_for=a.best_for_study_abroad,
                                stages=a.stages, xiaolin_examples=a.xiaolin_examples)
                           for a in kb.xiaolin.architectures],
            default_style_pack_id=DEFAULT_STYLE_PACK_ID,
            style_packs=[pack.to_api_summary() for pack in packs],
            hooks=kb.xiaolin.hooks, bridges=kb.xiaolin.bridges, cases_count=len(kb.get_cases()),
            lead_magnets=[dict(id=m.magnet_id, title=m.title) for m in kb.style_and_redlines.lead_magnet_catalog],
            style_profiles=[
                dict(id=p.id, name=p.name, description=p.description, rule_count=len([r for r in p.rules if r.enabled]))
                for p in active_rules.l2_style_profiles
            ],
            rules_version=active_rules.active_version,
            numeric_limits=active_rules.numeric_limits.model_dump(),
            dynamic_ban_words=active_rules.ban_word_lists.model_dump(),
            redline_banned_words=list(dict.fromkeys([
                *kb.xiaolin.de_ai_oral_dictionary.banned_written_connectors, "总而言之",
                *kb.style_and_redlines.ai_stage_direction_ban_phrases,
                *kb.style_and_redlines.xiaohongshu_compliance.hard_ban_words,
                *active_rules.ban_word_lists.written_jargon,
                *active_rules.ban_word_lists.unexplained_jargon,
                *active_rules.ban_word_lists.prompt_example_echo,
            ])),
        )

    def require_rule_admin(request: Request) -> ActorContext:
        actor = extract_actor(request, accounts)
        if not actor.is_admin:
            raise HTTPException(403, "仅管理员可执行规则发布、审批或版本回滚操作")
        return actor

    @api.get("/api/rules/active")
    def get_active_rules(request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        bundle = rule_store.load()
        if not actor.is_admin:
            my_space = rule_store.get_member_space(op_key, actor.operator_name)
            return {
                "active_version": bundle.active_version,
                "updated_at": my_space.updated_at,
                "updated_by": my_space.display_name,
                "numeric_limits": bundle.numeric_limits.model_dump(),
                "ban_word_lists": my_space.ban_word_lists.model_dump(),
                "l1_global_rules": [],
                "l2_style_profiles": [
                    {"id": p.id, "name": p.name, "description": p.description, "rules": []}
                    for p in bundle.l2_style_profiles
                ],
                "l3_personal_rules": [r.model_dump() for r in bundle.l3_personal_rules.get(op_key, [])],
                "my_rules": [r.model_dump() for r in my_space.rules],
                "my_budget": compute_member_space_budget(my_space),
                "budget": compute_budget_summary(bundle, operator_key=op_key),
                "pending_proposals_count": 0,
            }
        return {
            "active_version": bundle.active_version,
            "updated_at": bundle.updated_at,
            "updated_by": bundle.updated_by,
            "numeric_limits": bundle.numeric_limits.model_dump(),
            "ban_word_lists": bundle.ban_word_lists.model_dump(),
            "l1_global_rules": [r.model_dump() for r in bundle.l1_global_rules],
            "l2_style_profiles": [p.model_dump() for p in bundle.l2_style_profiles],
            "l3_personal_rules": [r.model_dump() for r in bundle.l3_personal_rules.get(op_key, [])],
            "member_spaces_count": len([s for s in bundle.member_rule_spaces.values() if s.rules or s.ban_word_lists.written_jargon or s.ban_word_lists.unexplained_jargon or s.ban_word_lists.prompt_example_echo]),
            "budget": compute_budget_summary(bundle, operator_key=op_key),
            "pending_proposals_count": len(proposal_store.list(status="pending_approval")),
        }

    @api.get("/api/rules/my")
    def get_my_rules(request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        space = rule_store.get_member_space(op_key, actor.operator_name)
        my_proposals = [
            p.model_dump()
            for p in proposal_store.list()
            if p.proposer_key == op_key
        ][:30]
        return {
            "operator_key": op_key,
            "display_name": space.display_name or actor.operator_name or "成员",
            "updated_at": space.updated_at,
            "rules": [r.model_dump() for r in space.rules],
            "ban_word_lists": space.ban_word_lists.model_dump(),
            "budget": compute_member_space_budget(space),
            "recent_records": my_proposals,
        }

    @api.patch("/api/rules/my/{rule_id}")
    def toggle_my_rule(rule_id: str, inputs: L1RuleTogglePayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            rule_store.toggle_member_rule(op_key, rule_id, inputs.enabled)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"{'启用' if inputs.enabled else '停用'}我的规则 {rule_id}")
        space = rule_store.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.delete("/api/rules/my/{rule_id}")
    def delete_my_rule(rule_id: str, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            rule_store.delete_member_rule(op_key, rule_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"删除我的规则 {rule_id}")
        space = rule_store.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.delete("/api/rules/my/ban-words")
    def delete_my_ban_word(inputs: BanWordRemovePayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            rule_store.remove_member_ban_word(op_key, inputs.list_name, inputs.word)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"移除个人禁用词：{inputs.word}")
        space = rule_store.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.get("/api/rules/admin/members")
    def admin_list_member_rules(request: Request):
        require_rule_admin(request)
        spaces = rule_store.list_member_spaces()
        return {
            "members": [
                {
                    "operator_key": s.operator_key,
                    "display_name": s.display_name or s.operator_key,
                    "updated_at": s.updated_at,
                    "rules": [r.model_dump() for r in s.rules],
                    "ban_word_lists": s.ban_word_lists.model_dump(),
                    "budget": compute_member_space_budget(s),
                }
                for s in spaces
            ]
        }

    @api.patch("/api/rules/admin/members/{operator_key}/rules/{rule_id}")
    def admin_toggle_member_rule(operator_key: str, rule_id: str, inputs: L1RuleTogglePayload, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            rule_store.toggle_member_rule(operator_key, rule_id, inputs.enabled)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员{'启用' if inputs.enabled else '停用'}成员规则 {operator_key}/{rule_id}")
        return {"ok": True}

    @api.delete("/api/rules/admin/members/{operator_key}/rules/{rule_id}")
    def admin_delete_member_rule(operator_key: str, rule_id: str, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            rule_store.delete_member_rule(operator_key, rule_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员删除成员规则 {operator_key}/{rule_id}")
        return {"ok": True}

    @api.delete("/api/rules/admin/members/{operator_key}/ban-words")
    def admin_delete_member_ban_word(operator_key: str, inputs: BanWordRemovePayload, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            rule_store.remove_member_ban_word(operator_key, inputs.list_name, inputs.word)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员移除成员禁用词 {operator_key}: {inputs.word}")
        return {"ok": True}

    @api.post("/api/rules/admin/members/{operator_key}/rules/{rule_id}/promote")
    def admin_promote_member_rule(operator_key: str, rule_id: str, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            updated = rule_store.promote_member_rule_to_global(
                operator_key, rule_id, admin_name=actor.operator_name or "管理员"
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"提升成员规则为全站全局规则：{operator_key}/{rule_id}", detail=f"v{updated.active_version}")
        return {"ok": True, "active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    @api.post("/api/rule-agent/extract")
    def extract_rule_proposal(inputs: RuleExtractPayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        mode = _mode(inputs.mode)
        if inputs.source_mode == "annotations":
            if not inputs.annotations:
                raise HTTPException(400, "方式 A（Word 批注）至少需要添加 1 条批注后再抽象规则")
        else:
            diff_check = compute_script_diff_hunks(
                inputs.original_title, inputs.original_body,
                inputs.revised_title or inputs.original_title,
                inputs.revised_body or inputs.original_body,
            )
            if not diff_check and not inputs.user_note.strip():
                raise HTTPException(400, "方式 B（并排微调直改）请先在右侧编辑框修改内容后再沉淀规则")

        raw_bundle = rule_store.load()
        # 普通成员仅以自身隔离规则空间为上下文，绝不读取或泄露管理员全局规则/其他成员规则
        bundle = raw_bundle if actor.is_admin else build_member_scoped_bundle(raw_bundle, op_key, actor.operator_name)
        agent = RuleEvolutionAgent()
        with _model_errors(mode):
            result = agent.extract(
                source_mode=inputs.source_mode,
                topic=inputs.topic or inputs.original_title,
                original_title=inputs.original_title,
                original_body=inputs.original_body,
                bundle=bundle,
                annotations=inputs.annotations,
                revised_title=inputs.revised_title or inputs.original_title,
                revised_body=inputs.revised_body or inputs.original_body,
                user_note=inputs.user_note,
                refinement_note=inputs.refinement_note,
                previous_sandbox_result=inputs.previous_sandbox_result,
                architecture_id=inputs.architecture_id,
                style_profile_id=inputs.style_profile_id,
                operator_key=op_key,
                local_kb_repo=repo if actor.is_admin else None,
                mode=mode,  # type: ignore[arg-type]
            )
        log_action(
            actor, "extract_rule", started,
            title=inputs.original_title or inputs.topic,
            topic=inputs.topic,
            architecture_id=inputs.architecture_id or "",
            usage=result.cost_usage,
            detail=f"{inputs.source_mode} | {result.recommended_scope} | steps={len(result.agent_trace)} | {result.summary[:120]}",
        )
        return result.model_dump()

    @api.post("/api/rule-agent/sandbox-rerun")
    def sandbox_rerun_rule_agent(inputs: RuleSandboxRerunPayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        mode = _mode(inputs.mode)
        try:
            if actor.is_admin:
                preview_bundle = rule_store.preview_operations(inputs.operations, operator_key=op_key)
            else:
                preview_bundle = apply_operations_to_member_space(
                    rule_store.load(), op_key, actor.operator_name, inputs.operations
                )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        effective_style = inputs.style_profile_id
        if not effective_style:
            effective_style = next(
                (op.target_profile_id for op in inputs.operations if op.target_scope == "l2" and op.target_profile_id),
                None,
            )

        pack = resolve_pack(inputs.style_pack_id)
        tracker = UsageTracker()
        with _model_errors(mode):
            engine = _engine(
                kb, mode, repo, usage_tracker=tracker,
                rule_bundle=preview_bundle,
                style_profile_id=effective_style,
                operator_key=op_key,
                style_pack=pack,
            )
            topic_req = TopicRequest(
                topic=inputs.topic,
                target_countries=inputs.target_countries,
                target_schools=inputs.target_schools,
                target_audience=inputs.target_audience,
                preferred_architecture=inputs.architecture_id,
                style_profile_id=effective_style,
                style_pack_id=pack.pack_id,
            )
            result = engine.run_direct(topic_req)

        cost_usage = tracker.summary().model_dump()
        draft_title = result.final_draft.title.strip() or inputs.topic.strip()
        draft_body = result.final_draft.body.strip()
        report = result.critic_report
        sandbox_result = SandboxComparisonResult(
            title=draft_title,
            body=draft_body,
            critic_passed=report.passed,
            critic_score=report.overall_score,
            veto_count=report.veto_count,
            warning_count=report.warning_count,
            violations=[f"{v.message}（{v.evidence}）" if v.evidence else v.message for v in report.violations],
            cost_cny=float(cost_usage.get("cost_cny", 0.0)),
            cost_usage=cost_usage,
        )
        log_action(
            actor, "sandbox_rerun", started,
            title=draft_title, topic=inputs.topic, script_body=draft_body,
            architecture_id=inputs.architecture_id,
            usage=cost_usage,
            detail=f"方式A沙盒对比（{len(inputs.operations)} 项候选规则）",
        )
        return {
            "sandbox_result": sandbox_result.model_dump(),
            "budget_preview": (
                compute_budget_summary(preview_bundle, operator_key=op_key)
                if actor.is_admin
                else compute_member_space_budget(
                    preview_bundle.member_rule_spaces.get(op_key)
                    or rule_store.get_member_space(op_key, actor.operator_name)
                )
            ),
            "mode_used": mode,
        }

    @api.post("/api/rule-agent/proposals")
    def submit_rule_proposal(inputs: RuleProposalCreatePayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)

        # V2.2 强门禁：方式 A（Word 批注）必须先完成沙盒同题重跑对比！
        all_l3 = all(op.target_scope == "l3" for op in inputs.operations)
        if not all_l3 and inputs.source_mode == "annotations" and inputs.sandbox_result is None:
            raise HTTPException(400, "方式 A（Word 批注）必须先完成「沙盒试跑对比」确认效果后，才可保存生效")

        diff_hunks = inputs.diff_hunks
        if inputs.source_mode == "direct_edit" and not diff_hunks and inputs.revised_body:
            diff_hunks = compute_script_diff_hunks(
                inputs.original_title, inputs.original_body,
                inputs.revised_title or inputs.original_title, inputs.revised_body,
            )

        # 普通成员：严格隔离，跑完沙盒确认后直接写入该成员自己的规则空间并仅对本人立即生效（绝不影响他人与全局）
        if not actor.is_admin:
            try:
                updated = rule_store.apply_member_operations(
                    op_key, actor.operator_name or actor.username or "成员", inputs.operations
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            proposal = proposal_store.create(RuleProposal(
                status="approved",
                source_mode=inputs.source_mode,
                proposer_name=actor.operator_name or actor.username or "成员",
                proposer_username=actor.username,
                proposer_key=op_key,
                reviewed_by="自动生效（仅本人隔离空间）",
                review_note="普通成员独立规则空间生效，不影响其他成员与全局基线",
                source_topic=inputs.source_topic,
                original_title=inputs.original_title,
                original_body=inputs.original_body,
                annotations=inputs.annotations,
                revised_title=inputs.revised_title,
                revised_body=inputs.revised_body,
                diff_hunks=diff_hunks,
                user_note=inputs.user_note,
                summary=inputs.summary or inputs.user_note[:60],
                operations=inputs.operations,
                conflict_report=inputs.conflict_report,
                agent_trace=inputs.agent_trace,
                sandbox_result=inputs.sandbox_result,
            ))
            log_action(
                actor, "save_personal_rule", started,
                title=inputs.summary or "沉淀我的隔离写稿规则",
                topic=inputs.source_topic,
                detail=f"{inputs.source_mode} | 仅本人隔离生效",
            )
            space = updated.member_rule_spaces[op_key]
            return {
                "applied_directly": True,
                "scope": "member_isolated",
                "active_version": updated.active_version,
                "proposal": proposal.model_dump(),
                "budget": compute_member_space_budget(space),
            }

        try:
            rule_store.preview_operations(inputs.operations, operator_key=op_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if all_l3:
            updated = rule_store.save_personal_rules(op_key, inputs.operations)
            log_action(
                actor, "save_personal_rule", started,
                title=inputs.summary or "更新个人写作偏好",
                topic=inputs.source_topic,
                detail=inputs.user_note[:200],
            )
            return {
                "applied_directly": True,
                "scope": "l3",
                "active_version": updated.active_version,
                "budget": compute_budget_summary(updated, operator_key=op_key),
            }

        if inputs.publish_immediately and actor.is_admin:
            updated = rule_store.apply_and_publish(
                inputs.operations,
                operator_name=actor.operator_name or "管理员",
                summary=inputs.summary or inputs.user_note[:60],
                operator_key=op_key,
            )
            proposal = proposal_store.create(RuleProposal(
                status="approved",
                source_mode=inputs.source_mode,
                proposer_name=actor.operator_name or "管理员",
                proposer_username=actor.username,
                proposer_key=op_key,
                reviewed_by=actor.operator_name or "管理员",
                review_note="管理员确认后直接发布生效",
                source_topic=inputs.source_topic,
                original_title=inputs.original_title,
                original_body=inputs.original_body,
                annotations=inputs.annotations,
                revised_title=inputs.revised_title,
                revised_body=inputs.revised_body,
                diff_hunks=diff_hunks,
                user_note=inputs.user_note,
                summary=inputs.summary,
                operations=inputs.operations,
                conflict_report=inputs.conflict_report,
                agent_trace=inputs.agent_trace,
                sandbox_result=inputs.sandbox_result,
                style_pack_id=inputs.style_pack_id or DEFAULT_STYLE_PACK_ID,
            ))
            log_action(
                actor, "publish_rule", started,
                title=inputs.summary or f"发布规则 v{updated.active_version}",
                topic=inputs.source_topic,
                detail=f"v{updated.active_version} | {inputs.source_mode} | 直接发布",
            )
            return {
                "applied_directly": True,
                "scope": "global",
                "active_version": updated.active_version,
                "proposal": proposal.model_dump(),
                "budget": compute_budget_summary(updated, operator_key=op_key),
            }

        proposal = proposal_store.create(RuleProposal(
            status="pending_approval",
            source_mode=inputs.source_mode,
            proposer_name=actor.operator_name or actor.client_ip or "成员",
            proposer_username=actor.username,
            proposer_key=op_key,
            source_topic=inputs.source_topic,
            original_title=inputs.original_title,
            original_body=inputs.original_body,
            annotations=inputs.annotations,
            revised_title=inputs.revised_title,
            revised_body=inputs.revised_body,
            diff_hunks=diff_hunks,
            user_note=inputs.user_note,
            summary=inputs.summary or inputs.user_note[:60],
            operations=inputs.operations,
            conflict_report=inputs.conflict_report,
            agent_trace=inputs.agent_trace,
            sandbox_result=inputs.sandbox_result,
        ))
        return {
            "applied_directly": False,
            "proposal": proposal.model_dump(),
        }

    @api.get("/api/rules/proposals")
    def list_rule_proposals(request: Request, status: ProposalStatus | None = None):
        require_rule_admin(request)
        return {"proposals": [p.model_dump() for p in proposal_store.list(status=status)]}

    @api.post("/api/rules/proposals/{proposal_id}/approve")
    def approve_rule_proposal(proposal_id: str, request: Request, inputs: RuleProposalReviewPayload | None = None):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        proposal = proposal_store.get(proposal_id)
        if proposal is None:
            raise HTTPException(404, "找不到该规则提案")
        if proposal.status != "pending_approval":
            raise HTTPException(400, f"该提案当前状态为 {proposal.status}，无法重复审批")
        try:
            updated = rule_store.apply_and_publish(
                proposal.operations,
                operator_name=actor.operator_name or "管理员",
                summary=proposal.summary or f"批准提案 {proposal_id}",
                operator_key=proposal.proposer_key,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        reviewed = proposal_store.update_status(
            proposal_id,
            "approved",
            reviewed_by=actor.operator_name or "管理员",
            review_note=(inputs.note.strip() if inputs else ""),
        )
        log_action(
            actor, "publish_rule", started,
            title=proposal.summary or f"批准提案 v{updated.active_version}",
            topic=proposal.source_topic,
            detail=f"v{updated.active_version} | {proposal.source_mode} | 提案人：{proposal.proposer_name}",
        )
        return {
            "proposal": reviewed.model_dump(),
            "active_version": updated.active_version,
            "budget": compute_budget_summary(updated, operator_key=_operator_key(actor)),
        }

    @api.post("/api/rules/proposals/{proposal_id}/reject")
    def reject_rule_proposal(proposal_id: str, request: Request, inputs: RuleProposalReviewPayload | None = None):
        actor = require_rule_admin(request)
        proposal = proposal_store.get(proposal_id)
        if proposal is None:
            raise HTTPException(404, "找不到该规则提案")
        reviewed = proposal_store.update_status(
            proposal_id,
            "rejected",
            reviewed_by=actor.operator_name or "管理员",
            review_note=(inputs.note.strip() if inputs else "管理员已驳回"),
        )
        return {"proposal": reviewed.model_dump()}

    @api.get("/api/rules/versions")
    def list_rule_versions(request: Request):
        require_rule_admin(request)
        bundle = rule_store.load()
        versions = [
            {
                "version": v.version,
                "created_at": v.created_at,
                "operator_name": v.operator_name,
                "summary": v.summary,
                "l1_count": len([r for r in v.snapshot.l1_global_rules if r.enabled]),
                "ban_words_count": (
                    len(v.snapshot.ban_word_lists.written_jargon)
                    + len(v.snapshot.ban_word_lists.unexplained_jargon)
                    + len(v.snapshot.ban_word_lists.prompt_example_echo)
                ),
            }
            for v in reversed(bundle.version_history)
        ]
        return {"active_version": bundle.active_version, "versions": versions}

    @api.post("/api/rules/rollback/{version}")
    def rollback_rule_version(version: int, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            restored = rule_store.rollback(version, operator_name=actor.operator_name or "管理员")
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(
            actor, "rollback_rule", started,
            title=f"回滚写稿规则至 v{version}",
            detail=f"新生效版本 v{restored.active_version}",
        )
        return {
            "active_version": restored.active_version,
            "rolled_back_to": version,
            "budget": compute_budget_summary(restored, operator_key=_operator_key(actor)),
        }

    @api.patch("/api/rules/l1/{rule_id}")
    def toggle_l1_rule(rule_id: str, inputs: L1RuleTogglePayload, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            updated = rule_store.toggle_l1_rule(rule_id, inputs.enabled, operator_name=actor.operator_name or "管理员")
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(
            actor, "publish_rule", started,
            title=f"{'启用' if inputs.enabled else '停用'}全局规则 {rule_id}",
            detail=f"v{updated.active_version}",
        )
        return {"active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    @api.delete("/api/rules/l1/{rule_id}")
    def delete_l1_rule(rule_id: str, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        updated = rule_store.delete_l1_rule(rule_id, operator_name=actor.operator_name or "管理员")
        log_action(actor, "publish_rule", started, title=f"删除全局规则 {rule_id}", detail=f"v{updated.active_version}")
        return {"active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    @api.delete("/api/rules/ban-words")
    def delete_ban_word(inputs: BanWordRemovePayload, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        updated = rule_store.remove_ban_word(inputs.list_name, inputs.word, operator_name=actor.operator_name or "管理员")
        log_action(
            actor, "publish_rule", started,
            title=f"移除 0-Token 词表词条：{inputs.word}",
            detail=f"v{updated.active_version}",
        )
        return {"active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    def _launch_batch_job(
        *,
        actor: ActorContext,
        topic: str,
        architecture_ids: list[str],
        target_countries: list[str],
        target_schools: list[str],
        target_audience: str,
        style_profile_id: str | None,
        hot_news_context: HotNewsContext | None,
        mode: Mode,
        style_pack_id: str | None = None,
        traffic_mode: TrafficMode = "pure_organic",
        ip_profile_id: str | None = None,
        on_complete: Any = None,
    ) -> dict[str, Any]:
        resolved_mode = _mode(mode)
        pack = resolve_pack(style_pack_id)
        op_key = _operator_key(actor)
        profile = ip_profiles.resolve_or_default(
            ip_profile_id,
            operator_key=op_key,
            is_admin=actor.is_admin,
            default_profile_id=STUDY_ABROAD_IP_PROFILE_ID,
        )
        effective_audience = (target_audience or "").strip() or profile.target_audience
        effective_countries = target_countries if profile.industry == "study_abroad" else []
        effective_schools = target_schools if profile.industry == "study_abroad" else []
        ip_ctx = profile.to_prompt_context()
        provider_name = resolve_llm_provider_name()
        active_model = _active_model(provider_name) if resolved_mode == "live" else "mock"
        unique_archs = list(dict.fromkeys(architecture_ids))
        valid_arch_ids = {a.id for a in pack.patterns.architectures}
        if pack.pack_id == DEFAULT_STYLE_PACK_ID:
            valid_arch_ids |= set(arch_names.keys())
        invalid_archs = [aid for aid in unique_archs if aid not in valid_arch_ids]
        if invalid_archs:
            raise HTTPException(
                400,
                f"风格包「{pack.display_name}」不包含叙事架构：{'、'.join(invalid_archs)}",
            )
        job_id = str(uuid4())
        items = [
            BatchItemState(architecture_id=aid, architecture_name=resolve_arch_name(aid, pack))
            for aid in unique_archs
        ]
        job = BatchJobState(
            job_id=job_id,
            topic=topic,
            mode_used=resolved_mode,
            active_model=active_model,
            style_pack_id=pack.pack_id,
            style_pack_name=pack.display_name,
            format_type=pack.manifest.format_type,
            items=items,
        )
        with batch_lock:
            _prune_batch_jobs(batch_jobs)
            batch_jobs[job_id] = job

        shared_research_lock = Lock()
        research_tracker = UsageTracker()
        shared_research_box: dict[str, Any] = {"bundle": None, "tracker": research_tracker}
        active_rule_bundle = rule_store.load()

        def get_shared_research() -> Any:
            with shared_research_lock:
                if shared_research_box["bundle"] is None:
                    base_engine = _engine(
                        kb, resolved_mode, repo, usage_tracker=research_tracker,
                        rule_bundle=active_rule_bundle,
                        style_profile_id=style_profile_id,
                        operator_key=op_key,
                        style_pack=pack,
                    )
                    base_req = TopicRequest(
                        topic=topic,
                        target_countries=effective_countries,
                        target_schools=effective_schools,
                        target_audience=effective_audience,
                        preferred_architecture=unique_archs[0],
                        style_profile_id=style_profile_id,
                        style_pack_id=pack.pack_id,
                        traffic_mode=traffic_mode,
                        hot_news_context=hot_news_context,
                        ip_profile_id=profile.profile_id,
                        industry=profile.industry,
                        ip_context=ip_ctx,
                    )
                    shared_research_box["bundle"] = base_engine.researcher.research(base_req)
                return shared_research_box["bundle"]

        completion_notified = {"done": False}

        def maybe_notify_complete() -> None:
            if on_complete is None:
                return
            final_snapshot = None
            with batch_lock:
                if job.is_finished and not completion_notified["done"]:
                    completion_notified["done"] = True
                    final_snapshot = job.to_dict()
            if final_snapshot is not None:
                try:
                    on_complete(final_snapshot)
                except Exception:
                    logging.getLogger(__name__).exception("批量任务完成回调执行失败")

        def run_arch(item: BatchItemState):
            with batch_lock:
                item.status = "running"
                item.started_at = time.perf_counter()
                item.stage = "正在检索资料"

            def on_stage(stage_text: str):
                with batch_lock:
                    item.stage = stage_text

            item_tracker = UsageTracker()
            try:
                shared_research = get_shared_research()
                item_tracker.merge(shared_research_box["tracker"], divisor=len(unique_archs))
                engine = _engine(
                    kb, resolved_mode, repo, usage_tracker=item_tracker,
                    rule_bundle=active_rule_bundle,
                    style_profile_id=style_profile_id,
                    operator_key=op_key,
                    style_pack=pack,
                )
                req_obj = TopicRequest(
                    topic=topic,
                    target_countries=effective_countries,
                    target_schools=effective_schools,
                    target_audience=effective_audience,
                    preferred_architecture=item.architecture_id,
                    style_profile_id=style_profile_id,
                    style_pack_id=pack.pack_id,
                    traffic_mode=traffic_mode,
                    hot_news_context=hot_news_context,
                    ip_profile_id=profile.profile_id,
                    industry=profile.industry,
                    ip_context=ip_ctx,
                )
                result = engine.run_direct(
                    req_obj,
                    precomputed_research=shared_research,
                    progress_callback=on_stage,
                )
                body_text = result.final_draft.body.strip()
                paragraphs = _body_to_paragraphs(body_text)
                conv_id = getattr(engine.provider, "conversation_id", None)
                findings = _findings_from_research(result.research, resolved_mode)
                script_payload = {
                    "cost_usage": item_tracker.summary().model_dump(),
                    "title": result.final_draft.title.strip() or topic.strip(),
                    "body": body_text,
                    "architecture_id": result.router.architecture_id,
                    "architecture_name": result.router.architecture_name,
                    "style_pack_id": pack.pack_id,
                    "style_pack_name": pack.display_name,
                    "format_type": pack.manifest.format_type,
                    "conversation_id": conv_id,
                    "mode_used": resolved_mode,
                    "active_model": active_model,
                    "paragraphs": [p.model_dump() for p in paragraphs],
                    "official_findings": [f.model_dump() for f in findings],
                    "critic_report": result.critic_report.model_dump(),
                }
                log_action(actor, "generate_script", item.started_at, title=script_payload["title"],
                           topic=topic, script_body=body_text,
                           architecture_id=item.architecture_id, usage=script_payload["cost_usage"])
                with batch_lock:
                    item.script = script_payload
                    item.status = "done"
                    item.stage = "已完成"
                    item.finished_at = time.perf_counter()
            except Exception as exc:
                log_action(actor, "generate_script", item.started_at, title=topic,
                           architecture_id=item.architecture_id, usage=item_tracker.summary().model_dump(),
                           status="error", detail=str(exc))
                with batch_lock:
                    item.status = "error"
                    item.stage = "生成失败"
                    item.error = str(exc)
                    item.finished_at = time.perf_counter()
            finally:
                maybe_notify_complete()

        for item in items:
            batch_pool.submit(run_arch, item)

        with batch_lock:
            return job.to_dict()

    @api.post("/api/generate-batch")
    def start_generate_batch(inputs: GenerateBatch, request: Request):
        return _launch_batch_job(
            actor=extract_actor(request, accounts),
            topic=inputs.topic,
            architecture_ids=inputs.architecture_ids,
            target_countries=inputs.target_countries,
            target_schools=inputs.target_schools,
            target_audience=inputs.target_audience,
            style_profile_id=inputs.style_profile_id,
            style_pack_id=inputs.style_pack_id,
            traffic_mode=inputs.traffic_mode,
            ip_profile_id=inputs.ip_profile_id,
            hot_news_context=inputs.hot_news_context,
            mode=inputs.mode,
        )

    @api.get("/api/generate-batch/{job_id}")
    def get_generate_batch(job_id: str):
        with batch_lock:
            job = batch_jobs.get(job_id)
            if job is None:
                raise HTTPException(404, "找不到该生成任务")
            return job.to_dict()

    @api.post("/api/revise-script")
    def revise_script(inputs: ReviseScript, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        mode = _mode(inputs.mode)
        pack = resolve_pack(inputs.style_pack_id)
        profile = ip_profiles.resolve_or_default(
            inputs.ip_profile_id,
            operator_key=op_key,
            is_admin=actor.is_admin,
            default_profile_id=STUDY_ABROAD_IP_PROFILE_ID,
        )
        ip_ctx = profile.to_prompt_context()
        active_rules = rule_store.load()
        with _model_errors(mode):
            token = _CURRENT_RULE_CONTEXT.set((active_rules, op_key, pack))
            ip_token = _CURRENT_IP_CONTEXT.set((profile.industry, ip_ctx))
            try:
                new_title, new_body, next_conv, cost_usage = _revise_full_script(inputs, kb, mode)
            finally:
                _CURRENT_IP_CONTEXT.reset(ip_token)
                _CURRENT_RULE_CONTEXT.reset(token)
        paragraphs = _body_to_paragraphs(new_body)
        report = ScriptCritic(kb, rule_bundle=active_rules).evaluate(
            ScriptDraftInput(title=new_title, body=new_body),
            style_pack=pack,
            domain_mode=profile.industry,
            extra_forbidden_terms=ip_ctx.get("forbidden_terms"),
        )
        log_action(actor, "revise_script", started, title=new_title,
                   script_body=new_body,
                   architecture_id=inputs.architecture_id or "", usage=cost_usage, detail=inputs.instruction[:200])
        return {
            "title": new_title,
            "body": new_body,
            "style_pack_id": pack.pack_id,
            "style_pack_name": pack.display_name,
            "format_type": pack.manifest.format_type,
            "conversation_id": next_conv,
            "cost_usage": cost_usage,
            "mode_used": mode,
            "paragraphs": paragraphs,
            "critic_report": report,
        }

    @api.post("/api/prepare-hooks")
    def prepare(inputs: Prepare, request: Request):
        mode = _mode(inputs.mode)
        pack = resolve_pack(inputs.style_pack_id)
        actor = extract_actor(request, accounts)
        profile = ip_profiles.resolve_or_default(
            inputs.ip_profile_id,
            operator_key=_operator_key(actor),
            is_admin=actor.is_admin,
            default_profile_id=STUDY_ABROAD_IP_PROFILE_ID,
        )
        payload = inputs.model_dump(exclude={"mode"})
        payload["style_pack_id"] = pack.pack_id
        payload["ip_profile_id"] = profile.profile_id
        payload["industry"] = profile.industry
        payload["ip_context"] = profile.to_prompt_context()
        payload["target_audience"] = (inputs.target_audience or "").strip() or profile.target_audience
        if profile.industry != "study_abroad":
            payload["target_countries"] = []
            payload["target_schools"] = []
        topic_req = PreferredTopic(**payload)
        with _model_errors(mode):
            tracker = UsageTracker()
            engine = _engine(kb, mode, repo, usage_tracker=tracker, style_pack=pack)
            research, router = engine.prepare_hooks(topic_req)
        if topic_req.preferred_hook_id or topic_req.preferred_bridge_id:
            ranked = sorted(router.hook_options, reverse=True, key=lambda h: (
                int(h.hook_type_id == topic_req.preferred_hook_id) + int(h.bridge_type_id == topic_req.preferred_bridge_id)
            ))
            router.hook_options = [h.model_copy(update={"option_id": letter})
                                   for letter, h in zip(("A", "B", "C"), ranked)]
        sid = str(uuid4())
        conv_id = getattr(engine.provider, "conversation_id", None)
        with batch_lock:
            while len(sessions) >= _MAX_RETAINED_SESSIONS:
                sessions.pop(next(iter(sessions)))
            session = sessions[sid] = Session(mode, topic_req, research, router, conversation_id=conv_id)
        kb_refs = (
            repo.retrieve_fact_references(inputs.topic, inputs.target_countries, inputs.target_schools)
            if profile.industry == "study_abroad" else []
        )
        return dict(session_id=sid, mode_used=mode, recommended_arch_id=router.architecture_id,
                    style_pack_id=pack.pack_id, style_pack_name=pack.display_name,
                    ip_profile_id=profile.profile_id, industry=profile.industry,
                    cost_usage=tracker.summary().model_dump(),
                    kb_references=kb_refs,
                    recommended_arch_name=router.architecture_name, routing_rationale=router.routing_rationale,
                    official_findings=_findings(session), conflicts_found=[
                        c.model_dump(include={"field_name", "local_value", "official_live_value", "resolution_rule"})
                        for c in research.conflicts_found
                    ], hook_options=[dict(**h.model_dump(), full_opening_text=_opening(h)) for h in router.hook_options])

    @api.post("/api/generate")
    def generate(inputs: Generate, request: Request):
        started = time.perf_counter()
        mode = _mode(inputs.mode)
        session = sessions.get(inputs.session_id or "")
        pack = resolve_pack(inputs.style_pack_id or (session.request.style_pack_id if session else None))
        actor = extract_actor(request, accounts)
        profile = ip_profiles.resolve_or_default(
            inputs.ip_profile_id or (session.request.ip_profile_id if session else None),
            operator_key=_operator_key(actor),
            is_admin=actor.is_admin,
            default_profile_id=STUDY_ABROAD_IP_PROFILE_ID,
        )
        active_rules = rule_store.load()
        with _model_errors(mode):
            conv_id = session.conversation_id if session else None
            tracker = UsageTracker()
            engine = _engine(
                kb, mode, repo, conversation_id=conv_id, usage_tracker=tracker,
                rule_bundle=active_rules, style_profile_id=inputs.style_profile_id,
                operator_key=_operator_key(actor), style_pack=pack,
            )
            if (session is None or mode != session.mode
                    or inputs.architecture_id not in (None, session.router.architecture_id)
                    or session.request.style_pack_id != pack.pack_id
                    or session.request.ip_profile_id != profile.profile_id):
                topic_request = TopicRequest(
                    topic=inputs.topic,
                    target_countries=inputs.target_countries if profile.industry == "study_abroad" else [],
                    target_schools=inputs.target_schools if profile.industry == "study_abroad" else [],
                    target_audience=(inputs.target_audience or "").strip() or profile.target_audience,
                    preferred_architecture=inputs.architecture_id,
                    style_profile_id=inputs.style_profile_id,
                    style_pack_id=pack.pack_id,
                    traffic_mode=inputs.traffic_mode,
                    ip_profile_id=profile.profile_id,
                    industry=profile.industry,
                    ip_context=profile.to_prompt_context(),
                )
                research, router = engine.prepare_hooks(topic_request)
                session = Session(mode, topic_request, research, router,
                                  conversation_id=getattr(engine.provider, "conversation_id", None))
            result = engine.generate_from_hook(session.request, session.research, session.router,
                                               inputs.selected_hook_option_id)
        paragraphs = _paragraphs(result, inputs)
        final = result.final_draft.model_copy(update={"body": _body(paragraphs)})
        cost_usage = tracker.summary().model_dump()
        log_action(actor, "generate_script", started, title=final.title or inputs.topic,
                   topic=inputs.topic, script_body=final.body,
                   architecture_id=session.router.architecture_id, usage=cost_usage)
        return dict(title=final.title, architecture_id=session.router.architecture_id,
                    style_pack_id=pack.pack_id, style_pack_name=pack.display_name,
                    format_type=pack.manifest.format_type,
                    ip_profile_id=profile.profile_id, industry=profile.industry,
                    cost_usage=cost_usage,
                    architecture_name=session.router.architecture_name, mode_used=mode,
                    revision_rounds=result.revision_rounds, paragraphs=paragraphs,
                    official_findings=_findings(session),
                    critic_report=ScriptCritic(kb, rule_bundle=active_rules).evaluate(
                        final, style_pack=pack, traffic_mode=session.request.traffic_mode,
                        domain_mode=session.request.industry,
                        extra_forbidden_terms=(session.request.ip_context or {}).get("forbidden_terms"),
                    ))

    @api.post("/api/rewrite-paragraph")
    def rewrite(inputs: Rewrite, request: Request):
        started = time.perf_counter()
        mode = _mode(inputs.mode)
        item = next((p for p in inputs.paragraphs if p.id == inputs.target_paragraph_id), None)
        if item is None:
            raise HTTPException(404, "找不到目标段落")
        if item.locked:
            raise HTTPException(400, "已锁定开头受保护，请先解锁再修改")
        item.text, cost_usage = _rewrite_text(item, inputs, kb, mode)
        report = ScriptCritic(kb).evaluate(ScriptDraftInput(title=inputs.title, body=_body(inputs.paragraphs)))
        log_action(extract_actor(request, accounts), "revise_script", started, title=inputs.title,
                   script_body=_body(inputs.paragraphs),
                   usage=cost_usage, detail=inputs.instruction[:200])
        return dict(paragraphs=inputs.paragraphs, rewritten_paragraph_id=item.id, mode_used=mode,
                    critic_report=report, cost_usage=cost_usage)

    @api.post("/api/check-redlines")
    def check(inputs: Check) -> CriticReport:
        pack = resolve_pack(inputs.style_pack_id)
        return evaluate_script(
            ScriptDraftInput(title=inputs.title or "未命名口播稿", body=inputs.body),
            kb,
            rule_bundle=rule_store.load(),
            style_pack=pack,
            traffic_mode=inputs.traffic_mode,
        )

    @api.post("/api/export/docx")
    def export(inputs: Export, request: Request):
        started = time.perf_counter()
        pack = resolve_pack(inputs.style_pack_id)
        report = check(Check(title=inputs.title, body=_body(inputs.paragraphs), style_pack_id=pack.pack_id))
        filename = quote((inputs.title or "口播稿") + ".docx", safe="")
        document = _document(inputs, report, style_pack=pack)
        log_action(extract_actor(request, accounts), "export_docx", started, title=inputs.title,
                   topic=inputs.topic, script_body=_body(inputs.paragraphs),
                   architecture_id=inputs.architecture_id)
        return Response(document,
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

    @api.get("/api/history")
    def history(request: Request) -> list[StoredScriptRecord]:
        actor = extract_actor(request, accounts)
        all_records = HistoryStore(history_path).list_scripts()
        if actor.is_admin:
            return all_records
        op_key = _operator_key(actor)
        return [r for r in all_records if r.ownerKey == op_key]

    @api.post("/api/history")
    def save(record: StoredScriptRecord, request: Request) -> StoredScriptRecord:
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        store = HistoryStore(history_path)
        existing = store.get_script(record.id)
        if existing is not None and not actor.is_admin and existing.ownerKey != op_key:
            raise HTTPException(403, "无权修改其他成员的历史文稿")
        stamped = record.model_copy(update={
            "ownerKey": existing.ownerKey if (existing and existing.ownerKey) else op_key,
            "ownerName": existing.ownerName if (existing and existing.ownerName) else (actor.operator_name or actor.username or "成员"),
        })
        saved = store.upsert_script(stamped)
        log_action(actor, "save_script", started, title=saved.title,
                   topic=saved.topic, script_body=_body(saved.paragraphs),
                   architecture_id=saved.architectureId, detail=f"V{saved.currentVersion}")
        return saved

    @api.delete("/api/history/{script_id}")
    def delete(script_id: str, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        store = HistoryStore(history_path)
        prior = store.get_script(script_id)
        if prior is None:
            raise HTTPException(404, "找不到历史文稿")
        if not actor.is_admin and prior.ownerKey != op_key:
            raise HTTPException(403, "无权删除其他成员的历史文稿")
        store.delete_script(script_id)
        log_action(actor, "delete_script", started, title=prior.title if prior else script_id,
                   topic=prior.topic if prior else "", script_body=_body(prior.paragraphs) if prior else "",
                   architecture_id=prior.architectureId if prior else "")
        return {"deleted": True}

    def _mcp_revise_script(
        *,
        title: str,
        body: str,
        instruction: str,
        style_profile_id: str | None,
        mode: str,
        rule_bundle: Any,
        operator_key: str,
    ) -> tuple[str, str, str | None, dict[str, Any]]:
        token = _CURRENT_RULE_CONTEXT.set((rule_bundle, operator_key, resolve_pack(None)))
        try:
            return _revise_full_script(
                ReviseScript(title=title, body=body, instruction=instruction, style_profile_id=style_profile_id, mode=mode),
                kb,
                mode,
            )
        finally:
            _CURRENT_RULE_CONTEXT.reset(token)

    def _mcp_poll_batch(job_id: str) -> dict[str, Any]:
        with batch_lock:
            job = batch_jobs.get(job_id)
            if job is None:
                raise ValueError(f"找不到批量生成任务：{job_id}")
            return job.to_dict()

    mcp_server, mcp_asgi_app = build_mcp_server(
        kb=kb,
        repo=repo,
        rule_store=rule_store,
        proposal_store=proposal_store,
        hot_news_store=hot_news_store,
        audit=audit,
        accounts=accounts,
        history_path=history_path,
        guard=resolved_mcp_guard,
        make_engine=_engine,
        resolve_mode=_mode,
        resolve_provider_name=resolve_llm_provider_name,
        resolve_active_model=_active_model,
        revise_script_fn=_mcp_revise_script,
        start_batch_fn=_launch_batch_job,
        poll_batch_fn=_mcp_poll_batch,
        body_to_paragraphs=_body_to_paragraphs,
        findings_from_research=_findings_from_research,
        log_action=log_action,
    )
    mcp_server_ref["server"] = mcp_server
    api.mount("/mcp", mcp_asgi_app)

    return api


app = create_app()


def main():
    uvicorn.run(app, host="127.0.0.1", port=8000)
