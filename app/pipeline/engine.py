"""串联官网调研、大纲规划、终稿直出与轻量安全体检（默认不触发自动 VETO 打回重写）。"""

from collections.abc import Callable
from typing import Any

from app.assets_loader import KnowledgeBase, load_knowledge_base
from app.pipeline.critic import ScriptCritic
from app.pipeline.models import (
    HookOptionId, MergedResearchBundle, PipelineRunResult, RouterOutput, TopicRequest,
)
from app.pipeline.providers import DeterministicMockScriptProvider, ScriptLLMProvider
from app.pipeline.researcher import LiveOfficialResearcher


class ScriptPipelineEngine:
    def __init__(
        self, kb: KnowledgeBase | None = None, researcher: LiveOfficialResearcher | None = None,
        provider: ScriptLLMProvider | None = None, critic: ScriptCritic | None = None,
        max_polish_rounds: int = 0,
    ):
        self.kb = kb if kb is not None else load_knowledge_base()
        self.researcher = researcher if researcher is not None else LiveOfficialResearcher(self.kb)
        self.provider = provider if provider is not None else DeterministicMockScriptProvider()
        self.critic = critic if critic is not None else ScriptCritic(self.kb)
        self.max_polish_rounds = max_polish_rounds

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
        history = []
        rounds = 0
        while True:
            draft.resolved_facts = list(research.resolved_facts)
            report = self.critic.evaluate(draft)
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

    def run(
        self, request: TopicRequest, hook_selector: Callable[[RouterOutput], HookOptionId] | None = None,
        local_fact_overrides: dict[str, Any] | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> PipelineRunResult:
        research, router = self.prepare_hooks(request, local_fact_overrides, progress_callback=progress_callback)
        selected = hook_selector(router) if hook_selector is not None else "A"
        return self.generate_from_hook(request, research, router, selected, progress_callback=progress_callback)
