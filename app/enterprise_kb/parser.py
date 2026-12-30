"""KB-1：多格式版面保真解析与结构感知语义分块（支持 PDF/PPTX/DOCX/XLSX/CSV/MD/TXT）。"""

from __future__ import annotations

import csv
from collections import Counter
from io import BytesIO, StringIO
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook

from app.enterprise_kb.models import CandidateUrl, ParsedBlock, ParseResult

SUPPORTED_EXTENSIONS = {".docx", ".xlsx", ".csv", ".pdf", ".pptx", ".md", ".txt"}
MAX_TEXT_BYTES = 20 * 1024 * 1024
MAX_RICH_BYTES = 30 * 1024 * 1024
MAX_TOTAL_CHARS = 80_000
MAX_PDF_PAGES = 200
MAX_PPT_SLIDES = 150
MAX_XLSX_ROWS = 5_000
MAX_XLSX_COLS = 120

_NOISE_RE = re.compile(
    r"^(?:[>\s*]*核验提示[:：]|目录$|目\s*录$|(?:来源文件|文档路径|原始路径|文件名)[:：]|第?\s*\d+\s*页(?:\s*/\s*共?\s*\d+\s*页)?$)|"
    r"^(?:详见官网或国家区间|暂无|待补充|待填写|无数据|详见官网|N/A|None|-+)[。.]?$",
    re.I,
)
_URL_RE = re.compile(r"https?://[^\s，。；、）)\x60<>\]]+", re.I)
_PRIVATE_HOST_RE = re.compile(r"localhost|127\.|192\.168\.|10\.|pan\.|drive\.|sharepoint|dropbox|onedrive", re.I)
_LIST_ITEM_RE = re.compile(r"^(?:[-*•▪●]|(?:\d{1,2}|[一二三四五六七八九十]+)[.、)）])\s*")
_QA_START_RE = re.compile(r"^(?:[Qq问]|客户问?|家长问?|学员问?|业主问?|买家问?|用户问?)\s*[:：]")
_QA_ANS_RE = re.compile(r"^(?:[Aa答]|顾问答?|回复|解答|老师答?|客服答?)\s*[:：]")
_CASE_HEADING_RE = re.compile(r"案例|复盘|客户故事|实战|真实经历|学员背景|业主")
_CN_HEADING_RE = re.compile(r"^(?:第[一二三四五六七八九十百]+[章节部分]|[一二三四五六七八九十]+、)\s*\S+")


class ParseError(Exception):
    """文件格式不支持、损坏、过大或为纯图片扫描件时抛出。"""


def _decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _clean_line(text: str) -> str:
    text = text.replace("\u3000", " ").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


def _extract_public_urls(text: str, location: str, section_path: str) -> list[CandidateUrl]:
    found: list[CandidateUrl] = []
    for raw_url in _URL_RE.findall(text):
        cleaned = raw_url.rstrip(".,;:!?。；，）)】]")
        try:
            parsed = urlsplit(cleaned)
        except ValueError:
            continue
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or _PRIVATE_HOST_RE.search(host):
            continue
        if parsed.username or parsed.password:
            continue
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", host):
            continue
        # 去掉可能携带临时 token/追踪参数的 query，只保留干净路径
        clean_url = f"https://{host}{parsed.path or '/'}"
        found.append(CandidateUrl(url=clean_url, domain=host, location=location, section_path=section_path))
    return found


def _split_long_text(text: str, target: int = 560, overlap: int = 65) -> list[str]:
    """对无小标题的超长段落按自然句边界切分，保留重叠窗避免把条件和结论割裂。"""
    if len(text) <= target + 80:
        return [text]
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;\n])", text) if s.strip()]
    if len(sentences) <= 1:
        parts = []
        start = 0
        while start < len(text):
            end = min(len(text), start + target)
            parts.append(text[start:end])
            if end >= len(text):
                break
            start = max(start + 1, end - overlap)
        return parts

    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for sent in sentences:
        if buf and buf_len + len(sent) > target:
            chunks.append("".join(buf).strip())
            # 保留最后 1 句（不超过 overlap*2）作为重叠上下文
            tail = buf[-1] if len(buf[-1]) <= overlap * 2 else buf[-1][-overlap:]
            buf = [tail, sent]
            buf_len = len(tail) + len(sent)
        else:
            buf.append(sent)
            buf_len += len(sent)
    if buf:
        last = "".join(buf).strip()
        if last and (not chunks or last != chunks[-1]):
            chunks.append(last)
    return chunks


