"""阶段一口播引擎的本地 HTTP 接口。"""

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

import uvicorn
from docx import Document
from docx.shared import Pt
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.assets_loader import ArchitectureId, KnowledgeBase, load_knowledge_base
from app.exporter import _add_table, _SCORE_COLUMNS
from app.history_store import HistoryStore, StoredOfficialFinding, StoredParagraph, StoredScriptRecord
from app.kb_repository import MAX_UPLOAD_BYTES, LocalKBRepository
from app.pipeline.critic import ScriptCritic, evaluate_script
from app.pipeline.critic_models import CriticReport, ScriptDraftInput
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import HookOption, HookOptionId, MergedResearchBundle, RouterOutput, TopicRequest
from app.pipeline.providers import (
    ArkScriptProvider, DeterministicMockScriptProvider, GeminiScriptProvider, ark_chat_text,
    generate_with_fallback, resolve_llm_provider_name,
)
from app.pipeline.researcher import GeminiGroundedSearchBackend, LiveOfficialResearcher, MockLiveSearchBackend


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

Mode = Literal["auto", "live", "mock"]


class TopicFields(BaseModel):
    topic: str = Field(min_length=2)
    target_countries: list[str] = Field(default_factory=list)
    target_schools: list[str] = Field(default_factory=list)
    target_audience: str = "留学申请学生及家长"
    mode: Mode = "auto"


class PreferredTopic(TopicRequest):
    preferred_hook_id: str | None = None
    preferred_bridge_id: str | None = None


class Prepare(TopicFields):
    preferred_architecture: ArchitectureId | None = None
    preferred_hook_id: str | None = None
    preferred_bridge_id: str | None = None


class Generate(TopicFields):
    session_id: str | None = None
    architecture_id: ArchitectureId | None = None
    selected_hook_option_id: HookOptionId
    locked_opening_text: str | None = None
    lock_opening: bool = True


class Rewrite(BaseModel):
    title: str
    paragraphs: list[StoredParagraph]
    target_paragraph_id: str
    instruction: str
    mode: Mode = "auto"


class Check(BaseModel):
    title: str = ""
    body: str


class Export(BaseModel):
    title: str
    topic: str = ""
    architecture_id: str = "onion_four_layers"
    paragraphs: list[StoredParagraph]
    official_findings: list[StoredOfficialFinding] = Field(default_factory=list)


@dataclass
class Session:
    mode: str
    request: TopicRequest
    research: MergedResearchBundle
    router: RouterOutput


def _key():
    provider = resolve_llm_provider_name()
    if provider == "ark":
        return os.getenv("ARK_API_KEY")
    if provider == "gemini":
        return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    return None


def _mode(mode: Mode) -> str:
    if mode == "live" and not _key():
        raise HTTPException(400, "live 模式需要 ARK_API_KEY 或 GEMINI_API_KEY")
    return ("live" if _key() else "mock") if mode == "auto" else mode


