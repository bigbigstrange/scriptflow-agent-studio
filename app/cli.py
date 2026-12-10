"""scriptgen 的生成、质检和知识库查询命令。"""

import os
from pathlib import Path
from typing import Annotated

import typer
from dotenv import load_dotenv
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from app.assets_loader import load_knowledge_base
from app.exporter import export_result_to_docx, export_result_to_markdown, read_script_file
from app.pipeline.critic import evaluate_script
from app.pipeline.critic_models import CriticReport, ScriptDraftInput
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import TopicRequest
from app.pipeline.providers import DeterministicMockScriptProvider, GeminiScriptProvider
from app.pipeline.researcher import GeminiGroundedSearchBackend, LiveOfficialResearcher, MockLiveSearchBackend

app = typer.Typer(
    name="scriptgen", help="李颖博士说留学 × 小Lin说架构 AI 口播生成与质检平台",
    no_args_is_help=True,
)
console = Console(markup=False, highlight=False)


def _show_table(title, columns, rows):
    table = Table(*columns, title=title)
    for row in rows:
        table.add_row(*row)
    console.print(table)


def _show_report(report: CriticReport):
    status = "通过" if report.passed else "未通过"
    _show_table(f"4+1 出厂红线质检 · {status} · {report.overall_score}/100",
                ("红线", "状态", "得分"),
                [(c.name, "通过" if c.passed else "未通过", str(c.score)) for c in report.scorecards])
    for violation in report.violations:
        console.print(f"{violation.severity} · {violation.message}（{violation.evidence}）")
    for suggestion in dict.fromkeys([
        *(v.fix_suggestion for v in report.violations), *report.rewrite_instructions,
    ]):
        console.print(f"修改建议：{suggestion}")


@app.command()
def generate(
    topic: str,
    country: Annotated[list[str], typer.Option("--country", "-c")] = [],
    school: Annotated[list[str], typer.Option("--school", "-s")] = [],
    platform: str = "xiaohongshu",
    arch: str | None = None,
    hook: str | None = None,
    no_magnet: Annotated[bool, typer.Option("--no-magnet")] = False,
    mock: Annotated[bool, typer.Option("--mock")] = False,
    out_docx: Path | None = None,
    out_md: Path | None = None,
):
    """生成口播稿并进行 4+1 红线质检。"""
    load_dotenv()
    kb = load_knowledge_base()
    if mock:
        backend = MockLiveSearchBackend([])
        provider = DeterministicMockScriptProvider()
    else:
        if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
            console.print("请配置 GEMINI_API_KEY 或 GOOGLE_API_KEY，也可加 --mock 离线演练。")
            raise typer.Exit(2)
        backend = GeminiGroundedSearchBackend()
        provider = GeminiScriptProvider()

    try:
        request = TopicRequest(topic=topic, target_countries=country, target_schools=school,
                               platform=platform, preferred_architecture=arch,
                               include_lead_magnet=not no_magnet)
    except ValidationError as error:
        raise typer.BadParameter(str(error)) from error
    engine = ScriptPipelineEngine(kb, LiveOfficialResearcher(kb, backend), provider)
    research, router = engine.prepare_hooks(request)
    console.print("国家/地区：", "、".join(research.country_codes) or "无")
    console.print("院校：", "、".join(research.school_ids) or "无")
    targets = research.official_targets
    _show_table("官网检索目标", ("类别", "域名或网址"), [
        ("政策源", "\n".join(targets.policy_domains) or "无"),
        *((key, "\n".join(values)) for key, values in targets.university_domains.items()),
        *((key, "\n".join(values)) for key, values in targets.admissions_urls.items()),
    ])
    console.print(f"小Lin说架构：{router.architecture_name}（{router.architecture_id}）")
    _show_table("钩子方案", ("方案", "类型", "前3秒钩子", "过渡句", "核心结论"), [
        (h.option_id, h.hook_type_id, h.opening_3s_text, h.bridge_sentence, h.core_conclusion_sentence)
        for h in router.hook_options
    ])
    if hook is None:
        hook = typer.prompt("请选择钩子方案 (A/B/C)", default="A")
    selected = hook.strip().upper()
    if selected not in ("A", "B", "C"):
        raise typer.BadParameter("请选择 A、B 或 C", param_hint="--hook")
    result = engine.generate_from_hook(request, research, router, selected)
    console.print(f"口播正文 · 选定钩子 {selected}", style="bold")
    console.print(result.final_draft.body)
    _show_report(result.critic_report)
    for item in research.conflicts_found:
        console.print(f"官网优先 · {item.field_name}：{item.local_value} → "
                      f"{item.official_live_value}（{item.official_source_url}）")
    if out_docx is not None:
        export_result_to_docx(result, out_docx)
        console.print(f"Word 已导出至 {out_docx}")
    if out_md is not None:
        export_result_to_markdown(result, out_md)
        console.print(f"Markdown 已导出至 {out_md}")