def _format_table_rows(headers: list[str], rows: list[list[str]], prefix: str) -> list[tuple[str, str]]:
    """把表格转成带表头的行级语义文本（每行保留完整行坐标）。"""
    clean_headers = [_clean_line(h) for h in headers]
    out: list[tuple[str, str]] = []
    for idx, row in enumerate(rows, 1):
        cells = [_clean_line(c) for c in row]
        if not any(cells):
            continue
        pairs = []
        for col_i, val in enumerate(cells):
            if not val:
                continue
            col_name = clean_headers[col_i] if col_i < len(clean_headers) and clean_headers[col_i] else f"列{col_i + 1}"
            pairs.append(f"{col_name}：{val}")
        if pairs:
            out.append((f"{prefix}第{idx}行", "，".join(pairs)))
    return out


class _DocBuilder:
    """把不同格式的文档节点组装成结构感知语义块。"""

    def __init__(self):
        self.headings: dict[int, str] = {}
        self.blocks: list[ParsedBlock] = []
        self.urls: list[CandidateUrl] = []
        self.noise_count: int = 0
        self.warnings: list[str] = []

    def section_path(self) -> str:
        return " > ".join(self.headings[lvl] for lvl in sorted(self.headings) if self.headings[lvl])

    def set_heading(self, level: int, title: str):
        clean = _clean_line(title).strip("#").strip("：:").strip()
        if not clean or _NOISE_RE.search(clean):
            return
        self.headings = {k: v for k, v in self.headings.items() if k < level}
        self.headings[level] = clean

    def add_urls(self, text: str, location: str):
        sec = self.section_path()
        for item in _extract_public_urls(text, location, sec):
            if not any(u.url == item.url for u in self.urls):
                self.urls.append(item)

    def emit(self, node_type: str, text: str, location: str, section_override: str | None = None):
        cleaned = text.strip()
        if not cleaned:
            return
        if _NOISE_RE.search(cleaned):
            self.noise_count += 1
            return
        sec = section_override if section_override is not None else self.section_path()
        self.add_urls(cleaned, location)
        # 如果整行仅仅是裸链接或“参考官网：https://...”这类纯链接引导行，已收入 candidate_urls，不再生成冗余块
        stripped_no_url = _URL_RE.sub("", cleaned).strip("：: -•()（）[]【】")
        if not stripped_no_url or re.fullmatch(r"(?:参考|官方|详见|来源)?(?:官网|网页|链接|地址|页面)?", stripped_no_url):
            return
        max_len = 900 if node_type == "case" else 620
        parts = _split_long_text(cleaned, target=min(560, max_len), overlap=65) if len(cleaned) > max_len else [cleaned]
        for idx, part in enumerate(parts):
            loc = f"{location}（续{idx + 1}）" if len(parts) > 1 and idx > 0 else location
            self.blocks.append(
                ParsedBlock(
                    block_index=len(self.blocks) + 1,
                    node_type=node_type,  # type: ignore[arg-type]
                    section_path=sec,
                    location=loc,
                    raw_text=part,
                    char_count=len(part),
                )
            )


