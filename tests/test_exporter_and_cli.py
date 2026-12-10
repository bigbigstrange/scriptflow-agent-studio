from pathlib import Path
from shutil import rmtree

import pytest
from docx import Document
from typer.testing import CliRunner

from app.assets_loader import load_knowledge_base
from app.cli import app
from app.exporter import (
    build_teleprompter_document, export_result_to_docx, export_result_to_markdown, read_script_file,
)
from app.pipeline.engine import ScriptPipelineEngine
from app.pipeline.models import LiveOfficialEvidence, TopicRequest
from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend


@pytest.fixture
def work_dir():
    directory = Path(".bridge_runs/test_exporter_cli")
    directory.mkdir(parents=True, exist_ok=False)
    try:
        yield directory
    finally:
        rmtree(directory)


@pytest.fixture(scope="module")
def kb():
    return load_knowledge_base()


@pytest.fixture(scope="module")
def result(kb):
    evidence = LiveOfficialEvidence(
        title="项目学费", url="https://hku.hk/admissions", domain="hku.hk",
        category="university_official_admissions", snippet="学费为468000",
        retrieved_at="2026-12-10", extracted_facts={"tuition": "468000"},
    )
    researcher = LiveOfficialResearcher(kb, MockLiveSearchBackend([evidence]))
    return ScriptPipelineEngine(kb, researcher).run(
        TopicRequest(topic="港大BGLIS学费值不值"), local_fact_overrides={"tuition": "400000"},
    )


