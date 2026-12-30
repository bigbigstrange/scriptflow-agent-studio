"""本地留学知识库的目录、正文预览与事实参考。"""

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Literal

from docx import Document
from pydantic import BaseModel


KB_CATEGORY_SPECS = {
    "liying_scripts": ("李颖留学稿件文档修改", True, "仅提取抽象表达结构与节奏，绝不复用旧稿数字或人设；本地信息与官网冲突时一律以官网最新为准。"),
    "essay_archive": ("文书存档", False, "脱敏案例与文书结构参考；涉及院校要求时以官网最新为准。"),
    "study_library": ("留学资料库", False, "院校与国家参考账本；费用/政策与官网冲突时一律以官网最新为准。"),
    "consultant_training": ("顾问培训", False, "行业规则与申请路径培训参考；具体政策以官网最新为准。"),
}
EXTRA_CATEGORY_SPECS = {
    "enterprise": ("企业资料", False, "全行业通用企业资料，按六大资产卡片自动解析、脱敏与智能选材；涉及公开事实以官网最新为准。"),
}
ALL_CATEGORY_SPECS = {**KB_CATEGORY_SPECS, **EXTRA_CATEGORY_SPECS}
READABLE = {".docx", ".md", ".txt", ".csv", ".json"}
UPLOAD_EXTENSIONS = READABLE | {".doc", ".pdf", ".pptx", ".xls", ".xlsx"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_RICH_UPLOAD_BYTES = 30 * 1024 * 1024
_OLD_SCRIPT_NOISE = re.compile(
    r"(Bonjour|笨猪|同学们好|同学们快看过来|关注李颖?博士获得更多留学干货|免中介费送\s*iPad)",
    re.I,
)
_CJK_STOPWORDS = frozenset("的了吗呢吧啊是在和与及或就也都还把被让给对从到为以了么这那什么怎么如何为什么到底能可以是否值不值".split())


def _extract_search_tokens(parts: list[str]) -> list[str]:
    """同时支持英文词项与无空格中文选题切分，便于命中本地文档标题与正文。"""
    tokens: list[str] = []
    joined = " ".join(p for p in parts if p).casefold()
    for chunk in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", joined):
        if chunk.isascii():
            if len(chunk) >= 2:
                tokens.append(chunk)
            continue
        if len(chunk) <= 4:
            if chunk not in _CJK_STOPWORDS:
                tokens.append(chunk)
            continue
        tokens.append(chunk)
        for size in (2, 3):
            for idx in range(0, len(chunk) - size + 1):
                sub = chunk[idx:idx + size]
                if not all(ch in "的了吗呢吧啊是在和与及或就也都还把被让给对从到为以这那" for ch in sub):
                    tokens.append(sub)
    return list(dict.fromkeys(tokens))


def _sanitize_fact_snippet(text: str, fact_only_isolation: bool, max_chars: int) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if fact_only_isolation:
        cleaned = _OLD_SCRIPT_NOISE.sub("", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


class KBFileItem(BaseModel):
    file_id: str
    category_id: str
    name: str
    relative_path: str
    subfolder: str
    extension: str
    size_bytes: int
    updated_at: str
    readable: bool
    revision: str = ""
    approval: dict | None = None


class KBSubmission(BaseModel):
    file_id: str
    revision: str
    excerpt: str = ""
    rejected_version: int | None = None


def file_revision(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class KBCategorySummary(BaseModel):
    id: str
    name: str
    folder_name: str
    exists: bool
    file_count: int
    status: Literal["synced", "pending_import"]
    fact_only_isolation: bool
    isolation_notice: str
    subfolders: list[str]
    files: list[KBFileItem]


class KBOverview(BaseModel):
    root_dir: str
    root_exists: bool
    total_files: int
    categories: list[KBCategorySummary]


class KBDocumentPreview(BaseModel):
    category_id: str
    relative_path: str
    name: str
    extension: str
    size_bytes: int
    updated_at: str
    fact_only_isolation: bool
    isolation_notice: str
    excerpt: str
    char_count: int
    truncated: bool


class KBSearchHit(BaseModel):
    category_id: str
    category_name: str
    relative_path: str
    name: str
    subfolder: str
    snippet: str
    fact_only_isolation: bool


def _is_reserved_part(part: str) -> bool:
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def _under(root: Path, relative_path: str) -> Path:
    path = PureWindowsPath(relative_path)
    if not path.parts or path.anchor or any(
        part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
        or _is_reserved_part(part) for part in path.parts
    ):
        raise ValueError("需要分类目录内的有效相对路径")
    target = root.joinpath(*path.parts)
    if not target.resolve().is_relative_to(root):
        raise ValueError("路径超出知识库分类目录")
    return target


def _file_item(category_id: str, root: Path, path: Path) -> KBFileItem:
    relative = path.relative_to(root)
    stat = path.stat()
    return KBFileItem(
        file_id=f"{category_id}/{relative.as_posix()}", category_id=category_id,
        name=path.name, relative_path=relative.as_posix(),
        subfolder=relative.parent.as_posix() if relative.parent.parts else "",
        extension=path.suffix.lower(), size_bytes=stat.st_size,
        updated_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        readable=path.suffix.lower() in READABLE,
    )


def _read_text(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        try:
            document = Document(path)
            lines = [p.text for p in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    lines.extend(cell.text for cell in row.cells)
            return "\n".join(lines)
        except FileNotFoundError:
            raise
        except Exception as exc:
            raise ValueError("无法解析 DOCX 文档") from exc
    if path.suffix.lower() not in READABLE:
        raise ValueError("不支持该文件格式的正文预览")
    content = path.read_bytes()
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("gb18030")


class LocalKBRepository:
    def __init__(self, root_dir: Path | None = None):
        if root_dir is None:
            default = Path(__file__).resolve().parents[2] / "运营留学xiaolin资料" / "知识库内容"
            root_dir = Path(os.getenv("SCRIPTGEN_KB_DIR") or default)
        self.root_dir = Path(root_dir).resolve()

    def _category_root(self, category_id: str) -> Path:
        if category_id not in ALL_CATEGORY_SPECS:
            raise ValueError("未知知识库分类")
        path = self.root_dir / ALL_CATEGORY_SPECS[category_id][0]
        if path.resolve() != path:
            raise ValueError("分类目录重定向到其他位置")
        return path

    def _scan(self, category_id: str) -> KBCategorySummary:
        root = self._category_root(category_id)
        name, isolation, notice = ALL_CATEGORY_SPECS[category_id]
        files = []
        subfolders = []
        for directory, folders, names in os.walk(root):
            parent = Path(directory)
            folders[:] = [
                folder for folder in folders
                if not folder.startswith(".") and (parent / folder).resolve() == parent / folder
            ]
            subfolders.extend((parent / folder).relative_to(root).as_posix() for folder in folders)
            for filename in names:
                if filename.startswith((".", "~$")) or filename.casefold() == "thumbs.db":
                    continue
                path = parent / filename
                if path.is_file() and path.resolve().is_relative_to(root):
                    files.append(_file_item(category_id, root, path))
        return KBCategorySummary(
            id=category_id, name=name, folder_name=name, exists=root.is_dir(),
            file_count=len(files), status="synced" if files else "pending_import",
            fact_only_isolation=isolation, isolation_notice=notice,
            subfolders=sorted(subfolders), files=sorted(files, key=lambda item: item.relative_path),
        )

    def resolve_file(self, file_id: str) -> Path:
        category, _, relative = file_id.partition("/")
        root = self._category_root(category)
        path = _under(root, relative)
        if (not path.is_file() or path.resolve() != path or path.relative_to(root).as_posix() != relative
                or any(p.startswith((".", "~$")) for p in path.relative_to(root).parts)):
            raise FileNotFoundError("文件不在当前分类内")
        return path

    def submission(self, inputs: KBSubmission):
        path = self.resolve_file(inputs.file_id)
        if file_revision(path) != inputs.revision:
            raise ValueError("原件已更新，请刷新后重新提交")
        manual = path.suffix.lower() not in READABLE
        if not manual:
            try:
                text = _read_text(path).strip()
            except (UnicodeError, ValueError):
                manual = True
        if manual:
            text = inputs.excerpt.strip()
        elif len(text) > 32000:
            selected = inputs.excerpt.strip()
            if not selected or selected not in text:
                raise ValueError("长文请从原文中截取连续的待审内容")
            text = selected
        if not text or len(text) > 32000:
            raise ValueError("请提供 1 至 32000 字的待审内容")
        if file_revision(path) != inputs.revision:
            raise ValueError("原件已变更，请刷新后重新提交")
        return path.name, text, manual

    def list_overview(self, include_enterprise: bool = False) -> KBOverview:
        keys = list(KB_CATEGORY_SPECS)
        if include_enterprise or (self.root_dir / EXTRA_CATEGORY_SPECS["enterprise"][0]).is_dir():
            keys = ["enterprise", *keys]
        categories = [self._scan(category_id) for category_id in keys]
        return KBOverview(root_dir=str(self.root_dir), root_exists=self.root_dir.is_dir(),
                          total_files=sum(c.file_count for c in categories), categories=categories)

    def read_document_preview(self, category_id: str, relative_path: str,
                              max_chars: int = 5000) -> KBDocumentPreview:
        root = self._category_root(category_id)
        path = _under(root, relative_path)
        if not path.is_file():
            raise FileNotFoundError(relative_path)
        item = _file_item(category_id, root, path)
        text = _read_text(path)
        excerpt = text[:max(0, max_chars)]
        _, isolation, notice = ALL_CATEGORY_SPECS[category_id]
        return KBDocumentPreview(
            **item.model_dump(exclude={"file_id", "subfolder", "readable"}),
            fact_only_isolation=isolation, isolation_notice=notice, excerpt=excerpt,
            char_count=len(text), truncated=len(excerpt) < len(text),
        )

    def save_uploaded_file(self, category_id: str, subfolder: str, filename: str,
                           content: bytes) -> KBFileItem:
        root = self._category_root(category_id)
        folder = _under(root, subfolder) if subfolder else root
        name = PureWindowsPath(filename).name
        ext = PureWindowsPath(name).suffix.lower()
        if ext not in UPLOAD_EXTENSIONS:
            raise ValueError("不支持该上传文件类型")
        limit_bytes = MAX_RICH_UPLOAD_BYTES if ext in {".pdf", ".pptx"} else MAX_UPLOAD_BYTES
        if not 0 < len(content) <= limit_bytes:
            raise ValueError(f"上传文件必须非空且不超过 {limit_bytes // (1024 * 1024)} MB")
        path = _under(folder.resolve(), name)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            stream = path.open("xb")
        except FileExistsError as exc:
            raise ValueError("目标文件已存在") from exc
        try:
            with stream:
                stream.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return _file_item(category_id, root, path)

    def _search(self, keywords: list[str], category_id: str | None, limit: int) -> list[KBSearchHit]:
        if category_id is not None:
            self._category_root(category_id)
        if not keywords or limit <= 0:
            return []
        ranked = []
        for key in ([category_id] if category_id is not None else KB_CATEGORY_SPECS):
            category = self._scan(key)
            for item in category.files:
                body = ""
                if item.readable:
                    try:
                        body = self.read_document_preview(key, item.relative_path).excerpt
                    except (OSError, ValueError):
                        pass
                name, folder, text = item.name.casefold(), item.subfolder.casefold(), body.casefold()
                score = sum(4 * (word in name) + 2 * (word in folder) + (word in text)
                            for word in keywords)
                if score:
                    first = min((text.index(word) for word in keywords if word in text), default=0)
                    start = max(0, first - 50)
                    ranked.append((score, KBSearchHit(
                        category_id=key, category_name=category.name, relative_path=item.relative_path,
                        name=item.name, subfolder=item.subfolder,
                        snippet=body[start:start + 200] or item.relative_path,
                        fact_only_isolation=category.fact_only_isolation,
                    )))
        ranked.sort(key=lambda pair: -pair[0])
        return [hit for _, hit in ranked[:limit]]

    def search_documents(self, query: str, category_id: str | None = None,
                         limit: int = 30) -> list[KBSearchHit]:
        return self._search(list(dict.fromkeys(query.casefold().split())), category_id, limit)

    def retrieve_fact_references(self, topic: str, countries: list[str], schools: list[str],
                                 limit: int = 3) -> list[dict]:
        keywords = _extract_search_tokens([topic, *countries, *schools])
        hits = self._search(keywords, None, limit)
        return [
            dict(category_id=h.category_id, category_name=h.category_name, name=h.name,
                 relative_path=h.relative_path, rule_note="仅参考客观事实，与官网冲突时以官网为准")
            for h in hits
        ]

    def retrieve_fact_snippets(
        self, topic: str, countries: list[str], schools: list[str],
        limit: int = 4, max_snippet_chars: int = 450,
    ) -> list[dict]:
        """检索本地知识库文档并输出带隔离与官网覆盖声明的客观事实摘要。"""
        keywords = _extract_search_tokens([topic, *countries, *schools])
        hits = self._search(keywords, None, limit)
        snippets: list[dict] = []
        for hit in hits:
            raw_excerpt = hit.snippet
            try:
                preview = self.read_document_preview(hit.category_id, hit.relative_path, max_chars=2400)
                body = preview.excerpt
                lower = body.casefold()
                first = min((lower.index(word) for word in keywords if word in lower), default=0)
                start = max(0, first - 80)
                raw_excerpt = body[start:start + max_snippet_chars * 2] or body
            except (OSError, ValueError):
                pass
            _, isolation, notice = KB_CATEGORY_SPECS[hit.category_id]
            snippets.append(dict(
                category_id=hit.category_id,
                category_name=hit.category_name,
                name=hit.name,
                relative_path=hit.relative_path,
                fact_only_isolation=isolation,
                snippet=_sanitize_fact_snippet(raw_excerpt, isolation, max_snippet_chars),
                rule_note=notice,
            ))
        return snippets