def _assemble_text_lines(lines: list[tuple[str, str, int]], builder: _DocBuilder):
    """核心语义聚合器：将 (location, raw_line, explicit_heading_level) 聚合成列表/QA/案例/段落语义块。"""
    buf_type: str | None = None
    buf_lines: list[str] = []
    buf_locs: list[str] = []
    buf_sec: str = ""

    def flush():
        nonlocal buf_type, buf_lines, buf_locs, buf_sec
        if not buf_lines or not buf_type:
            buf_type, buf_lines, buf_locs, buf_sec = None, [], [], ""
            return
        joined = "\n".join(buf_lines).strip()
        loc = buf_locs[0] if len(buf_locs) == 1 or buf_locs[0] == buf_locs[-1] else f"{buf_locs[0]}–{buf_locs[-1]}"
        builder.emit(buf_type, joined, loc, section_override=buf_sec)
        buf_type, buf_lines, buf_locs, buf_sec = None, [], [], ""

    def buf_len() -> int:
        return sum(len(x) + 1 for x in buf_lines)

    for loc, raw_line, heading_lvl in lines:
        line = _clean_line(raw_line)
        if not line:
            flush()
            continue

        # Markdown / 显式 Word 标题
        if heading_lvl > 0:
            flush()
            builder.set_heading(heading_lvl, line)
            continue
        md_match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if md_match:
            flush()
            builder.set_heading(len(md_match.group(1)), md_match.group(2))
            continue
        if _CN_HEADING_RE.match(line) and len(line) <= 45 and not line.endswith(("。", "？", "！")):
            flush()
            builder.set_heading(2, line)
            continue

        # 噪声行直接过滤
        if _NOISE_RE.search(line) or re.fullmatch(r"[-=*_]{3,}", line):
            builder.noise_count += 1
            continue

        # 冒号结尾的短小标题
        if line.endswith(("：", ":")) and len(line) <= 36 and not _QA_START_RE.match(line) and not _QA_ANS_RE.match(line):
            flush()
            builder.set_heading(4, line)
            continue

        sec = builder.section_path()
        in_case_section = bool(_CASE_HEADING_RE.search(sec))

        # 问答对聚合：问 + 答 锁在同一语义块
        if _QA_START_RE.match(line):
            flush()
            buf_type, buf_lines, buf_locs, buf_sec = "qa", [line], [loc], sec
            continue
        if _QA_ANS_RE.match(line) and buf_type == "qa":
            buf_lines.append(line)
            buf_locs.append(loc)
            if buf_len() >= 600:
                flush()
            continue

        # 列表 / 步骤聚合：同一章节下连续列表项合并成一块（≤ 600 字）
        if _LIST_ITEM_RE.match(line):
            target_type = "case" if in_case_section else "list"
            limit = 880 if target_type == "case" else 600
            if buf_type == target_type and buf_sec == sec and buf_len() + len(line) <= limit:
                buf_lines.append(line)
                buf_locs.append(loc)
            else:
                flush()
                buf_type, buf_lines, buf_locs, buf_sec = target_type, [line], [loc], sec
            continue

        # 案例章节连续段落聚合（≤ 900 字）
        if in_case_section:
            if buf_type == "case" and buf_sec == sec and buf_len() + len(line) <= 880:
                buf_lines.append(line)
                buf_locs.append(loc)
            else:
                flush()
                buf_type, buf_lines, buf_locs, buf_sec = "case", [line], [loc], sec
            continue

        # 普通段落：太碎的短段（< 80 字）在同章节下自动向前后合并，避免零碎碎片
        if buf_type == "qa" and buf_sec == sec and buf_len() + len(line) <= 620:
            buf_lines.append(line)
            buf_locs.append(loc)
            continue
        if buf_type == "paragraph" and buf_sec == sec and (buf_len() < 120 or len(line) < 80) and buf_len() + len(line) <= 560:
            buf_lines.append(line)
            buf_locs.append(loc)
            continue
        flush()
        buf_type, buf_lines, buf_locs, buf_sec = "paragraph", [line], [loc], sec

    flush()