@app.command()
def check(
    script_file: Annotated[Path, typer.Argument(exists=True, readable=True, dir_okay=False)],
    title: str | None = None,
    case_id: Annotated[list[str], typer.Option("--case-id")] = [],
    magnet_id: Annotated[list[str], typer.Option("--magnet-id")] = [],
):
    """检查已有的 Word、Markdown 或纯文本口播稿。"""
    file_title, body = read_script_file(script_file)
    report = evaluate_script(ScriptDraftInput(title=title or file_title, body=body,
                                              referenced_case_ids=case_id, referenced_magnet_ids=magnet_id))
    _show_report(report)
    metrics = report.metrics
    _show_table("核心指标", ("指标", "数值"), [
        ("字数", str(metrics.total_chars)), ("句数", str(metrics.sentence_count)),
        ("平均句长", str(metrics.avg_sentence_chars)), ("最长句", str(metrics.max_sentence_chars)),
        ("长句占比", f"{metrics.long_sentence_ratio:.0%}"),
        ("否决项", str(report.veto_count)), ("警告项", str(report.warning_count)),
    ])
    if not report.passed:
        raise typer.Exit(1)


@app.command()
def inspect(country: str | None = None, school: str | None = None,
            insights: Annotated[bool, typer.Option("--insights")] = False):
    """查询国家、院校与反常识真话库。"""
    kb = load_knowledge_base()
    if country is not None:
        entry = kb.get_country(country)
        if entry is None:
            console.print(f"未找到国家/地区：{country}")
            raise typer.Exit(1)
        console.print(f"{entry.name_zh} · 年度费用：{entry.annual_cost_summary_cny}")
        _show_table("政策源", ("名称", "官网域名"), [(s.name, s.domain) for s in entry.official_policy_sources])
        _show_table("院校官网", ("院校", "官网域名"), [
            (u.name_zh, "\n".join(u.official_domains)) for u in entry.universities
        ])
    if school is not None:
        match = kb.get_university(school, country)
        if match is None:
            console.print(f"未找到院校：{school}")
            raise typer.Exit(1)
        region, university = match
        console.print(f"{university.name_zh} · {university.name_en}")
        _show_table("院校资料", ("项目", "内容"), [
            ("所属国家/地区", region.name_zh),
            ("官网域名", "\n".join(university.official_domains)),
            ("招生网址", "\n".join(university.admissions_urls)),
            ("录取门槛", "\n".join(university.admission_thresholds)),
            ("特色规则", "\n".join(university.special_rules)),
        ])
    if insights:
        for item in kb.get_contrarian_insights(country):
            console.print(f"{item.insight_id} · {item.title}", style="bold")
            console.print(item.myth_debunked)
            console.print(item.fact_support)
    if country is None and school is None and not insights:
        rule = kb.facts.verification_policy.conflict_resolution_rule
        _show_table("国家/地区概览", ("国家码", "中文名", "政策源数", "院校数", "官网优先规则"), [
            (c.country_code, c.name_zh, str(len(c.official_policy_sources)), str(len(c.universities)), rule)
            for c in kb.facts.countries
        ])
