"""把口播生成结果导出为 Markdown 或提词器 Word 文档。"""

import re
from pathlib import Path

from docx import Document
from docx.document import Document as WordDocument
from docx.shared import Pt

from app.pipeline.models import PipelineRunResult


__all__ = [
    "export_result_to_markdown", "build_teleprompter_document",
    "export_result_to_docx", "read_script_file",
]

_FACT_COLUMNS = ("字段", "最终采用值", "来源状态", "是否冲突", "官网来源 URL")
_SCORE_COLUMNS = ("红线名称", "通过与否", "分数", "修改建议")


def _metadata(result: PipelineRunResult):
    draft = result.final_draft
    hook = result.outline.selected_hook
    report = result.critic_report
    return [
        ("选题", result.request.topic),
        ("平台", result.request.platform),
        ("时长", f"{result.request.target_duration_minutes} 分钟"),
        ("小Lin说架构", f"{result.router.architecture_name}（{result.router.architecture_id}）"),
        ("选定钩子", f"{hook.option_id}（{hook.hook_type_id}）"),
        ("4+1 质检", f"{'通过' if report.passed else '未通过'}，总分 {report.overall_score}/100"),
        ("重写轮次", str(result.revision_rounds)),
        ("真实案例 ID", "、".join(draft.referenced_case_ids) or "无"),
        ("工具表 ID", "、".join(draft.referenced_magnet_ids) or "无"),
    ]


def _fact_rows(result: PipelineRunResult):
    return [
        (fact.field_name, str(fact.effective_value), fact.source_used,
         "是" if fact.conflict_detected else "否", fact.official_source_url or "—")
        for fact in result.research.resolved_facts
    ]


def _conflict_notes(result: PipelineRunResult):
    return [
        f"{item.field_name}：{item.local_value} → {item.official_live_value}"
        f"（已按 {item.resolution_rule} 以官网新值覆盖本地旧值）"
        for item in result.research.conflicts_found
    ]


def _score_rows(result: PipelineRunResult):
    return [
        (card.name, "通过" if card.passed else "未通过", str(card.score),
         "；".join(dict.fromkeys(v.fix_suggestion for v in card.violations)) or "无")
        for card in result.critic_report.scorecards
    ]


def _markdown_table(columns, rows):
    def line(cells):
        escaped = [cell.replace("|", r"\|").replace("\n", "<br>") for cell in cells]
        return "| " + " | ".join(escaped) + " |"

    return "\n".join([line(columns), line(["---"] * len(columns)), *(line(row) for row in rows)])


def export_result_to_markdown(result: PipelineRunResult, output_path: Path | None = None) -> str:
    hook = result.outline.selected_hook
    sections = [
        f"# {result.final_draft.title}",
        "\n".join(f"- {name}：{value}" for name, value in _metadata(result)),
        "## 官网实时核验与冲突裁决",
        _markdown_table(_FACT_COLUMNS, _fact_rows(result)),
        *_conflict_notes(result),
        "## 口播提词器正文",
        "### 前3秒钩子", hook.opening_3s_text,
        "### 核心生活化比喻", result.outline.core_metaphor,
        "### 完整口播正文",
        "\n\n".join(line for line in result.final_draft.body.splitlines() if line.strip()),
        "## 4+1 出厂红线质检明细表",
        _markdown_table(_SCORE_COLUMNS, _score_rows(result)),
    ]
    markdown = "\n\n".join(sections) + "\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")
    return markdown


def _add_table(document, columns, rows):
    table = document.add_table(rows=0, cols=len(columns))
    table.style = "Table Grid"
    for index, values in enumerate([columns, *rows]):
        for cell, value in zip(table.add_row().cells, values):
            cell.paragraphs[0].add_run(value).bold = index == 0


def build_teleprompter_document(result: PipelineRunResult) -> WordDocument:
    doc = Document()
    doc.add_heading(result.final_draft.title, level=0)
    _add_table(doc, ("项目", "内容"), _metadata(result))
    doc.add_heading("官网实时核验与冲突裁决", level=1)
    _add_table(doc, _FACT_COLUMNS, _fact_rows(result))
    for note in _conflict_notes(result):
        doc.add_paragraph(note)

    doc.add_heading("口播提词器正文", level=1)
    for label, text in [
        ("【前3秒钩子】", result.outline.selected_hook.opening_3s_text),
        ("【核心生活化比喻】", result.outline.core_metaphor),
        ("【完整口播正文】", result.final_draft.body),
    ]:
        doc.add_heading(label, level=2)
        for sentence in re.split(r"\r?\n|(?<=[。！？])(?=[^。！？\s])", text):
            if sentence.strip():
                paragraph = doc.add_paragraph()
                paragraph.paragraph_format.line_spacing = 1.5
                paragraph.add_run(sentence.strip()).font.size = Pt(14)

    doc.add_heading("4+1 出厂红线质检报告", level=1)
    _add_table(doc, _SCORE_COLUMNS, _score_rows(result))
    doc.add_heading("违规与修改建议", level=2)
    report = result.critic_report
    for item in report.violations:
        doc.add_paragraph(f"{item.severity} · {item.message}（{item.evidence}）\n{item.fix_suggestion}",
                          style="List Bullet")
    for instruction in report.rewrite_instructions:
        doc.add_paragraph(instruction, style="List Bullet")
    if not report.violations and not report.rewrite_instructions:
        doc.add_paragraph("无")
    return doc


def export_result_to_docx(result: PipelineRunResult, output_path: Path) -> Path:
    document = build_teleprompter_document(result)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(output_path)
    return output_path


def read_script_file(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        paragraphs = Document(path).paragraphs
        return path.stem, "\n".join(p.text for p in paragraphs if p.text.strip())
    if suffix not in (".md", ".txt"):
        raise ValueError(f"不支持的稿件格式：{suffix}")
    text = path.read_text(encoding="utf-8")
    first, _, rest = text.partition("\n")
    if first.startswith("# "):
        return first[2:].strip(), rest
    return path.stem, text