def _parse_markdown_or_txt(path: Path, builder: _DocBuilder) -> int:
    raw = _decode_bytes(path.read_bytes())
    if len(raw) > MAX_TOTAL_CHARS:
        raise ParseError(f"正文超过 {MAX_TOTAL_CHARS} 字，请拆分后上传")
    lines_out: list[tuple[str, str, int]] = []
    table_headers: list[str] = []
    table_rows: list[list[str]] = []
    table_start = 0

    def flush_md_table():
        nonlocal table_headers, table_rows, table_start
        if table_headers and table_rows:
            for row_loc, row_text in _format_table_rows(table_headers, table_rows, f"第{table_start}行表·"):
                builder.emit("table_row", row_text, row_loc)
        table_headers, table_rows, table_start = [], [], 0

    for idx, raw_line in enumerate(raw.splitlines(), 1):
        stripped = raw_line.strip()
        if stripped.startswith("|") and stripped.count("|") >= 2:
            if lines_out:
                _assemble_text_lines(lines_out, builder)
                lines_out.clear()
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r"[:\-\s]+", c or "-") for c in cells):
                continue
            if not table_headers:
                table_headers = cells
                table_start = idx
            else:
                table_rows.append(cells)
            continue
        flush_md_table()
        # 去除 Markdown 粗体符号但保留内容结构
        clean = stripped.replace("**", "")
        if clean.startswith(">"):
            clean = clean.lstrip("> ").strip()
        lines_out.append((f"第{idx}行", clean, 0))

    flush_md_table()
    if lines_out:
        _assemble_text_lines(lines_out, builder)
    return len(raw)


def _parse_docx(path: Path, builder: _DocBuilder) -> int:
    raw_bytes = path.read_bytes()
    with ZipFile(BytesIO(raw_bytes)) as archive:
        if len(archive.infolist()) > 2000 or sum(x.file_size for x in archive.infolist()) > 45_000_000:
            raise ParseError("Word 文档解压后过大，请拆分")
    doc = Document(BytesIO(raw_bytes))
    from docx.document import Document as _DocType
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    total_chars = 0
    lines_buf: list[tuple[str, str, int]] = []
    para_idx = 0
    table_idx = 0

    # 按真实文档出现顺序交错遍历段落和表格，保证表格挂在正确章节下！
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para_idx += 1
            para = Paragraph(child, doc)
            text = _clean_line(para.text)
            total_chars += len(text)
            style_name = (para.style.name if para.style else "") or ""
            lvl = 0
            m = re.match(r"Heading\s*(\d)", style_name, re.I)
            if m:
                lvl = int(m.group(1))
            elif style_name.lower() == "title":
                lvl = 1
            lines_buf.append((f"第{para_idx}段", text, lvl))
        elif isinstance(child, CT_Tbl):
            if lines_buf:
                _assemble_text_lines(lines_buf, builder)
                lines_buf.clear()
            table_idx += 1
            tbl = Table(child, doc)
            matrix = [[_clean_line(cell.text).replace("\n", " ") for cell in row.cells] for row in tbl.rows]
            matrix = [r for r in matrix if any(r)]
            if len(matrix) >= 2:
                headers = matrix[0]
                for r_loc, r_text in _format_table_rows(headers, matrix[1:], f"表{table_idx}·"):
                    total_chars += len(r_text)
                    builder.emit("table_row", r_text, r_loc)
            elif len(matrix) == 1:
                text = " | ".join(c for c in matrix[0] if c)
                total_chars += len(text)
                builder.emit("table_row", text, f"表{table_idx}·第1行")

    if lines_buf:
        _assemble_text_lines(lines_buf, builder)
    if total_chars > MAX_TOTAL_CHARS:
        raise ParseError(f"Word 正文超过 {MAX_TOTAL_CHARS} 字，请拆分后上传")
    return total_chars