def test_export_markdown_contains_official_conflicts_and_scorecard(result):
    markdown = export_result_to_markdown(result)
    headings = ["官网实时核验与冲突裁决", "口播提词器正文", "4+1 出厂红线质检明细表"]
    positions = [markdown.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert "400000 → 468000" in markdown
    assert "official_live_overrides_local" in markdown and "https://hku.hk/admissions" in markdown
    assert result.outline.selected_hook.opening_3s_text in markdown
    assert result.outline.core_metaphor in markdown
    assert all(line in markdown for line in result.final_draft.body.splitlines())
    assert len(result.critic_report.scorecards) == 5
    for card in result.critic_report.scorecards:
        assert f"| {card.name} |" in markdown


def test_build_and_save_teleprompter_docx_structure_and_font_size(result, work_dir):
    built = build_teleprompter_document(result)
    assert len(built.tables) >= 3
    path = work_dir / "word" / "提词稿.docx"
    assert export_result_to_docx(result, path) == path
    doc = Document(path)
    assert len(doc.tables) >= 3 and len(doc.tables[-1].rows) == 6
    paragraphs = doc.paragraphs
    texts = [p.text for p in paragraphs]
    assert any("400000 → 468000" in text for text in texts)
    for label in ("【前3秒钩子】", "【核心生活化比喻】", "【完整口播正文】"):
        assert label in texts
    start = texts.index("【完整口播正文】") + 1
    end = texts.index("4+1 出厂红线质检报告")
    body = paragraphs[start:end]
    assert "".join(p.text for p in body) == "".join(result.final_draft.body.splitlines())
    assert all(p.paragraph_format.line_spacing == 1.5 for p in body)
    assert all(run.font.size.pt == 14 for p in body for run in p.runs)


def test_read_script_file_supports_markdown_and_docx(work_dir):
    md = work_dir / "draft.md"
    md.write_text("# 口播标题\n第一句。\n第二句。", encoding="utf-8")
    assert read_script_file(md) == ("口播标题", "第一句。\n第二句。")
    txt = work_dir / "纯文本.txt"
    txt.write_text("第一行\n第二行", encoding="utf-8")
    assert read_script_file(txt) == ("纯文本", "第一行\n第二行")
    path = work_dir / "口播.docx"
    doc = Document()
    for line in ("第一段", "", "第二段"):
        doc.add_paragraph(line)
    doc.save(path)
    assert read_script_file(path) == ("口播", "第一段\n第二段")


def test_cli_inspect_overview_country_school_and_insights(kb):
    runner = CliRunner(env={"COLUMNS": "140"})
    overview = runner.invoke(app, ["inspect"])
    assert overview.exit_code == 0
    assert all(c.country_code in overview.output and c.name_zh in overview.output
               for c in kb.facts.countries)
    country = runner.invoke(app, ["inspect", "--country", "UK"])
    assert country.exit_code == 0 and "ucl.ac.uk" in country.output
    school = runner.invoke(app, ["inspect", "--school", "港大"])
    assert school.exit_code == 0 and "hku.hk" in school.output
    insights = runner.invoke(app, ["inspect", "--insights"])
    assert insights.exit_code == 0
    for item in kb.facts.contrarian_insights:
        assert item.title in insights.output.replace("\n", "")
    filtered = runner.invoke(app, ["inspect", "--country", "UK", "--insights"])
    assert filtered.exit_code == 0
    for item in kb.facts.contrarian_insights:
        assert (item.title in filtered.output.replace("\n", "")) == ("UK" in item.country_codes)
    assert runner.invoke(app, ["inspect", "--school", "不存在的院校"]).exit_code == 1
    assert runner.invoke(app, ["inspect", "--country", "不存在的国家"]).exit_code == 1


def test_cli_generate_mock_with_explicit_hook_and_exports(work_dir):
    md = work_dir / "markdown" / "口播.md"
    docx = work_dir / "word" / "口播.docx"
    run = CliRunner().invoke(app, ["generate", "英国925镑留学生税", "--mock", "--hook", "B",
                                   "--out-docx", str(docx), "--out-md", str(md)])
    assert run.exit_code == 0, run.output
    assert "选定钩子 B" in run.output
    assert "选定钩子：B" in md.read_text(encoding="utf-8")
    assert len(Document(docx).tables) >= 3


def test_cli_generate_mock_interactive_hook_prompt():
    run = CliRunner().invoke(app, ["generate", "英国925镑留学生税", "--mock"], input="C\n")
    assert run.exit_code == 0, run.output
    assert "请选择钩子方案 (A/B/C)" in run.output and "选定钩子 C" in run.output


def test_cli_check_passes_clean_script_and_fails_violating_script(work_dir, kb):
    path = work_dir / "口播.md"
    body = ("英国2028年收925镑留学生税，苏格兰反而赢麻了？说白了，这笔税只打英格兰。"
            "你以为全英国都涨价？曼大一年多掏1300万镑。好比连锁餐厅只给部分门店加收服务费。"
            "别急，这事儿还有反转！26Fall抢窗口或看爱丁堡，机会反而更大！")
    path.write_text("# 英国留学生税\n" + body, encoding="utf-8")
    args = ["check", str(path), "--case-id", kb.persona_and_cases.real_cases[0].case_id,
            "--magnet-id", kb.style_and_redlines.lead_magnet_catalog[0].magnet_id]
    runner = CliRunner()
    clean = runner.invoke(app, args)
    assert clean.exit_code == 0 and "100/100" in clean.output
    path.write_text("# 英国留学生税\nBonjour！" + body + "综上所述，加我微信。", encoding="utf-8")
    bad = runner.invoke(app, args)
    assert bad.exit_code == 1 and "修改建议" in bad.output
    assert all(hit in bad.output for hit in ("Bonjour", "综上所述", "加我微信"))


def test_cli_generate_without_api_key_in_live_mode_exits_friendly(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr("app.cli.load_dotenv", lambda: False)
    run = CliRunner().invoke(app, ["generate", "英国留学"])
    assert run.exit_code == 2
    assert "GEMINI_API_KEY" in run.output and "--mock" in run.output


def test_cli_generate_with_no_magnet_and_preferred_arch(work_dir):
    path = work_dir / "稿件.md"
    run = CliRunner().invoke(app, ["generate", "港大BGLIS学费值不值", "--mock", "--hook", "A",
                                   "--arch", "detective_flashback", "--no-magnet", "--out-md", str(path)])
    assert run.exit_code == 0, run.output
    markdown = path.read_text(encoding="utf-8")
    assert "detective_flashback" in markdown and "工具表 ID：无" in markdown
