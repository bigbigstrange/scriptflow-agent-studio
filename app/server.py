"""口播文稿引擎的本地 HTTP 接口（Antigravity 官方 CLI + Gemini 4 Neon 主力架构）。"""

import concurrent.futures
import hashlib
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from urllib.parse import quote
from types import SimpleNamespace
from uuid import uuid4

import uvicorn
from docx import Document
from docx.shared import Pt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.account_store import AccountStore
from app.assets_loader import ArchitectureId, KnowledgeBase, load_knowledge_base
from app.audit_store import (
    MEMBER_SESSION_COOKIE, SESSION_TTL, ActorContext, AuditAction, AuditStore,
    extract_actor, SessionStore, extract_api_key_from_headers, verify_mcp_api_key,
)
from app.task_store import TaskStore
from app.legacy import COMPANY, Claim, CompanyClaim, LegacyRegistry
from app.workspace import AccessJournal, MaterialStore, MaterialInput, Review, digest
from app.enterprise_kb.models import (
    CardUpdateInput,
    PolicyUpdateInput,
    ProcessingMode,
    SearchBudgetUpdateInput,
    Volatility,
)
from app.enterprise_kb.parser import ParseError
from app.enterprise_kb.service import EnterpriseKBService
from app.disassembly_studio import (
    DisassemblyStudioManager, FunASRQueueService, PublishStylePackOverrides,
)
from app.exporter import _add_table, _SCORE_COLUMNS, append_formatted_script_lines
from app.history_store import ClaimWarning, HistoryStore, KnowledgeSource, StoredOfficialFinding, StoredParagraph, StoredScriptRecord
from app.hot_news import HotNewsContext, HotNewsFetcher, HotNewsStore
from app.ip_profile_store import (
    INDUSTRY_PRESETS, GENERAL_IP_PROFILE_ID,
    IPProfileCreatePayload, IPProfileStore, IPProfileUpdatePayload,
)
from app.kb_repository import KBSubmission, MAX_UPLOAD_BYTES, LocalKBRepository, file_revision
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
from app.style_packs import PUBLIC_PACKS, DEFAULT_STYLE_PACK_ID, FORMAT_LABELS, StylePack, StylePackRegistry


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

Mode = Literal["auto", "live", "mock"]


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
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,96}$")
    architecture_ids: list[str] = Field(min_length=1)
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    hot_news_context: HotNewsContext | None = None


class ReviseScript(BaseModel):
    job_id: str | None = None
    script_id: str | None = None
    title: str = ""
    body: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    architecture_id: str | None = None
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    ip_profile_id: str | None = None
    conversation_id: str | None = None
    mode: Mode = "auto"


class RuleSource(BaseModel):
    job_id: str | None = None
    script_id: str | None = None
    ip_profile_id: str | None = None
    architecture_id: str | None = None


class RuleExtractPayload(RuleSource):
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


class RuleSandboxRerunPayload(RuleSource):
    topic: str = Field(min_length=2)
    target_countries: list[str] = Field(default_factory=list)
    target_schools: list[str] = Field(default_factory=list)
    target_audience: str = "留学申请学生及家长"
    architecture_id: str = "onion_four_layers"
    style_profile_id: str | None = None
    style_pack_id: str | None = None
    operations: list[RuleOperation] = Field(min_length=1)
    mode: Mode = "auto"


class RuleProposalCreatePayload(RuleSource):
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
    script_id: str | None = None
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
    job_id: str | None = None
    script_id: str | None = None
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
    scope: tuple = ()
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
    attempt: int = 1
    interrupted: bool = False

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
            "attempt": self.attempt,
            "interrupted": self.interrupted,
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
    scope: tuple = ()
    ip_profile_id: str = ""
    style_pack_id: str = DEFAULT_STYLE_PACK_ID
    style_pack_name: str = ""
    format_type: str = "solo_teleprompter"
    items: list[BatchItemState] = field(default_factory=list)
    created_at: float = field(default_factory=time.perf_counter)
    submitted_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="microseconds"))
    parameters: dict = field(default_factory=dict)
    rules_version: int = 0
    config_version: str = ""

    @classmethod
    def restore(cls, raw):
        return cls(**{**raw, "scope": tuple(raw["scope"]), "created_at": time.perf_counter(),
                      "items": [BatchItemState(**item) for item in raw["items"]]})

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
            "submitted_at": self.submitted_at,
            "ip_profile_id": self.ip_profile_id,
            "rules_version": self.rules_version,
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
    return actor.account_id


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
        raise HTTPException(502, detail="AI 模型调用暂时不可用，请稍后重试") from exc