def _parse_xlsx(path: Path, builder: _DocBuilder) -> int:
    raw_bytes = path.read_bytes()
    with ZipFile(BytesIO(raw_bytes)) as archive:
        if len(archive.infolist()) > 2000 or sum(x.file_size for x in archive.infolist()) > 45_000_000:
            raise ParseError("Excel 解压后过大，请拆分")
    book = load_workbook(BytesIO(raw_bytes), read_only=True, keep_links=False, data_only=True)
    total_chars = 0
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            if (sheet.max_column or 0) > MAX_XLSX_COLS or (sheet.max_row or 0) > MAX_XLSX_ROWS:
                raise ParseError(f"工作表「{sheet.title}」超过 {MAX_XLSX_ROWS} 行或 {MAX_XLSX_COLS} 列，请拆分")
            builder.set_heading(1, sheet.title)
            non_empty_rows: list[tuple[int, list[str]]] = []
            for row_idx, row in enumerate(sheet.values, 1):
                vals = [_clean_line(str(v)) if v is not None else "" for v in row]
                if any(vals):
                    non_empty_rows.append((row_idx, vals))
            if not non_empty_rows:
                continue
            # 智能跳过顶部单格大标题行，找到第一个 >= 2 个非空列的表头行
            header_pos = 0
            for i, (_, vals) in enumerate(non_empty_rows[:5]):
                filled = sum(1 for v in vals if v)
                if filled >= 2:
                    header_pos = i
                    break
            if header_pos > 0:
                top_title = " ".join(v for v in non_empty_rows[0][1] if v)
                builder.set_heading(2, top_title)
            headers = non_empty_rows[header_pos][1]
            data_rows = non_empty_rows[header_pos + 1:]
            for orig_row_idx, vals in data_rows:
                pairs = []
                for col_i, val in enumerate(vals):
                    if not val:
                        continue
                    col_name = headers[col_i] if col_i < len(headers) and headers[col_i] else f"列{col_i + 1}"
                    pairs.append(f"{col_name}：{val}")
                if pairs:
                    text = "，".join(pairs)
                    total_chars += len(text)
                    builder.emit("table_row", text, f"{sheet.title} 第{orig_row_idx}行")
    finally:
        book.close()
    if total_chars > MAX_TOTAL_CHARS:
        raise ParseError(f"Excel 正文超过 {MAX_TOTAL_CHARS} 字，请拆分后上传")
    return total_chars


def _parse_csv(path: Path, builder: _DocBuilder) -> int:
    raw = _decode_bytes(path.read_bytes())
    if len(raw) > MAX_TOTAL_CHARS:
        raise ParseError(f"CSV 正文超过 {MAX_TOTAL_CHARS} 字，请拆分")
    reader = list(csv.reader(StringIO(raw)))
    non_empty = [(idx, [_clean_line(c) for c in row]) for idx, row in enumerate(reader, 1) if any(_clean_line(c) for c in row)]
    if len(non_empty) < 2:
        for idx, row in non_empty:
            builder.emit("table_row", "，".join(c for c in row if c), f"第{idx}行")
        return len(raw)
    headers = non_empty[0][1]
    for orig_idx, row in non_empty[1:]:
        pairs = []
        for i, val in enumerate(row):
            if not val:
                continue
            col = headers[i] if i < len(headers) and headers[i] else f"列{i + 1}"
            pairs.append(f"{col}：{val}")
        if pairs:
            builder.emit("table_row", "，".join(pairs), f"CSV 第{orig_idx}行")
    return len(raw)


