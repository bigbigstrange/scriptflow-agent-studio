"""串联官网调研、大纲规划、终稿直出与轻量安全体检（默认不触发自动 VETO 打回重写）。"""

from collections.abc import Callable
from typing import Any

from app.assets_loader import KnowledgeBase, load_knowledge_base
from app.pipeline.critic import ScriptCritic
from app.pipeline.models import (
    HookOption, HookOptionId, MergedResearchBundle, OutlineSection, PipelineRunResult,
    RouterOutput, ScriptOutline, TopicRequest,
)
from app.pipeline.providers import (
    DeterministicMockScriptProvider, ScriptLLMProvider, _direct_architecture, _resolve_style_pack,
)
from app.pipeline.researcher import LiveOfficialResearcher
from app.style_packs import StylePack


class ScriptPipelineEngine:
    def __init__(
        self, kb: KnowledgeBase | None = None, researcher: LiveOfficialResearcher | None = None,
        provider: ScriptLLMProvider | None = None, critic: ScriptCritic | None = None,
        max_polish_rounds: int = 0, style_pack: StylePack | None = None,
    ):
        self.kb = kb if kb is not None else load_knowledge_base()
        self.researcher = researcher if researcher is not None else LiveOfficialResearcher(self.kb)
        self.provider = provider if provider is not None else DeterministicMockScriptProvider(style_pack=style_pack)
        self.critic = critic if critic is not None else ScriptCritic(self.kb)
        self.max_polish_rounds = max_polish_rounds
        self.style_pack = style_pack

    def prepare_hooks(
        self, request: TopicRequest, local_fact_overrides: dict[str, Any] | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> tuple[MergedResearchBundle, RouterOutput]:
        if progress_callback:
            progress_callback("正在检索知识库与生成开头钩子")
        research = self.researcher.research(request, local_fact_overrides)
        router = self.provider.route_and_generate_hooks(request, research, self.kb)
        return research, router

    def generate_from_hook(
        self, request: TopicRequest, research: MergedResearchBundle, router: RouterOutput,
        selected_option_id: HookOptionId = "A",
        progress_callback: Callable[[str], None] | None = None,
    ) -> PipelineRunResult:
        selected = next((h for h in router.hook_options if h.option_id == selected_option_id), None)
        if selected is None:
            raise ValueError(f"找不到钩子选项 {selected_option_id!r}")
        if progress_callback:
            progress_callback("正在搭建单线因果大纲")
        outline = self.provider.build_outline(request, research, router, selected, self.kb)
        if progress_callback:
            progress_callback("正在同会话撰写终版口播稿")
        draft = self.provider.write_draft(request, research, outline, self.kb)
        pack = _resolve_style_pack(request, self.style_pack)
        history = []
        rounds = 0
        while True:
            draft.resolved_facts = list(research.resolved_facts)
            report = self.critic.evaluate(
                draft, style_pack=pack, traffic_mode=request.traffic_mode,
                domain_mode=request.industry,
                extra_forbidden_terms=(request.ip_context or {}).get("forbidden_terms"),
            )
            history.append(report)
            if report.passed or rounds >= self.max_polish_rounds:
                break
            draft = self.provider.polish_draft(request, research, outline, draft, report, self.kb)
            rounds += 1
        return PipelineRunResult(
            request=request, research=research, router=router, selected_hook_option_id=selected_option_id,
            outline=outline, final_draft=draft, critic_report=report,
            revision_rounds=rounds, revision_history=history,
        )

    def run_direct(
        self, request: TopicRequest,
        local_fact_overrides: dict[str, Any] | None = None,
        precomputed_research: MergedResearchBundle | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> PipelineRunResult:
        """优先单次直出终稿，其他 provider 沿用大纲与写稿流程。"""
        if precomputed_research is not None:
            research = precomputed_research
        else:
            if progress_callback:
                progress_callback("正在检索官网与知识库资料")
            research = self.researcher.research(request, local_fact_overrides)

        pack = _resolve_style_pack(request, self.style_pack)
        write_direct = getattr(self.provider, "write_direct_draft", None)
        if callable(write_direct):
            if progress_callback:
                progress_callback("正在撰写口播终稿")
            draft = write_direct(request, research, self.kb)
            arch = _direct_architecture(request, research, self.kb, style_pack=pack)
            lines = [line.strip() for line in draft.body.splitlines() if line.strip()]
            opening, bridge, conclusion = (lines[:3] + ["", "", ""])[:3]
            hook_a = HookOption(
                option_id="A", hook_type_id="", bridge_type_id="", opening_3s_text=opening,
                bridge_sentence=bridge, core_conclusion_sentence=conclusion, rationale="取自终稿开篇。",
            )
            outline = ScriptOutline(
                architecture_id=arch.id, selected_hook=hook_a, core_metaphor="",
                sections=[OutlineSection(stage_name=stage, goal=stage, key_facts_to_use=[],
                                         metaphor_or_micro_hook="", target_emotion="") for stage in arch.stages],
                ending_cta_strategy=lines[-1] if lines else "",
            )
            routing_rationale = "按选定架构直接成稿，钩子取自正文。"
        else:
            build_direct = getattr(self.provider, "build_direct_outline", None)
            if not callable(build_direct):
                router = self.provider.route_and_generate_hooks(request, research, self.kb)
                return self.generate_from_hook(request, research, router, "A", progress_callback=progress_callback)

            if progress_callback:
                progress_callback("正在梳理单线大纲")
            outline = build_direct(request, research, self.kb)
            arch = pack.get_architecture(outline.architecture_id) or _direct_architecture(
                request, research, self.kb, style_pack=pack
            )
            hook_a = outline.selected_hook.model_copy(update={"option_id": "A"})
            routing_rationale = "直出模式采用指定架构并一步产出最优开篇与大纲。"
            if progress_callback:
                progress_callback("正在撰写口播终稿")
            draft = self.provider.write_draft(request, research, outline, self.kb)
        router = RouterOutput(
            architecture_id=arch.id,
            architecture_name=arch.name,
            style_pack_id=pack.pack_id,
            routing_rationale=routing_rationale,
            hook_options=[
                hook_a,
                hook_a.model_copy(update={"option_id": "B"}),
                hook_a.model_copy(update={"option_id": "C"}),
            ],
            recommended_case_ids=research.matched_case_ids[:2],
            recommended_magnet_id=research.recommended_magnet_id,
        )
        history = []
        rounds = 0
        while True:
            draft.resolved_facts = list(research.resolved_facts)
            report = self.critic.evaluate(
                draft, style_pack=pack, traffic_mode=request.traffic_mode,
                domain_mode=request.industry,
                extra_forbidden_terms=(request.ip_context or {}).get("forbidden_terms"),
            )
            history.append(report)
            if report.passed or rounds >= self.max_polish_rounds:
                break
            draft = self.provider.polish_draft(request, research, outline, draft, report, self.kb)
            rounds += 1
        return PipelineRunResult(
            request=request, research=research, router=router, selected_hook_option_id="A",
            outline=outline, final_draft=draft, critic_report=report,
            revision_rounds=rounds, revision_history=history,
        )

    def run(
        self, request: TopicRequest, hook_selector: Callable[[RouterOutput], HookOptionId] | None = None,
        local_fact_overrides: dict[str, Any] | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> PipelineRunResult:
        research, router = self.prepare_hooks(request, local_fact_overrides, progress_callback=progress_callback)
        selected = hook_selector(router) if hook_selector is not None else "A"
        return self.generate_from_hook(request, research, router, selected, progress_callback=progress_callback)