def _clean_official_summary(raw: str, fallback: str = "") -> str:
    """将联网检索可能夹带的 JSON 行（含被偏移截断的碎片）清洗为干净可读中文摘要。"""
    text = (raw or "").strip()
    if not text:
        return fallback
    cleaned_parts: list[str] = []
    for line in text.splitlines():
        item = line.strip()
        if not item:
            continue
        if item.startswith("{"):
            extracted = ""
            try:
                obj = json.loads(item)
                if isinstance(obj, dict):
                    extracted = str(obj.get("summary") or obj.get("value") or "").strip()
            except ValueError:
                m_sum = re.search(r'"summary"\s*:\s*"([^"]+)', item)
                m_val = re.search(r'"value"\s*:\s*"([^"]+)', item)
                extracted = (m_sum.group(1) if m_sum else (m_val.group(1) if m_val else "")).strip()
            if extracted:
                item = extracted
            else:
                continue
        item = item.strip('",} ')
        if item and item not in cleaned_parts:
            cleaned_parts.append(item)
    return "；".join(cleaned_parts) or fallback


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
        domain=e.domain, url=e.url, summary=_clean_official_summary(e.snippet, e.title),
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
               socialdatax_collector_factory: Any = None,
               allow_self_review: bool | None = None) -> FastAPI:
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
    anchor = next((p for p in (accounts_path, history_path, kb_dir, rules_path, audit_path,
                               ip_profiles_path, style_packs_dir, disassembly_jobs_path,
                               proposals_path, hot_news_path, mcp_guard_path) if p is not None), None)
    accounts = AccountStore(accounts_path or (anchor.parent / "accounts.json" if anchor else None))
    api.state.accounts = accounts
    sessions_auth = SessionStore(accounts)
    if allow_self_review is None:
        allow_self_review = os.getenv("SCRIPTGEN_ALLOW_SELF_REVIEW", "1").lower() in {"true", "1"}
    legacy = LegacyRegistry(accounts.path.parent)
    root = accounts.path.parent / "workspaces"
    spaces = {}
    space_lock = Lock()

    def space_for(actor: ActorContext):
        team = actor.team_id
        if not team or not actor.account_id:
            raise HTTPException(401, "请先登录")
        with space_lock:
            if team not in spaces:
                base = root / digest(team)

                def path(override, name):
                    return override if team == "default" and override is not None else base / name

                packs = StylePackRegistry(path(style_packs_dir, "packs"), include_public=True)
                studio = DisassemblyStudioManager(
                    registry=packs, jobs_path=path(disassembly_jobs_path, "jobs.json"),
                    creator_kb_dir=path(creator_kb_dir, "creators"),
                    asr_service=FunASRQueueService(path(asr_cache_dir, "asr")),
                    collector_factory=socialdatax_collector_factory,
                )
                repo = LocalKBRepository(path(kb_dir, "kb"))
                spaces[team] = SimpleNamespace(
                    base=base, packs=packs, studio=studio, tasks=TaskStore(base / "tasks.sqlite3"),
                    rules=DynamicRuleStore(path(rules_path, "rules.json")),
                    proposals=RuleProposalStore(path(proposals_path, "proposals.json")),
                    audit=AuditStore(path(audit_path, "audit.json")),
                    journal=AccessJournal(base / "access"),
                    profiles=IPProfileStore(path(ip_profiles_path, "profiles.json")),
                    repo=repo,
                    materials=MaterialStore(base / "materials.json", repo),
                    kb_v2=EnterpriseKBService(base, team, repo),
                    history=HistoryStore(path(history_path, "history.json"), seed_if_empty=False),
                )
            return spaces[team]

    public_paths = {"/api/health", "/api/auth/me", "/api/auth/member-login", "/api/auth/switch-member"}

    @api.middleware("http")
    async def workspace_boundary(request: Request, call_next):
        path = request.url.path.rstrip("/")
        if path == "/mcp" or path.startswith("/mcp/"):
            return await call_next(request)
        actor = request.state.actor = sessions_auth.identify(request)
        service_export = (path == "/api/export/docx" and not actor.authenticated_member
                          and verify_mcp_api_key(extract_api_key_from_headers(request.headers)))
        if service_export:
            actor = request.state.actor = service_actor
        protected = path not in public_paths
        if actor.authenticated_member:
            request.state.space = space_for(actor)
        status = 500
        try:
            if protected and not actor.authenticated_member:
                response = JSONResponse({"detail": "请先登录团队账号"}, status_code=401)
            elif protected and request.headers.get("x-workspace-account", actor.account_id) != actor.account_id:
                response = JSONResponse({"detail": "账号已切换，请刷新页面"}, status_code=409)
            else:
                response = await call_next(request)
                if protected and not service_export and sessions_auth.identify(request) != actor:
                    response = JSONResponse({"detail": "登录已失效"}, status_code=401)
            status = response.status_code
            response.headers["Cache-Control"] = "private, no-store"
            return response
        finally:
            if actor.authenticated_member and protected:
                route = getattr(request.scope.get("route"), "path", "unknown")
                ids = ",".join(str(x)[:80] for x in request.path_params.values())
                if request.url.query:
                    ids += "#" + digest(request.url.query)[:16]
                request.state.space.journal.record(
                    actor, request.method + " " + route,
                    getattr(request.state, "resource", ids or "list"), status,
                )

    hot_news_store = HotNewsStore(hot_news_path, fetcher=hot_news_fetcher)
    resolved_mcp_guard = mcp_guard if mcp_guard is not None else McpCostGuard(mcp_guard_path)
    kb: KnowledgeBase = load_knowledge_base()
    kb = kb.model_copy(update={"persona_and_cases": kb.persona_and_cases.model_copy(update={"real_cases": []})})
    countries = kb.facts.countries
    arch_names = {a.id: a.name for a in kb.xiaolin.architectures}
    sessions: dict[str, Session] = {}
    batch_jobs: dict[str, BatchJobState] = {}
    batch_lock = Lock()
    batch_max_workers = _resolve_batch_max_workers()
    batch_pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=batch_max_workers, thread_name_prefix="scriptgen-batch"
    )

    def resolve_pack(actor: ActorContext, pack_id: str | None) -> StylePack:
        target = (pack_id or "").strip() or DEFAULT_STYLE_PACK_ID
        for pack in space_for(actor).packs.list_packs(operator_key=actor.account_id, is_admin=False):
            if pack.pack_id == target:
                return pack
        raise HTTPException(404, "风格不存在或未授权")

    def resolve_ip(actor: ActorContext, profile_id: str | None):
        profile = space_for(actor).profiles.get_profile(
            profile_id or GENERAL_IP_PROFILE_ID, operator_key=actor.account_id, is_admin=False,
        )
        if not profile:
            raise HTTPException(404, "IP 不存在或已撤权，请重新选择")
        return profile.model_copy(update={"knowledge_notes": "", "allowed_account_ids": []})

    def rule_key(actor, profile):
        # 缺省账号空间仅对应通用 IP，其他 IP 不继承其样本和词表。
        if not profile or profile.profile_id == GENERAL_IP_PROFILE_ID:
            return actor.account_id
        return f"{actor.account_id}:{profile.profile_id}"

    def my_rule_key(request):
        actor = request.state.actor
        return rule_key(actor, resolve_ip(actor, request.query_params.get("ip_profile_id")))

    def writing_rules(actor: ActorContext, profile=None, bundle=None):
        bundle = bundle or space_for(actor).rules.load()
        key = rule_key(actor, profile)
        return bundle.model_copy(update={
            name: {k: v for k, v in getattr(bundle, name).items() if k == key}
            for name in ("member_rule_spaces", "l3_personal_rules")
        } | {"version_history": []})

    def scope_of(actor, profile, evidence):
        return (actor.team_id, actor.account_id, actor.membership_version,
                profile.profile_id, profile.access_version, evidence.version)

    def team_evidence(actor: ActorContext, ip_id: str):
        sp = space_for(actor)
        legacy_ev = sp.materials.evidence(actor, ip_id)
        return sp.kb_v2.evidence_for(ip_id, legacy_evidence=legacy_ev)

    def validate_scope(actor, scope, pack_id):
        if actor.team_id != ":service":
            member = accounts.get_account(actor.account_id)
            if not member or not member.enabled or member.team_id != actor.team_id or member.updated_at != scope[2]:
                raise HTTPException(403, "成员资格已变更")
        profile = resolve_ip(actor, scope[3])
        resolve_pack(actor, pack_id)
        evidence = team_evidence(actor, profile.profile_id)
        if scope[:5] != scope_of(actor, profile, evidence)[:5] or not evidence.permits(scope[5]):
            raise HTTPException(403, "授权已变更，请重新生成")

    def resolve_arch_name(architecture_id: str, pack: StylePack | None = None) -> str:
        if not architecture_id:
            return ""
        if pack is not None:
            arch = pack.get_architecture(architecture_id)
            if arch is not None:
                return arch.name
        return arch_names.get(architecture_id, architecture_id)

    def log_action(actor: ActorContext, action: AuditAction, started: float, *,
                   architecture_id: str = "", usage: dict | None = None, **fields):
        try:
            costs = {key: usage[key] for key in ("cost_cny", "cost_usd", "input_tokens",
                     "output_tokens", "thoughts_tokens") if usage and key in usage}
            space_for(actor).audit.record(actor, action, elapsed_seconds=time.perf_counter() - started,
                         architecture_id=architecture_id, architecture_name=resolve_arch_name(architecture_id),
                         **costs, **fields)
        except Exception:
            logging.getLogger(__name__).exception("操作审计写入失败")

    def require_kb_admin(request: Request) -> ActorContext:
        actor = extract_actor(request, accounts)
        if not actor.is_admin:
            raise HTTPException(403, "仅管理员可访问或管理知识库")
        return actor

    def library_overview(request):
        space = request.state.space
        overview = space.repo.list_overview()
        linked = {(m["file_id"], m["revision"]): m for m in space.materials.originals(request.state.actor)
                  if m.get("file_id")}
        for category in overview.categories:
            for file in category.files:
                file.revision = file_revision(space.repo.resolve_file(file.file_id))
                material = linked.get((file.file_id, file.revision))
                if material:
                    file.approval = {k: material.get(k) for k in ("id", "status", "expires", "version")}
        return overview

    @api.post("/api/kb/submit")
    def submit_file(inputs: KBSubmission, request: Request):
        actor = require_kb_admin(request)
        space = request.state.space
        key = digest(inputs.file_id + "\0" + inputs.revision)
        request.state.resource = key
        try:
            title, text, manual = space.repo.submission(inputs)
            return space.materials.create(actor, text, title, key=key, file_id=inputs.file_id,
                                          revision=inputs.revision, manual=manual, rejected_version=inputs.rejected_version)
        except FileNotFoundError as exc:
            raise HTTPException(404, "找不到文件") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.get("/api/kb/download")
    def download_file(file_id: str, revision: str, request: Request):
        require_kb_admin(request)
        try:
            path = request.state.space.repo.resolve_file(file_id)
            data = path.read_bytes()
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(404, "未找到文件") from exc
        if hashlib.sha256(data).hexdigest() != revision:
            raise HTTPException(409, "原件已变更，请刷新")
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(path.name),
            "X-Content-Type-Options": "nosniff",
        })

    @api.get("/api/kb/categories")
    @api.post("/api/kb/sync")
    def kb_overview(request: Request):
        require_kb_admin(request)
        return library_overview(request)

    @api.get("/api/kb/document")
    def kb_document(request: Request, category_id: str, relative_path: str):
        require_kb_admin(request)
        try:
            return request.state.space.repo.read_document_preview(category_id, relative_path, max_chars=32000)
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
            item = request.state.space.repo.save_uploaded_file(category_id, subfolder, file.filename or "",
                                           file.file.read(MAX_UPLOAD_BYTES + 1))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "upload_kb", started, title=item.name,
                   detail=f"{item.category_id}/{item.relative_path}")
        return {"uploaded": item, "overview": library_overview(request)}

    @api.get("/api/kb/search")
    def kb_search(request: Request, q: str = "", category_id: str | None = None, limit: int = 30):
        require_kb_admin(request)
        try:
            hits = request.state.space.repo.search_documents(q, category_id=category_id, limit=limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"query": q, "hits": hits}

    # ---------- 企业知识库 V2 接口（极简 3-Tab：知识资产卡片 / 省额度官网核验 / 双路混合选材试跑） ----------

    class KBProcessRequest(BaseModel):
        file_ids: list[str] = Field(min_length=1, max_length=50)
        hint_kind: str = ""
        processing_mode: ProcessingMode | None = None
        sync: bool = False

    class KBMergeCardsRequest(BaseModel):
        card_ids: list[str] = Field(min_length=2, max_length=10)

    class KBDisableFileRequest(BaseModel):
        file_id: str = Field(min_length=1, max_length=500)

    class KBOfficialRegisterRequest(BaseModel):
        url: str = Field(min_length=10, max_length=700)
        hint_focus: str = Field(default="", max_length=120)
        volatility: Volatility | None = None

    class KBVerifyCardRequest(BaseModel):
        url: str = Field(default="", max_length=700)

    class KBVerifyBatchRequest(BaseModel):
        card_ids: list[str] = Field(min_length=1, max_length=20)

    class KBEnableBatchRequest(BaseModel):
        card_ids: list[str] = Field(min_length=1, max_length=300)

    @api.get("/api/kb/v2/dashboard")
    def kb_v2_dashboard(request: Request):
        require_kb_admin(request)
        return request.state.space.kb_v2.dashboard()

    @api.get("/api/kb/v2/cards")
    def kb_v2_list_cards(
        request: Request,
        kind: str = "",
        status: str = "",
        file_id: str = "",
        industry: str = "",
        q: str = "",
        limit: int = 300,
    ):
        require_kb_admin(request)
        cards = request.state.space.kb_v2.store.list_cards(
            kind=kind, status=status, file_id=file_id, industry=industry, query=q, limit=limit,
        )
        return {"cards": [c.model_dump() for c in cards], "total": len(cards)}

    @api.put("/api/kb/v2/cards/{card_id}")
    def kb_v2_update_card(request: Request, card_id: str, body: CardUpdateInput):
        actor = require_kb_admin(request)
        try:
            card = request.state.space.kb_v2.store.update_card(card_id, body, actor.account_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"card": card.model_dump(), "stats": request.state.space.kb_v2.store.stats()}

    @api.post("/api/kb/v2/cards/merge")
    def kb_v2_merge_cards(request: Request, body: KBMergeCardsRequest):
        actor = require_kb_admin(request)
        try:
            card = request.state.space.kb_v2.store.merge_cards(body.card_ids, actor.account_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"card": card.model_dump(), "stats": request.state.space.kb_v2.store.stats()}

    @api.post("/api/kb/v2/files/process")
    def kb_v2_process_files(request: Request, body: KBProcessRequest):
        actor = require_kb_admin(request)
        svc = request.state.space.kb_v2
        try:
            if body.sync and len(body.file_ids) == 1:
                result = svc.process_file_sync(
                    body.file_ids[0],
                    hint_kind=body.hint_kind,
                    processing_mode=body.processing_mode,
                    account_id=actor.account_id,
                )
                return {"mode": "sync", **result, "stats": svc.store.stats()}
            queued = svc.enqueue_files(
                body.file_ids,
                hint_kind=body.hint_kind,
                processing_mode=body.processing_mode,
                account_id=actor.account_id,
            )
            return {"mode": "async", "queued": queued}
        except (FileNotFoundError, KeyError) as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, ParseError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/api/kb/v2/files/disable")
    def kb_v2_disable_file(request: Request, body: KBDisableFileRequest):
        actor = require_kb_admin(request)
        disabled = request.state.space.kb_v2.store.disable_file_cards(body.file_id, actor.account_id)
        return {"disabled": disabled, "stats": request.state.space.kb_v2.store.stats()}

    @api.put("/api/kb/v2/policy")
    def kb_v2_update_policy(request: Request, body: PolicyUpdateInput):
        actor = require_kb_admin(request)
        policy, disabled = request.state.space.kb_v2.store.update_policy(actor.account_id, body)
        return {"policy": policy.model_dump(), "disabled_cards": disabled, "stats": request.state.space.kb_v2.store.stats()}

    @api.put("/api/kb/v2/search-budget")
    def kb_v2_update_search_budget(request: Request, body: SearchBudgetUpdateInput):
        actor = require_kb_admin(request)
        budget = request.state.space.kb_v2.store.update_search_budget(actor.account_id, body.daily_limit, body.monthly_limit)
        return {"search_budget": budget.model_dump()}

    @api.post("/api/kb/v2/official/register")
    def kb_v2_register_official(request: Request, body: KBOfficialRegisterRequest):
        actor = require_kb_admin(request)
        try:
            src = request.state.space.kb_v2.register_official(
                body.url, hint_focus=body.hint_focus, volatility=body.volatility, account_id=actor.account_id,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"source": src.model_dump(), "stats": request.state.space.kb_v2.store.stats()}

    @api.post("/api/kb/v2/official/{source_id}/refresh")
    def kb_v2_refresh_official(request: Request, source_id: str):
        actor = require_kb_admin(request)
        try:
            src, outcome = request.state.space.kb_v2.refresh_official(source_id, force=True, account_id=actor.account_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"source": src.model_dump(), "outcome": outcome, "stats": request.state.space.kb_v2.store.stats()}

    @api.delete("/api/kb/v2/official/{source_id}")
    def kb_v2_revoke_official(request: Request, source_id: str):
        actor = require_kb_admin(request)
        try:
            src = request.state.space.kb_v2.revoke_official(source_id, actor.account_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"source": src.model_dump(), "stats": request.state.space.kb_v2.store.stats()}

    @api.post("/api/kb/v2/cards/{card_id}/verify")
    def kb_v2_verify_card(request: Request, card_id: str, body: KBVerifyCardRequest | None = None):
        actor = require_kb_admin(request)
        try:
            result = request.state.space.kb_v2.verify_card_one_click(
                card_id, custom_url=(body.url if body else ""), account_id=actor.account_id,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            **result,
            "stats": request.state.space.kb_v2.store.stats(),
            "search_budget": request.state.space.kb_v2.store.get_search_budget().model_dump(),
        }

    @api.post("/api/kb/v2/cards/enable-batch")
    def kb_v2_enable_batch(request: Request, body: KBEnableBatchRequest):
        actor = require_kb_admin(request)
        svc = request.state.space.kb_v2
        enabled = svc.enable_cards_batch(body.card_ids, account_id=actor.account_id)
        return {
            "enabled": len(enabled),
            "stats": svc.store.stats(),
        }

    @api.post("/api/kb/v2/cards/verify-batch")
    def kb_v2_verify_batch(request: Request, body: KBVerifyBatchRequest):
        actor = require_kb_admin(request)
        svc = request.state.space.kb_v2
        ok, failed = 0, []
        for cid in body.card_ids:
            try:
                svc.verify_card_one_click(cid, account_id=actor.account_id)
                ok += 1
            except Exception as exc:
                failed.append({"card_id": cid, "error": str(exc)})
        return {
            "verified": ok,
            "failed": failed,
            "stats": svc.store.stats(),
            "search_budget": svc.store.get_search_budget().model_dump(),
        }

    @api.get("/api/ip-profiles")
    def list_ip_profiles(request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        profiles = request.state.space.profiles.list_profiles(operator_key=op_key, is_admin=actor.is_admin)
        return {
            "profiles": [
                dict(**p.model_dump(mode="json", exclude=set() if actor.is_admin or p.owner_key == op_key
                                    else {"knowledge_notes", "allowed_account_ids"}),
                     can_use=p.is_builtin or p.owner_key == op_key or op_key in p.allowed_account_ids,
                     can_edit=p.owner_key == op_key)
                for p in profiles
            ],
            "industries": list(INDUSTRY_PRESETS),
        }

    @api.post("/api/ip-profiles")
    def create_ip_profile(inputs: IPProfileCreatePayload, request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            created = request.state.space.profiles.create_profile(inputs, owner_key=op_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"profile": created.model_dump(mode="json")}

    @api.patch("/api/ip-profiles/{profile_id}")
    def update_ip_profile(profile_id: str, inputs: IPProfileUpdatePayload, request: Request):
        actor = extract_actor(request, accounts)
        op_key = _operator_key(actor)
        try:
            updated = request.state.space.profiles.update_profile(profile_id, inputs, operator_key=op_key, is_admin=False)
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
            deleted = request.state.space.profiles.delete_profile(profile_id, operator_key=op_key, is_admin=False)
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
            cases_count=len(kb.get_cases()), member_login_required=True,
            **extract_actor(request, accounts).model_dump(),
        )

    @api.get("/api/auth/me")
    def auth_me(request: Request):
        return dict(**extract_actor(request, accounts).model_dump(), member_login_required=True)

    @api.post("/api/auth/member-login")
    def member_login(inputs: MemberLogin, request: Request, response: Response):
        member = accounts.authenticate(inputs.username, inputs.password)
        if member is None:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        sessions_auth.revoke(request)
        response.set_cookie(MEMBER_SESSION_COOKIE, sessions_auth.issue(member),
                            httponly=True, samesite="strict", secure=request.url.scheme == "https",
                            path="/", max_age=SESSION_TTL)
        return dict(role=member.role, is_admin=member.role == "admin", username=member.username,
                    account_id=member.id, team_id=member.team_id, membership_version=member.updated_at,
                    client_ip=request.state.actor.client_ip,
                    operator_name=member.display_name, authenticated_member=True, member_login_required=True)

    @api.post("/api/auth/switch-member")
    def switch_member(request: Request, response: Response):
        sessions_auth.revoke(request)
        response.delete_cookie(MEMBER_SESSION_COOKIE, path="/")
        return dict(role="member", is_admin=False, client_ip=request.state.actor.client_ip,
                    operator_name="", authenticated_member=False, member_login_required=True)

    def team_members(actor):
        return [member for member in accounts.list_accounts() if member.team_id == actor.team_id]

    def check_recipients(actor, ids):
        if not set(ids).issubset({m.id for m in team_members(actor) if m.enabled}):
            raise HTTPException(404, "授权对象不存在或已停用")

    @api.put("/api/ip-profiles/{profile_id}/grants")
    def grant_ip(profile_id: str, account_ids: list[str], request: Request, version: int | None = None):
        actor = require_kb_admin(request)
        check_recipients(actor, account_ids)
        try:
            return request.state.space.profiles.grant(profile_id, account_ids, version)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError:
            raise HTTPException(404, "未找到可授权的 IP")

    @api.get("/api/legacy")
    def list_legacy(request: Request):
        return legacy.listing(request.state.actor)

    @api.post("/api/legacy/company")
    def share_legacy(inputs: CompanyClaim, request: Request):
        actor = request.state.actor
        if not legacy.permitted(actor):
            raise HTTPException(403, "仅指定迁移负责人可共享旧资料")
        request.state.resource = ",".join(inputs.keys)
        try:
            return legacy.share_company(request.state.space, actor.team_id, actor.account_id, inputs)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "部分资料未写入，请刷新后核对并继续") from exc

    @api.get("/api/legacy/{key}")
    def preview_legacy(key: str, request: Request):
        return legacy.preview(request.state.actor, key)

    @api.post("/api/legacy/{key}/claim")
    def assign_legacy(key: str, inputs: Claim, request: Request):
        try:
            return legacy.assign(request.state.actor, request.state.space, accounts, key, inputs)
        except OSError as exc:
            raise HTTPException(503, "写入失败，请刷新清单，核对归属后继续入库") from exc
        except ValueError as exc:
            raise HTTPException(409, "旧数据与现有记录冲突，未覆盖") from exc

    @api.post("/api/materials")
    def create_material(inputs: MaterialInput, request: Request):
        try:
            item = request.state.space.materials.create(request.state.actor, inputs.original, inputs.title)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        request.state.resource = item["id"]
        return item

    @api.get("/api/materials")
    def materials(request: Request):
        return request.state.space.materials.originals(request.state.actor)

    @api.get("/api/materials/counts")
    def material_counts(request: Request):
        actor = require_kb_admin(request)
        inbox = legacy.listing(actor)
        return {"pending": sum(row["status"] == "pending" for row in request.state.space.materials.originals(actor)),
                "unclaimed": sum(not (row["assignment"] or {}).get("done") for row in inbox["entries"])
                if inbox["manager"] else 0}

    @api.get("/api/materials/policy")
    def review_policy(request: Request):
        return {"allow_self": allow_self_review}

    @api.put("/api/materials/{material_id}/review")
    def review_material(material_id: str, inputs: Review, request: Request):
        actor = require_kb_admin(request)
        if inputs.status == "approved":
            if not inputs.snippet.strip() or (not inputs.company_wide and (not inputs.account_ids or not inputs.ip_ids)):
                raise HTTPException(400, "请提供经脱敏的片段、使用人和授权 IP")
            if inputs.company_wide and (inputs.account_ids or inputs.ip_ids):
                raise HTTPException(400, "全公司引用不能同时指定个人或 IP")
            if not inputs.company_wide:
                check_recipients(actor, inputs.account_ids)
            for ip_id in inputs.ip_ids:
                profile = request.state.space.profiles.get_profile(ip_id)
                if not profile:
                    raise HTTPException(404, "IP 不存在")
                if not profile.is_builtin and not set(inputs.account_ids).issubset(
                        {profile.owner_key, *profile.allowed_account_ids}):
                    raise HTTPException(400, "所选成员尚无权使用该 IP，请先分配 IP")
        try:
            return request.state.space.materials.review(material_id, inputs, actor, allow_self=allow_self_review)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError:
            raise HTTPException(404, "资料不存在")

    @api.get("/api/materials/search")
    def search_materials(ip_id: str, q: str, request: Request):
        actor = request.state.actor
        profile = resolve_ip(actor, ip_id)
        return request.state.space.materials.evidence(actor, profile.profile_id).retrieve_fact_snippets(q, [], [], browsing=True)

    def require_member_admin(request: Request):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅管理员可管理成员账号")

    @api.get("/api/admin/members", dependencies=[Depends(require_member_admin)])
    def list_members(request: Request):
        return {"members": [member.model_dump() for member in team_members(request.state.actor)]}

    @api.post("/api/admin/members", dependencies=[Depends(require_member_admin)])
    def create_member(inputs: MemberCreate, request: Request):
        try:
            return accounts.create_account(inputs.username, inputs.display_name.strip() or inputs.username,
                                           inputs.password, inputs.enabled, role=inputs.role, team_id=request.state.actor.team_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.put("/api/admin/members/{account_id}", dependencies=[Depends(require_member_admin)])
    def update_member(account_id: str, inputs: MemberUpdate, request: Request):
        actor = request.state.actor
        if account_id not in {m.id for m in team_members(actor)}:
            raise HTTPException(404, "成员账号不存在")
        if account_id == actor.account_id or account_id == legacy.policy().get("manager_id"):
            raise HTTPException(403, "不能在此更改自己或迁移负责人的账号")
        try:
            return accounts.update_account(account_id, **inputs.model_dump(exclude_unset=True))
        except KeyError as exc:
            raise HTTPException(404, "成员账号不存在") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.delete("/api/admin/members/{account_id}", dependencies=[Depends(require_member_admin)])
    def delete_member(account_id: str, request: Request):
        actor = request.state.actor
        if account_id not in {m.id for m in team_members(actor)}:
            raise HTTPException(404, "成员账号不存在")
        if account_id == actor.account_id or account_id == legacy.policy().get("manager_id"):
            raise HTTPException(403, "不能在此更改自己或迁移负责人的账号")
        if accounts.delete_account(account_id) is None:
            raise HTTPException(404, "成员账号不存在")
        return {"deleted": True, "id": account_id}

    @api.get("/api/audit/logs")
    def audit_logs(request: Request, date_from: str | None = None, date_to: str | None = None,
                   operator: str | None = None, action: str | None = None, limit: int = 200):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅本团队管理员可查看操作记录与费用统计")
        return request.state.space.audit.query(date_from, date_to, operator, action, limit)

    @api.get("/api/audit/logs/{record_id}")
    def audit_log_detail(record_id: str, request: Request):
        if not extract_actor(request, accounts).is_admin:
            raise HTTPException(403, "仅本团队管理员可查看操作记录与费用统计")
        record = request.state.space.audit.get_record(record_id)
        if record is None:
            raise HTTPException(404, "找不到该条操作记录")
        return dict(**record.model_dump(), has_content=False)

    @api.get("/api/audit/access")
    def access_logs(request: Request, account_id: str = "", resource: str = "",
                    date_from: str = "", date_to: str = ""):
        require_member_admin(request)
        return request.state.space.journal.query(account_id, resource, date_from, date_to)

    @api.get("/api/hot-news")
    def get_hot_news(auto_fetch: bool = True):
        return hot_news_store.get_today_feed(auto_fetch=auto_fetch).model_dump()

    @api.post("/api/hot-news/refresh")
    def refresh_hot_news():
        return hot_news_store.refresh_today_feed().model_dump()

    @api.get("/api/style-packs")
    def list_style_packs(request: Request):
        actor = extract_actor(request, accounts)
        packs = request.state.space.packs.list_packs(
            operator_key=_operator_key(actor),
            is_admin=actor.is_admin,
        )
        return {
            "default_pack_id": DEFAULT_STYLE_PACK_ID,
            "style_packs": [pack.to_api_summary() for pack in packs],
        }

    def require_disassembly_actor(request: Request) -> ActorContext:
        return request.state.actor

    @api.delete("/api/style-packs/{pack_id}")
    def delete_style_pack_endpoint(pack_id: str, request: Request):
        actor = require_disassembly_actor(request)
        op_key = _operator_key(actor)
        started = time.perf_counter()
        try:
            existing = request.state.space.packs.find_pack(pack_id)
            if pack_id in PUBLIC_PACKS or (existing and existing.manifest.owner_key != op_key):
                raise PermissionError("只能删除本人创建的风格")
            deleted = request.state.space.studio.delete_style_pack(pack_id, operator_key=op_key, is_admin=actor.is_admin)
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
                for p in request.state.space.packs.list_packs(operator_key=op_key, is_admin=actor.is_admin)
            ],
        }

    @api.get("/api/disassembly/handbooks")
    def list_creator_handbooks(request: Request):
        actor = require_disassembly_actor(request)
        items = request.state.space.studio.list_handbooks(operator_key=_operator_key(actor), is_admin=actor.is_admin)
        return {"handbooks": [item.model_dump(mode="json") for item in items]}

    @api.get("/api/disassembly/handbooks/{pack_id}")
    def read_creator_handbook(pack_id: str, request: Request):
        actor = require_disassembly_actor(request)
        try:
            return request.state.space.studio.read_handbook(pack_id, operator_key=_operator_key(actor), is_admin=actor.is_admin)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    @api.get("/api/disassembly/jobs")
    def list_disassembly_jobs(request: Request):
        actor = require_disassembly_actor(request)
        jobs = request.state.space.studio.list_jobs(operator_key=_operator_key(actor), is_admin=actor.is_admin)
        return {
            "jobs": [job.model_dump(mode="json") for job in jobs],
            "asr_queue": {k: v for k, v in request.state.space.studio.asr_service.status().items() if k == "max_workers"},
            "socialdatax_configured": bool(os.getenv("SOCIALDATAX_API_KEY", "").strip()),
        }

    @api.get("/api/disassembly/jobs/{job_id}")
    def get_disassembly_job(job_id: str, request: Request):
        actor = require_disassembly_actor(request)
        job = request.state.space.studio.get_job(job_id, operator_key=_operator_key(actor), is_admin=actor.is_admin)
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
            job = request.state.space.studio.start_url_job(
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
            if not request.state.space.studio.get_job(job_id, operator_key=op_key, is_admin=False):
                raise HTTPException(404, "找不到本人拆解任务")
            job, pack = request.state.space.studio.publish_job(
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
                for p in request.state.space.packs.list_packs(operator_key=op_key, is_admin=actor.is_admin)
            ],
        }

    @api.delete("/api/disassembly/jobs/{job_id}")
    def delete_disassembly_job(job_id: str, request: Request):
        actor = require_disassembly_actor(request)
        try:
            deleted = request.state.space.studio.delete_job(
                job_id,
                operator_key=_operator_key(actor),
                is_admin=False,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        if not deleted:
            raise HTTPException(404, "找不到该拆解任务")
        return {"deleted": True, "job_id": job_id}

    @api.get("/api/meta")
    def meta(request: Request):
        actor = extract_actor(request, accounts)
        active_rules = request.state.space.rules.load()
        packs = request.state.space.packs.list_packs(
            operator_key=_operator_key(actor),
            is_admin=False,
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
        op_key = my_rule_key(request)
        bundle = request.state.space.rules.load()
        if not actor.is_admin:
            my_space = request.state.space.rules.get_member_space(op_key, actor.operator_name)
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
            "pending_proposals_count": len(request.state.space.proposals.list(status="pending_approval")),
        }

    @api.get("/api/rules/my")
    def get_my_rules(request: Request):
        actor = extract_actor(request, accounts)
        op_key = my_rule_key(request)
        space = request.state.space.rules.get_member_space(op_key, actor.operator_name)
        my_proposals = [
            p.model_dump()
            for p in request.state.space.proposals.list()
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
        op_key = my_rule_key(request)
        try:
            request.state.space.rules.toggle_member_rule(op_key, rule_id, inputs.enabled)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"{'启用' if inputs.enabled else '停用'}我的规则 {rule_id}")
        space = request.state.space.rules.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.delete("/api/rules/my/ban-words")
    def delete_my_ban_word(inputs: BanWordRemovePayload, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = my_rule_key(request)
        try:
            request.state.space.rules.remove_member_ban_word(op_key, inputs.list_name, inputs.word)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"移除个人禁用词：{inputs.word}")
        space = request.state.space.rules.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.delete("/api/rules/my/{rule_id}")
    def delete_my_rule(rule_id: str, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = my_rule_key(request)
        try:
            request.state.space.rules.delete_member_rule(op_key, rule_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "save_personal_rule", started, title=f"删除我的规则 {rule_id}")
        space = request.state.space.rules.get_member_space(op_key, actor.operator_name)
        return {"ok": True, "budget": compute_member_space_budget(space)}

    @api.get("/api/rules/admin/members")
    def admin_list_member_rules(request: Request):
        require_rule_admin(request)
        spaces = request.state.space.rules.list_member_spaces()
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
        if operator_key != request.state.actor.account_id:
            raise HTTPException(403, "不能修改他人个人规则")
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            request.state.space.rules.toggle_member_rule(operator_key, rule_id, inputs.enabled)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员{'启用' if inputs.enabled else '停用'}成员规则 {operator_key}/{rule_id}")
        return {"ok": True}

    @api.delete("/api/rules/admin/members/{operator_key}/rules/{rule_id}")
    def admin_delete_member_rule(operator_key: str, rule_id: str, request: Request):
        if operator_key != request.state.actor.account_id:
            raise HTTPException(403, "不能修改他人个人规则")
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            request.state.space.rules.delete_member_rule(operator_key, rule_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员删除成员规则 {operator_key}/{rule_id}")
        return {"ok": True}

    @api.delete("/api/rules/admin/members/{operator_key}/ban-words")
    def admin_delete_member_ban_word(operator_key: str, inputs: BanWordRemovePayload, request: Request):
        if operator_key != request.state.actor.account_id:
            raise HTTPException(403, "不能修改他人个人规则")
        started = time.perf_counter()
        actor = require_rule_admin(request)
        try:
            request.state.space.rules.remove_member_ban_word(operator_key, inputs.list_name, inputs.word)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        log_action(actor, "publish_rule", started, title=f"管理员移除成员禁用词 {operator_key}: {inputs.word}")
        return {"ok": True}

    @api.post("/api/rules/admin/members/{operator_key}/rules/{rule_id}/promote")
    def admin_promote_member_rule(operator_key: str, rule_id: str, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        if operator_key != actor.account_id:
            raise HTTPException(403, "成员须先提交团队审核")
        try:
            updated = request.state.space.rules.promote_member_rule_to_global(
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
        check_source(request, inputs)
        profile = resolve_ip(request.state.actor, inputs.ip_profile_id)
        resolve_pack(request.state.actor, inputs.style_pack_id)
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = rule_key(actor, profile)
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

        raw_bundle = writing_rules(actor, profile)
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
                local_kb_repo=None,
                mode=mode,  # type: ignore[arg-type]
            )
        check_source(request, inputs)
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
        check_source(request, inputs)
        profile = resolve_ip(request.state.actor, inputs.ip_profile_id)
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = rule_key(actor, profile)
        mode = _mode(inputs.mode)
        try:
            if actor.is_admin:
                preview_bundle = request.state.space.rules.preview_operations(inputs.operations, operator_key=op_key)
            else:
                preview_bundle = apply_operations_to_member_space(
                    request.state.space.rules.load(), op_key, actor.operator_name, inputs.operations
                )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        effective_style = inputs.style_profile_id
        if not effective_style:
            effective_style = next(
                (op.target_profile_id for op in inputs.operations if op.target_scope == "l2" and op.target_profile_id),
                None,
            )

        pack = resolve_pack(actor, inputs.style_pack_id)
        tracker = UsageTracker()
        with _model_errors(mode):
            engine = _engine(
                kb, mode, None, usage_tracker=tracker,
                rule_bundle=writing_rules(actor, profile, preview_bundle),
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
                ip_profile_id=profile.profile_id, industry=profile.industry,
                ip_context=profile.to_prompt_context(),
            )
            result = engine.run_direct(topic_req)
            check_source(request, inputs)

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
                    or request.state.space.rules.get_member_space(op_key, actor.operator_name)
                )
            ),
            "mode_used": mode,
        }

    @api.post("/api/rule-agent/proposals")
    def submit_rule_proposal(inputs: RuleProposalCreatePayload, request: Request):
        check_source(request, inputs)
        profile = resolve_ip(request.state.actor, inputs.ip_profile_id)
        resolve_pack(request.state.actor, inputs.style_pack_id)
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        op_key = rule_key(actor, profile)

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
                updated = request.state.space.rules.apply_member_operations(
                    op_key, f"{actor.operator_name} · {profile.name}", inputs.operations
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            proposal = request.state.space.proposals.create(RuleProposal(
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
            request.state.space.rules.preview_operations(inputs.operations, operator_key=op_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if all_l3:
            updated = request.state.space.rules.save_personal_rules(op_key, inputs.operations)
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
            updated = request.state.space.rules.apply_and_publish(
                inputs.operations,
                operator_name=actor.operator_name or "管理员",
                summary=inputs.summary or inputs.user_note[:60],
                operator_key=op_key,
            )
            proposal = request.state.space.proposals.create(RuleProposal(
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

        proposal = request.state.space.proposals.create(RuleProposal(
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
        return {"proposals": [p.model_dump() for p in request.state.space.proposals.list(status=status)]}

    @api.post("/api/rules/proposals/{proposal_id}/approve")
    def approve_rule_proposal(proposal_id: str, request: Request, inputs: RuleProposalReviewPayload | None = None):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        proposal = request.state.space.proposals.get(proposal_id)
        if proposal is None:
            raise HTTPException(404, "找不到该规则提案")
        if proposal.status != "pending_approval":
            raise HTTPException(400, f"该提案当前状态为 {proposal.status}，无法重复审批")
        try:
            updated = request.state.space.rules.apply_and_publish(
                proposal.operations,
                operator_name=actor.operator_name or "管理员",
                summary=proposal.summary or f"批准提案 {proposal_id}",
                operator_key=proposal.proposer_key,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        reviewed = request.state.space.proposals.update_status(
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
        proposal = request.state.space.proposals.get(proposal_id)
        if proposal is None:
            raise HTTPException(404, "找不到该规则提案")
        reviewed = request.state.space.proposals.update_status(
            proposal_id,
            "rejected",
            reviewed_by=actor.operator_name or "管理员",
            review_note=(inputs.note.strip() if inputs else "管理员已驳回"),
        )
        return {"proposal": reviewed.model_dump()}

    @api.get("/api/rules/versions")
    def list_rule_versions(request: Request):
        require_rule_admin(request)
        bundle = request.state.space.rules.load()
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
            restored = request.state.space.rules.rollback(version, operator_name=actor.operator_name or "管理员")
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
            updated = request.state.space.rules.toggle_l1_rule(rule_id, inputs.enabled, operator_name=actor.operator_name or "管理员")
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
        updated = request.state.space.rules.delete_l1_rule(rule_id, operator_name=actor.operator_name or "管理员")
        log_action(actor, "publish_rule", started, title=f"删除全局规则 {rule_id}", detail=f"v{updated.active_version}")
        return {"active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    @api.delete("/api/rules/ban-words")
    def delete_ban_word(inputs: BanWordRemovePayload, request: Request):
        started = time.perf_counter()
        actor = require_rule_admin(request)
        updated = request.state.space.rules.remove_ban_word(inputs.list_name, inputs.word, operator_name=actor.operator_name or "管理员")
        log_action(
            actor, "publish_rule", started,
            title=f"移除 0-Token 词表词条：{inputs.word}",
            detail=f"v{updated.active_version}",
        )
        return {"active_version": updated.active_version, "budget": compute_budget_summary(updated)}

    def load_job(actor, job_id):
        # 调用方持有 batch_lock。内存仅作热缓存，持久化记录按团队隔离。
        job = batch_jobs.get(job_id)
        if job is not None:
            return job if job.scope[0] == actor.team_id else None
        raw = space_for(actor).tasks.get(job_id)
        return BatchJobState.restore(raw) if raw else None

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
        request_id: str | None = None,
        retry: tuple[str, str, int] | None = None,
    ) -> dict[str, Any]:
        resolved_mode = _mode(mode)
        pack = resolve_pack(actor, style_pack_id)
        profile = resolve_ip(actor, ip_profile_id)
        op_key = rule_key(actor, profile)
        repo = team_evidence(actor, profile.profile_id)
        scope = scope_of(actor, profile, repo)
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
        parameters = GenerateBatch(
            topic=topic, architecture_ids=unique_archs, target_countries=target_countries,
            target_schools=target_schools, target_audience=target_audience,
            style_profile_id=style_profile_id, style_pack_id=pack.pack_id, traffic_mode=traffic_mode,
            hot_news_context=hot_news_context, mode=mode, ip_profile_id=profile.profile_id,
        )
        active_rule_bundle = writing_rules(actor, profile)
        tasks = space_for(actor).tasks
        config = digest(pack.model_dump_json() + active_rule_bundle.model_dump_json() + active_model)
        job_id = str(uuid4())
        items = [
            BatchItemState(architecture_id=aid, architecture_name=resolve_arch_name(aid, pack))
            for aid in unique_archs
        ]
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
        if repo.files and not retry:
            finder = LiveOfficialResearcher(kb, local_kb_repo=repo)
            targets = finder.detect_countries_and_schools(base_req) if profile.industry == "study_abroad" else ([], [])
            refs = finder.local_references(base_req, *targets)
            scope = (*scope[:5], repo.version_for(r.relative_path for r in refs))
            repo = repo.restrict(scope[5])
        job = BatchJobState(
            scope=scope, ip_profile_id=profile.profile_id,
            parameters=parameters.model_dump(mode="json", exclude={"request_id"}),
            rules_version=active_rule_bundle.active_version, config_version=config,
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
            if retry:
                previous_id, arch_id, attempt = retry
                previous = load_job(actor, previous_id)
                if not previous or previous.scope[:5] != scope[:5] or not repo.permits(previous.scope[5]):
                    raise HTTPException(403, "任务授权已变化")
                scope = previous.scope
                repo = repo.restrict(scope[5])
                item = next((i for i in previous.items if i.architecture_id == arch_id), None)
                if not item:
                    raise HTTPException(404, "任务中没有此篇稿件")
                if item.attempt > attempt:
                    return previous.to_dict()
                if not previous.is_finished or item.status != "error" or item.attempt != attempt:
                    raise HTTPException(409, "仅可重试已结束任务中失败的单篇")
                if previous.config_version != config:
                    raise HTTPException(409, "模型、风格或写稿规则已变化，请重新确认生成方案")
                job = previous
                replacement = BatchItemState(arch_id, item.architecture_name, attempt=attempt + 1)
                job = replace(previous, items=[replacement if old is item else old for old in previous.items])
                items = [replacement]
                tasks.save(asdict(job), False)
            else:
                try:
                    replay = tasks.reserve(asdict(job), request_id, digest(parameters.model_dump_json()))
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from exc
                if replay:
                    restored = BatchJobState.restore(replay)
                    validate_scope(actor, restored.scope, restored.style_pack_id)
                    return restored.to_dict()
            batch_jobs[job.job_id] = job

        shared_research_lock = Lock()
        research_tracker = UsageTracker()
        shared_research_box: dict[str, Any] = {"bundle": None, "tracker": research_tracker}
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
            def on_stage(stage_text: str):
                with batch_lock:
                    item.stage = stage_text

            item_tracker = UsageTracker()
            try:
                with batch_lock:
                    item.status = "running"
                    item.started_at = time.perf_counter()
                    item.stage = "正在检索资料"
                    tasks.save(asdict(job), False)
                validate_scope(actor, scope, pack.pack_id)
                shared_research = get_shared_research()
                validate_scope(actor, scope, pack.pack_id)
                item_tracker.merge(shared_research_box["tracker"], divisor=len(items))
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
                validate_scope(actor, scope, pack.pack_id)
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
                    "conversation_id": None,
                    "mode_used": resolved_mode,
                    "active_model": active_model,
                    "paragraphs": [p.model_dump() for p in paragraphs],
                    "knowledge_sources": repo.cited_sources(result.research, result.final_draft),
                    "claim_warnings": repo.claim_warnings(result.research, result.final_draft) if hasattr(repo, "claim_warnings") else [],
                    "official_findings": [f.model_dump() for f in findings],
                    "critic_report": result.critic_report.model_dump(),
                }
                log_action(actor, "generate_script", item.started_at, title=script_payload["title"],
                           topic=topic, script_body=body_text,
                           architecture_id=item.architecture_id, usage=script_payload["cost_usage"])
                result_item = replace(item, script=script_payload, status="done", stage="已完成",
                                      finished_at=time.perf_counter())
            except Exception as exc:
                log_action(actor, "generate_script", item.started_at, title=topic,
                           architecture_id=item.architecture_id, usage=item_tracker.summary().model_dump(),
                           status="error", detail=str(exc))
                message = exc.detail if isinstance(exc, HTTPException) else "生成失败，请重试"
                result_item = replace(item, status="error", stage="生成失败", error=message,
                                      finished_at=time.perf_counter())

            # 同一把锁内先提交，再对轮询及重试公开结果。
            with batch_lock:
                index = job.items.index(item)
                next_items = job.items.copy()
                next_items[index] = result_item
                snapshot = replace(job, items=next_items)
                try:
                    tasks.save(asdict(snapshot), snapshot.is_finished)
                except Exception:
                    logging.getLogger(__name__).exception("任务结果持久化失败")
                    job.items[index] = replace(item, status="error", interrupted=True, stage="存储中断",
                                               error="写入失败，可能已计费，请核对后再重试",
                                               finished_at=time.perf_counter())
                else:
                    job.items[index] = result_item
            maybe_notify_complete()

        for item in items:
            batch_pool.submit(run_arch, item)

        with batch_lock:
            return job.to_dict()

    @api.post("/api/generate-batch")
    def start_generate_batch(inputs: GenerateBatch, request: Request):
        snapshot = _launch_batch_job(actor=request.state.actor, **dict(inputs))
        request.state.resource = snapshot["job_id"]
        return snapshot

    @api.get("/api/generate-batch")
    def recent_jobs(request: Request, before: str = "", team: bool = False):
        actor = request.state.actor
        if team and not actor.is_admin:
            raise HTTPException(403, "仅管理员可查看团队任务")
        rows = request.state.space.tasks.recent(None if team else actor.account_id, before, 51)
        result = []
        for raw in rows[:50]:
            job = BatchJobState.restore(raw)
            mine = job.scope[1] == actor.account_id
            if mine:
                try:
                    validate_scope(actor, job.scope, job.style_pack_id)
                except HTTPException:
                    continue
            summary = job.to_dict()
            summary.pop("items")
            result.append(dict(**summary, mine=mine, owner_id=job.scope[1], total=len(job.items),
                               done=sum(i.status == "done" for i in job.items),
                               interrupted=any(i.interrupted for i in job.items)))
        return {"jobs": result, "before": rows[49]["submitted_at"] if len(rows) > 50 else ""}

    @api.get("/api/generate-batch/{job_id}")
    def get_generate_batch(job_id: str, request: Request):
        actor = request.state.actor
        with batch_lock:
            job = load_job(actor, job_id)
            if not job or not (actor.is_admin or job.scope[1] == actor.account_id):
                raise HTTPException(404, "找不到该生成任务")
            snapshot = job.to_dict()
        if job.scope[1] == actor.account_id:
            validate_scope(actor, job.scope, job.style_pack_id)
            snapshot["parameters"] = {**job.parameters, "mode": job.mode_used}
        return snapshot

    @api.post("/api/generate-batch/{job_id}/retry")
    def retry_item(job_id: str, architecture_id: str, attempt: int, request: Request):
        actor = request.state.actor
        with batch_lock:
            job = load_job(actor, job_id)
            if not job or job.scope[1] != actor.account_id:
                raise HTTPException(404, "找不到本人任务")
        validate_scope(actor, job.scope, job.style_pack_id)
        inputs = GenerateBatch.model_validate({**job.parameters, "mode": job.mode_used})
        return _launch_batch_job(actor=actor, retry=(job_id, architecture_id, attempt), **dict(inputs))

    @api.post("/api/revise-script")
    def revise_script(inputs: ReviseScript, request: Request):
        started = time.perf_counter()
        actor = extract_actor(request, accounts)
        check_source(request, inputs)
        inputs = inputs.model_copy(update={"conversation_id": None})
        mode = _mode(inputs.mode)
        pack = resolve_pack(actor, inputs.style_pack_id)
        profile = resolve_ip(actor, inputs.ip_profile_id)
        op_key = rule_key(actor, profile)
        repo = team_evidence(actor, profile.profile_id)
        scope = scope_of(actor, profile, repo)
        ip_ctx = profile.to_prompt_context()
        active_rules = writing_rules(actor, profile)
        with _model_errors(mode):
            token = _CURRENT_RULE_CONTEXT.set((active_rules, op_key, pack))
            ip_token = _CURRENT_IP_CONTEXT.set((profile.industry, ip_ctx))
            try:
                new_title, new_body, next_conv, cost_usage = _revise_full_script(inputs, kb, mode)
            finally:
                _CURRENT_IP_CONTEXT.reset(ip_token)
                _CURRENT_RULE_CONTEXT.reset(token)
        validate_scope(actor, scope, pack.pack_id)
        check_source(request, inputs)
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
            "conversation_id": None,
            "cost_usage": cost_usage,
            "mode_used": mode,
            "paragraphs": paragraphs,
            "critic_report": report,
        }

    @api.post("/api/prepare-hooks")
    def prepare(inputs: Prepare, request: Request):
        mode = _mode(inputs.mode)
        actor = extract_actor(request, accounts)
        pack = resolve_pack(actor, inputs.style_pack_id)
        profile = resolve_ip(actor, inputs.ip_profile_id)
        repo = team_evidence(actor, profile.profile_id)
        scope = scope_of(actor, profile, repo)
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
            engine = _engine(kb, mode, repo, usage_tracker=tracker, style_pack=pack,
                             operator_key=rule_key(actor, profile), rule_bundle=writing_rules(actor, profile))
            research, router = engine.prepare_hooks(topic_req)
        scope = (*scope[:5], repo.version_for(r.relative_path for r in research.local_kb_references))
        if topic_req.preferred_hook_id or topic_req.preferred_bridge_id:
            ranked = sorted(router.hook_options, reverse=True, key=lambda h: (
                int(h.hook_type_id == topic_req.preferred_hook_id) + int(h.bridge_type_id == topic_req.preferred_bridge_id)
            ))
            router.hook_options = [h.model_copy(update={"option_id": letter})
                                   for letter, h in zip(("A", "B", "C"), ranked)]
        validate_scope(actor, scope, pack.pack_id)
        sid = str(uuid4())
        conv_id = getattr(engine.provider, "conversation_id", None)
        with batch_lock:
            while len(sessions) >= _MAX_RETAINED_SESSIONS:
                sessions.pop(next(iter(sessions)))
            session = sessions[sid] = Session(mode, topic_req, research, router, scope=scope, conversation_id=conv_id)
        # 不落盘供应商对话凭据。恢复时用已校验的身份重新装配 IP 档案。
        request.state.space.tasks.save_hooks(sid, actor.account_id, {
            "mode": mode, "scope": scope, "topic": topic_req.model_dump(mode="json", exclude={"ip_context"}),
            "research": research.model_dump(mode="json"), "router": router.model_dump(mode="json"),
        }, _MAX_RETAINED_SESSIONS)
        request.state.resource = sid
        return dict(session_id=sid, mode_used=mode, recommended_arch_id=router.architecture_id,
                    style_pack_id=pack.pack_id, style_pack_name=pack.display_name,
                    ip_profile_id=profile.profile_id, industry=profile.industry,
                    cost_usage=tracker.summary().model_dump(),
                    kb_references=[],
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
        actor = extract_actor(request, accounts)
        if inputs.session_id and not session:
            raw = request.state.space.tasks.get_hooks(inputs.session_id, actor.account_id)
            if raw:
                session = Session(raw["mode"], PreferredTopic.model_validate(raw["topic"]),
                                  MergedResearchBundle.model_validate(raw["research"]),
                                  RouterOutput.model_validate(raw["router"]), scope=tuple(raw["scope"]))
        if inputs.session_id and (not session or session.scope[:2] != (actor.team_id, actor.account_id)):
            raise HTTPException(404, "开头会话不存在，请重新选择")
        pack = resolve_pack(actor, inputs.style_pack_id or (session.request.style_pack_id if session else None))
        profile = resolve_ip(actor, inputs.ip_profile_id or (session.request.ip_profile_id if session else None))
        repo = team_evidence(actor, profile.profile_id)
        scope = scope_of(actor, profile, repo)
        if session and (session.scope[:5] != scope[:5] or not repo.permits(session.scope[5])
                        or session.request.style_pack_id != pack.pack_id):
            raise HTTPException(403, "会话授权已变更，请重新选择开头")
        if session and not session.request.ip_context:
            session.request = session.request.model_copy(update={"ip_context": profile.to_prompt_context()})
        active_rules = writing_rules(actor, profile)
        with _model_errors(mode):
            conv_id = session.conversation_id if session else None
            tracker = UsageTracker()
            engine = _engine(
                kb, mode, repo, conversation_id=conv_id, usage_tracker=tracker,
                rule_bundle=active_rules, style_profile_id=inputs.style_profile_id,
                operator_key=rule_key(actor, profile), style_pack=pack,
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
        used_scope = (*scope[:5], repo.version_for(r.relative_path for r in session.research.local_kb_references))
        validate_scope(actor, used_scope, pack.pack_id)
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
                    knowledge_sources=repo.cited_sources(session.research, final),
                    claim_warnings=repo.claim_warnings(session.research, final) if hasattr(repo, "claim_warnings") else [],
                    official_findings=_findings(session),
                    critic_report=ScriptCritic(kb, rule_bundle=active_rules).evaluate(
                        final, style_pack=pack, traffic_mode=session.request.traffic_mode,
                        domain_mode=session.request.industry,
                        extra_forbidden_terms=(session.request.ip_context or {}).get("forbidden_terms"),
                    ))

    @api.post("/api/rewrite-paragraph")
    def rewrite(inputs: Rewrite, request: Request):
        require_owned_script(request, inputs.script_id)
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
    def check(inputs: Check, request: Request) -> CriticReport:
        actor = request.state.actor
        pack = resolve_pack(actor, inputs.style_pack_id)
        return evaluate_script(
            ScriptDraftInput(title=inputs.title or "未命名口播稿", body=inputs.body),
            kb,
            rule_bundle=writing_rules(actor),
            style_pack=pack,
            traffic_mode=inputs.traffic_mode,
        )

    @api.post("/api/export/docx")
    def export(inputs: Export, request: Request):
        actor = request.state.actor
        check_source(request, inputs, required=True)
        started = time.perf_counter()
        pack = resolve_pack(actor, inputs.style_pack_id)
        report = check(Check(title=inputs.title, body=_body(inputs.paragraphs), style_pack_id=pack.pack_id), request)
        filename = quote((inputs.title or "口播稿") + ".docx", safe="")
        document = _document(inputs, report, style_pack=pack)
        log_action(extract_actor(request, accounts), "export_docx", started, title=inputs.title,
                   topic=inputs.topic, script_body=_body(inputs.paragraphs),
                   architecture_id=inputs.architecture_id)
        return Response(document,
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

    def check_job_source(request, job_id, architecture_id, pack_id, ip_id=None):
        actor = request.state.actor
        request.state.resource = job_id
        with batch_lock:
            job = load_job(actor, job_id)
            if not job or job.scope[:2] != (actor.team_id, actor.account_id):
                raise HTTPException(404, "找不到本人生成任务")
            if not any(item.status == "done" and item.architecture_id == architecture_id for item in job.items):
                raise HTTPException(403, "任务尚无可用结果")
        if job.style_pack_id != (pack_id or DEFAULT_STYLE_PACK_ID) or (ip_id and job.ip_profile_id != ip_id):
            raise HTTPException(403, "文稿与原任务的 IP 或风格不一致")
        validate_scope(actor, job.scope, job.style_pack_id)
        return job

    def check_source(request, inputs, *, required=False):
        ip_id = getattr(inputs, "ip_profile_id", None)
        if inputs.script_id:
            record = require_owned_script(request, inputs.script_id)
            if inputs.style_pack_id and inputs.style_pack_id != record.stylePackId:
                raise HTTPException(403, "文稿与原风格不一致")
            if ip_id and ip_id != record.ipProfileId:
                raise HTTPException(403, "文稿与原 IP 不一致")
        if inputs.job_id:
            check_job_source(request, inputs.job_id, inputs.architecture_id, inputs.style_pack_id, ip_id)
        if required and not (inputs.script_id or inputs.job_id) and request.state.actor.team_id != ":service":
            raise HTTPException(403, "请从本人的文稿或生成任务导出")

    def validate_record(actor, record):
        if not record.ipProfileId:
            raise HTTPException(403, "请先确认原 IP")
        profile = resolve_ip(actor, record.ipProfileId)
        resolve_pack(actor, record.stylePackId)
        evidence = team_evidence(actor, profile.profile_id)
        if record.ipAccessVersion != profile.access_version or not evidence.permits(record.evidenceVersion):
            raise HTTPException(403, "授权已变更，请复核来源后重新生成")

    def require_owned_script(request, script_id):
        if not script_id:
            return
        actor = request.state.actor
        request.state.resource = script_id
        record = request.state.space.history.get_script(script_id)
        if not record or record.ownerKey != actor.account_id or record.tenantId != actor.team_id:
            raise HTTPException(404, "找不到本人文稿")
        validate_record(actor, record)
        return record

    @api.get("/api/history/{script_id}/markdown")
    def export_markdown(script_id: str, request: Request):
        record = require_owned_script(request, script_id)
        paragraphs = [f"## {p.label}\n\n{p.text}" for p in record.paragraphs]
        return Response("\n\n".join([f"# {record.title}", *paragraphs]), media_type="text/markdown")

    @api.get("/api/history")
    def history(request: Request) -> list[StoredScriptRecord]:
        actor = request.state.actor
        records = []
        for record in request.state.space.history.list_scripts():
            owned = record.ownerKey == actor.account_id
            if record.ownerKey and record.tenantId == actor.team_id and (owned or actor.is_admin or record.ownerKey == COMPANY):
                if owned:
                    try:
                        validate_record(actor, record)
                    except HTTPException:
                        owned = False
                summary = {} if owned else {"paragraphs": [], "versions": [], "officialFindings": [], "knowledgeSources": []}
                records.append(record.model_copy(update={**summary, "canEdit": owned, "canExport": owned}))
        return records

    @api.get("/api/history/{script_id}")
    def view_script(script_id: str, request: Request):
        actor = request.state.actor
        record = request.state.space.history.get_script(script_id)
        if (not record or not record.ownerKey or record.tenantId != actor.team_id
                or not (actor.is_admin or record.ownerKey in {COMPANY, actor.account_id})):
            raise HTTPException(404, "文稿不存在")
        return record.model_copy(update={"canEdit": False, "canExport": False})

    @api.post("/api/history")
    def save(record: StoredScriptRecord, request: Request, job_id: str | None = None) -> StoredScriptRecord:
        started = time.perf_counter()
        actor = request.state.actor
        request.state.resource = record.id
        existing = request.state.space.history.get_script(record.id)
        if not existing and record.id.startswith("legacy-"):
            raise HTTPException(400, "不能使用旧数据保留编号")
        if existing and existing.ownerKey == actor.account_id:
            require_owned_script(request, record.id)
            if existing.ipProfileId != record.ipProfileId:
                raise HTTPException(403, "不能更换原稿所属 IP")
        profile = resolve_ip(actor, record.ipProfileId)
        resolve_pack(actor, record.stylePackId)
        evidence = team_evidence(actor, profile.profile_id)
        links = [s.model_dump() for s in existing.knowledgeSources] if existing and existing.ownerKey == actor.account_id else []
        warnings_raw = [w.model_dump() for w in existing.claimWarnings] if existing and existing.ownerKey == actor.account_id else []
        if job_id:
            job = check_job_source(request, job_id, record.architectureId, record.stylePackId, profile.profile_id)
            if scope_of(actor, profile, evidence)[:5] != job.scope[:5] or not evidence.permits(job.scope[5]):
                raise HTTPException(403, "原任务授权已变化")
            result = next(item.script for item in job.items if item.architecture_id == record.architectureId)
            links = result.get("knowledge_sources", [])
            warnings_raw = result.get("claim_warnings", [])
        original_version = job.scope[5] if job_id else existing.evidenceVersion if existing else evidence.version
        record.knowledgeSources = [KnowledgeSource(**link) for link in links
                                   if any(link["sentence"] in p.text for p in record.paragraphs)]
        record.claimWarnings = [ClaimWarning(**w) for w in warnings_raw
                                if any(w.get("sentence", "") in p.text for p in record.paragraphs)]
        request.state.resource = record.id
        try:
            saved = request.state.space.history.save_owned(
                record.model_copy(update={"ipProfileId": profile.profile_id, "ipAccessVersion": profile.access_version,
                                          "evidenceVersion": evidence.saved_version(original_version, record.knowledgeSources)}),
                actor.account_id, actor.operator_name, actor.team_id,
            )
        except PermissionError:
            raise HTTPException(403, "不能覆盖其他成员的文稿")
        log_action(actor, "save_script", started, architecture_id=saved.architectureId)
        return saved.model_copy(update={"canEdit": True, "canExport": True})

    @api.delete("/api/history/{script_id}")
    def delete(script_id: str, request: Request):
        started = time.perf_counter()
        actor = request.state.actor
        try:
            if not request.state.space.history.delete_owned(script_id, actor.account_id, actor.team_id):
                raise HTTPException(404, "找不到历史文稿")
        except PermissionError:
            raise HTTPException(403, "不能删除其他成员的文稿")
        log_action(actor, "delete_script", started)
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
        token = _CURRENT_RULE_CONTEXT.set((rule_bundle, operator_key, service.packs.get_pack(DEFAULT_STYLE_PACK_ID)))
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
            job = load_job(service_actor, job_id)
            if job is None or job.scope[0] != ":service":
                raise ValueError(f"找不到批量生成任务：{job_id}")
            return job.to_dict()

    service_actor = ActorContext(team_id=":service", account_id="mcp-service", role="admin",
                                 is_admin=True, client_ip="", operator_name="MCP", authenticated_member=True)
    service = space_for(service_actor)
    mcp_server, mcp_asgi_app = build_mcp_server(
        kb=kb,
        repo=service.repo,
        rule_store=service.rules,
        proposal_store=service.proposals,
        hot_news_store=hot_news_store,
        audit=service.audit,
        accounts=AccountStore(service.base / "accounts.json"),
        history_path=service.history.path,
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