def _parse_pdf(path: Path, builder: _DocBuilder) -> int:
    import pymupdf  # PyMuPDF 2.3+

    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise ParseError("无法打开 PDF 文件，请检查是否加密或损坏") from exc
    try:
        if doc.is_encrypted:
            raise ParseError("PDF 已加密，请先解除密码后再上传")
        page_count = len(doc)
        if page_count == 0:
            raise ParseError("PDF 无页面内容")
        if page_count > MAX_PDF_PAGES:
            raise ParseError(f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后上传")

        # 统计各页首尾行频率，自动剔除重复页眉/页脚
        page_lines: list[tuple[int, list[str]]] = []
        edge_counter: Counter[str] = Counter()
        total_chars = 0
        for pno in range(page_count):
            page = doc[pno]
            text = page.get_text("text") or ""
            cleaned_lines = [_clean_line(l) for l in text.splitlines() if _clean_line(l)]
            total_chars += sum(len(l) for l in cleaned_lines)
            if cleaned_lines:
                edge_counter[cleaned_lines[0]] += 1
                if len(cleaned_lines) > 1:
                    edge_counter[cleaned_lines[-1]] += 1
            page_lines.append((pno + 1, cleaned_lines))

        # 扫描件判定：多页 PDF 平均每页不足 15 字
        if total_chars < max(20, page_count * 12):
            raise ParseError("检测到此 PDF 为图片扫描件（几乎无可选中文字），请转换为文字版 PDF 后再上传")
        if total_chars > MAX_TOTAL_CHARS:
            raise ParseError(f"PDF 正文超过 {MAX_TOTAL_CHARS} 字，请拆分后上传")

        repeated_edges = {
            line for line, cnt in edge_counter.items()
            if page_count >= 3 and cnt >= max(3, int(page_count * 0.5)) and len(line) <= 60
        }

        all_lines: list[tuple[str, str, int]] = []
        for pno, lines in page_lines:
            for line in lines:
                if line in repeated_edges:
                    builder.noise_count += 1
                    continue
                all_lines.append((f"P.{pno}", line, 0))

        _assemble_text_lines(all_lines, builder)
        return total_chars
    finally:
        doc.close()


def _parse_pptx(path: Path, builder: _DocBuilder) -> int:
    from pptx import Presentation

    try:
        prs = Presentation(BytesIO(path.read_bytes()))
    except Exception as exc:
        raise ParseError("无法解析 PPTX 文件，请检查文件是否损坏") from exc

    slide_count = len(prs.slides)
    if slide_count == 0:
        raise ParseError("PPT 无幻灯片内容")
    if slide_count > MAX_PPT_SLIDES:
        raise ParseError(f"PPT 超过 {MAX_PPT_SLIDES} 页，请拆分后上传")

    total_chars = 0
    for idx, slide in enumerate(prs.slides, 1):
        title = ""
        if slide.shapes.title and slide.shapes.title.text:
            title = _clean_line(slide.shapes.title.text)
            builder.set_heading(1, title)
        body_parts: list[str] = []
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    t = _clean_line(p.text)
                    if t:
                        body_parts.append(t)
            if shape.has_table:
                matrix = [[_clean_line(cell.text).replace("\n", " ") for cell in row.cells] for row in shape.table.rows]
                matrix = [r for r in matrix if any(r)]
                if len(matrix) >= 2:
                    for _, r_text in _format_table_rows(matrix[0], matrix[1:], f"第{idx}页表·"):
                        body_parts.append(r_text)
                elif matrix:
                    body_parts.append(" | ".join(c for c in matrix[0] if c))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = _clean_line(slide.notes_slide.notes_text_frame.text)
            if notes:
                body_parts.append(f"讲者备注：{notes}")
        joined = "\n".join(body_parts).strip()
        if not joined and title:
            joined = title
        if joined:
            total_chars += len(joined)
            builder.emit("slide", joined, f"第{idx}页", section_override=title or f"第{idx}页")
    if total_chars > MAX_TOTAL_CHARS:
        raise ParseError(f"PPT 正文超过 {MAX_TOTAL_CHARS} 字，请拆分后上传")
    return total_chars


def parse_document(path: Path) -> ParseResult:
    """统一多格式文档解析与结构感知语义分块入口。"""
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ParseError(f"暂不支持 {ext or '未知'} 格式自动解析，当前支持：DOCX、XLSX、CSV、PDF、PPTX、MD、TXT")
    size = path.stat().st_size
    max_bytes = MAX_RICH_BYTES if ext in {".pdf", ".pptx"} else MAX_TEXT_BYTES
    if size <= 0 or size > max_bytes:
        raise ParseError(f"文件大小须在 1 字节至 {max_bytes // (1024 * 1024)} MB 之间")

    builder = _DocBuilder()
    if ext in {".md", ".txt"}:
        total = _parse_markdown_or_txt(path, builder)
    elif ext == ".docx":
        total = _parse_docx(path, builder)
    elif ext == ".xlsx":
        total = _parse_xlsx(path, builder)
    elif ext == ".csv":
        total = _parse_csv(path, builder)
    elif ext == ".pdf":
        total = _parse_pdf(path, builder)
    elif ext == ".pptx":
        total = _parse_pptx(path, builder)
    else:
        raise ParseError(f"暂不支持 {ext} 格式")

    if not builder.blocks and not builder.urls:
        raise ParseError("未从文档中提取到有效正文内容")

    return ParseResult(
        filename=path.name,
        extension=ext,
        total_chars=total,
        blocks=builder.blocks,
        candidate_urls=builder.urls,
        filtered_noise_count=builder.noise_count,
        warnings=builder.warnings,
    )