def _engine(kb, mode, local_kb_repo: LocalKBRepository | None = None):
    if mode == "live" and resolve_llm_provider_name() == "ark":
        backend, provider = MockLiveSearchBackend(), ArkScriptProvider()
    elif mode == "live":
        backend, provider = GeminiGroundedSearchBackend(), GeminiScriptProvider()
    else:
        backend, provider = MockLiveSearchBackend(), DeterministicMockScriptProvider()
    return ScriptPipelineEngine(
        kb, LiveOfficialResearcher(kb, backend, local_kb_repo=local_kb_repo),
        provider,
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


def _findings(session: Session) -> list[StoredOfficialFinding]:
    research = session.research
    if session.mode == "mock" or not research.live_evidences:
        targets = research.official_targets
        notice = "离线模式待核验。" if session.mode == "mock" else "已启用 AI 写稿并核对本地权威政策账本，官网入口可一键直达核验"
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


def _opening(hook: HookOption) -> str:
    return hook.opening_3s_text + hook.bridge_sentence + hook.core_conclusion_sentence


def _paragraphs(result, inputs: Generate) -> list[StoredParagraph]:
    body = result.final_draft.body.strip()
    opening = _opening(result.outline.selected_hook)
    # The offline writer inserts breath breaks even inside individual hook sentences.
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
        return text if text != item.text else f"看这点。{text}"
    contents = f"标题：{inputs.title}\n原段：{item.text}\n改写要求：{inputs.instruction}"
    system_instruction = (
        "只输出一个改写后的口播段落，保留事实，用 12-22 字自然短句、像真人顾问面对镜头聊天，"
        "犀利评判与笃定语气交叉，比喻按需使用不硬凑，严禁使用 AI 报幕词、书面连接词或承诺未落地资料表，不输出标题、解释或标记。"
        "禁用报幕词：" + "、".join(kb.style_and_redlines.ai_stage_direction_ban_phrases) + "。"
        + kb.xiaolin.de_ai_oral_dictionary.model_dump_json()
    )
    if resolve_llm_provider_name() == "ark":
        raw = ark_chat_text(system_instruction, contents)
        provider_name = "Ark"
    else:
        from google import genai
        from google.genai import types

        with genai.Client(api_key=_key(), http_options=types.HttpOptions(timeout=60000)) as client:
            response = generate_with_fallback(
                client, GeminiScriptProvider().model, contents=contents,
                config=types.GenerateContentConfig(system_instruction=system_instruction),
            )
        raw = response.text
        provider_name = "Gemini"
    text = " ".join((raw or "").splitlines()).strip()
    if not text:
        raise HTTPException(502, f"{provider_name} 未返回改写正文")
    return text


def _document(inputs: Export, report: CriticReport) -> bytes:
    doc = Document()
    doc.add_heading(inputs.title, level=0)
    _add_table(doc, ("项目", "内容"), [
        ("选题", inputs.topic), ("架构", inputs.architecture_id),
        ("4+1 质检", f"{'通过' if report.passed else '未通过'}，总分 {report.overall_score}/100"),
    ])
    doc.add_heading("官网核验与冲突裁决", level=1)
    _add_table(doc, ("官网", "来源 URL", "核验摘要", "冲突说明"), [
        (f.domain, f.url, f.summary, f.conflictNote) for f in inputs.official_findings
    ])
    doc.add_heading("口播提词器正文", level=1)
    for item in inputs.paragraphs:
        doc.add_heading(item.label, level=2)
        for sentence in re.split(r"\r?\n|(?<=[。！？])(?=[^。！？\s])", item.text):
            if sentence.strip():
                paragraph = doc.add_paragraph()
                paragraph.paragraph_format.line_spacing = 1.5
                paragraph.add_run(sentence.strip()).font.size = Pt(14)
    doc.add_heading("4+1 出厂红线质检报告", level=1)
    _add_table(doc, _SCORE_COLUMNS, [
        (c.name, "通过" if c.passed else "未通过", str(c.score),
         "；".join(dict.fromkeys(v.fix_suggestion for v in c.violations)) or "无")
        for c in report.scorecards
    ])
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def create_app(history_path: Path | None = None, kb_dir: Path | None = None) -> FastAPI:
    api = FastAPI()
    api.add_middleware(
        CORSMiddleware, allow_origins=[f"http://{host}:{port}" for host in ("localhost", "127.0.0.1")
                                      for port in (3088, 3000)],
        allow_methods=["*"], allow_headers=["*"],
    )
    kb: KnowledgeBase = load_knowledge_base()
    repo = LocalKBRepository(kb_dir)
    countries = kb.facts.countries
    sessions: dict[str, Session] = {}

    @api.get("/api/kb/categories")
    @api.post("/api/kb/sync")
    def kb_overview():
        return repo.list_overview()

    @api.get("/api/kb/document")
    def kb_document(category_id: str, relative_path: str):
        try:
            return repo.read_document_preview(category_id, relative_path)
        except FileNotFoundError as exc:
            raise HTTPException(404, "找不到知识库文件") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/api/kb/upload")
    def kb_upload(category_id: str = Form(...), subfolder: str = Form(""), file: UploadFile = File(...)):
        try:
            item = repo.save_uploaded_file(category_id, subfolder, file.filename or "",
                                           file.file.read(MAX_UPLOAD_BYTES + 1))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"uploaded": item, "overview": repo.list_overview()}

    @api.get("/api/kb/search")
    def kb_search(q: str = "", category_id: str | None = None, limit: int = 30):
        try:
            hits = repo.search_documents(q, category_id=category_id, limit=limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"query": q, "hits": hits}

    @api.get("/api/health")
    def health():
        provider = resolve_llm_provider_name()
        model = ArkScriptProvider().model if provider == "ark" else GeminiScriptProvider().model
        return dict(status="ok", has_gemini_key=bool(_key()), default_mode=_mode("auto"),
                    llm_provider=provider, active_model=model,
                    countries_count=len(countries), schools_count=sum(len(c.universities) for c in countries),
                    cases_count=len(kb.get_cases()))

    @api.get("/api/meta")
    def meta():
        return dict(
            countries=[dict(id=c.country_code, name=c.name_zh, schools=[
                dict(id=u.school_id, name=u.name_zh, official_domains=u.official_domains,
                     admissions_urls=u.admissions_urls) for u in c.universities
            ]) for c in countries],
            architectures=[dict(id=a.id, name=a.name, best_for=a.best_for_study_abroad,
                                stages=a.stages, xiaolin_examples=a.xiaolin_examples)
                           for a in kb.xiaolin.architectures],
            hooks=kb.xiaolin.hooks, bridges=kb.xiaolin.bridges, cases_count=len(kb.get_cases()),
            lead_magnets=[dict(id=m.magnet_id, title=m.title) for m in kb.style_and_redlines.lead_magnet_catalog],
            redline_banned_words=list(dict.fromkeys([
                *kb.xiaolin.de_ai_oral_dictionary.banned_written_connectors, "总而言之",
                *kb.style_and_redlines.ai_stage_direction_ban_phrases,
                *kb.style_and_redlines.xiaohongshu_compliance.hard_ban_words,
            ])),
        )

    @api.post("/api/prepare-hooks")
    def prepare(inputs: Prepare):
        mode = _mode(inputs.mode)
        request = PreferredTopic(**inputs.model_dump(exclude={"mode"}))
        with _model_errors(mode):
            research, router = _engine(kb, mode, repo).prepare_hooks(request)
        # Preferences guide the live router and rank compatible offline options first.
        if request.preferred_hook_id or request.preferred_bridge_id:
            ranked = sorted(router.hook_options, reverse=True, key=lambda h: (
                int(h.hook_type_id == request.preferred_hook_id) + int(h.bridge_type_id == request.preferred_bridge_id)
            ))
            router.hook_options = [h.model_copy(update={"option_id": letter})
                                   for letter, h in zip(("A", "B", "C"), ranked)]
        sid = str(uuid4())
        session = sessions[sid] = Session(mode, request, research, router)
        return dict(session_id=sid, mode_used=mode, recommended_arch_id=router.architecture_id,
                    kb_references=repo.retrieve_fact_references(inputs.topic, inputs.target_countries, inputs.target_schools),
                    recommended_arch_name=router.architecture_name, routing_rationale=router.routing_rationale,
                    official_findings=_findings(session), conflicts_found=[
                        c.model_dump(include={"field_name", "local_value", "official_live_value", "resolution_rule"})
                        for c in research.conflicts_found
                    ], hook_options=[dict(**h.model_dump(), full_opening_text=_opening(h)) for h in router.hook_options])

    @api.post("/api/generate")
    def generate(inputs: Generate):
        mode = _mode(inputs.mode)
        session = sessions.get(inputs.session_id or "")
        with _model_errors(mode):
            engine = _engine(kb, mode, repo)
            if (session is None or mode != session.mode
                    or inputs.architecture_id not in (None, session.router.architecture_id)):
                request = TopicRequest(topic=inputs.topic, target_countries=inputs.target_countries,
                                       target_schools=inputs.target_schools, target_audience=inputs.target_audience,
                                       preferred_architecture=inputs.architecture_id)
                research, router = engine.prepare_hooks(request)
                session = Session(mode, request, research, router)
            result = engine.generate_from_hook(session.request, session.research, session.router,
                                               inputs.selected_hook_option_id)
        paragraphs = _paragraphs(result, inputs)
        final = result.final_draft.model_copy(update={"body": _body(paragraphs)})
        return dict(title=final.title, architecture_id=session.router.architecture_id,
                    architecture_name=session.router.architecture_name, mode_used=mode,
                    revision_rounds=result.revision_rounds, paragraphs=paragraphs,
                    official_findings=_findings(session), critic_report=ScriptCritic(kb).evaluate(final))

    @api.post("/api/rewrite-paragraph")
    def rewrite(inputs: Rewrite):
        mode = _mode(inputs.mode)
        item = next((p for p in inputs.paragraphs if p.id == inputs.target_paragraph_id), None)
        if item is None:
            raise HTTPException(404, "找不到目标段落")
        if item.locked:
            raise HTTPException(400, "已锁定开头受保护，请先解锁再修改")
        item.text = _rewrite_text(item, inputs, kb, mode)
        report = ScriptCritic(kb).evaluate(ScriptDraftInput(title=inputs.title, body=_body(inputs.paragraphs)))
        return dict(paragraphs=inputs.paragraphs, rewritten_paragraph_id=item.id, mode_used=mode,
                    critic_report=report)

    @api.post("/api/check-redlines")
    def check(inputs: Check) -> CriticReport:
        return evaluate_script(ScriptDraftInput(title=inputs.title or "未命名口播稿", body=inputs.body), kb)

    @api.post("/api/export/docx")
    def export(inputs: Export):
        report = check(Check(title=inputs.title, body=_body(inputs.paragraphs)))
        filename = quote((inputs.title or "口播稿") + ".docx", safe="")
        return Response(_document(inputs, report),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

    @api.get("/api/history")
    def history() -> list[StoredScriptRecord]:
        return HistoryStore(history_path).list_scripts()

    @api.post("/api/history")
    def save(record: StoredScriptRecord) -> StoredScriptRecord:
        return HistoryStore(history_path).upsert_script(record)

    @api.delete("/api/history/{script_id}")
    def delete(script_id: str):
        if not HistoryStore(history_path).delete_script(script_id):
            raise HTTPException(404, "找不到历史文稿")
        return {"deleted": True}

    return api


app = create_app()


def main():
    uvicorn.run(app, host="127.0.0.1", port=8000)
