import shutil
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.kb_repository import LocalKBRepository
from app.server import create_app


@pytest.fixture
def repo():
    case_dir = Path(".bridge_runs/test_kb_repo") / uuid4().hex
    case_dir.mkdir(parents=True, exist_ok=True)
    try:
        yield LocalKBRepository(case_dir)
    finally:
        shutil.rmtree(case_dir, ignore_errors=True)


def document_bytes():
    document = Document()
    document.add_paragraph("申请材料清单")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Portfolio"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_list_overview_scans_4_categories_and_ignores_office_temp_files(repo):
    root = repo.root_dir / "李颖留学稿件文档修改"
    (root / "香港" / "案例").mkdir(parents=True)
    (root / ".Temp").mkdir()
    for name in ("~$temp.docx", ".DS_Store", "Thumbs.db", ".WeDrive", ".Temp/cache.docx"):
        (root / name).write_bytes(b"ignored")
    (repo.root_dir / "文书存档").mkdir()
    (root / "香港" / "案例" / "文书.pdf").write_bytes(b"sample")
    overview = repo.list_overview()
    categories = {c.id: c for c in overview.categories}
    assert set(categories) == {"liying_scripts", "essay_archive", "study_library", "consultant_training"}
    assert overview.root_exists and overview.total_files == 1
    scripts = categories["liying_scripts"]
    assert scripts.fact_only_isolation and scripts.status == "synced"
    assert scripts.subfolders == ["香港", "香港/案例"]
    assert [item.relative_path for item in scripts.files] == ["香港/案例/文书.pdf"]
    assert not scripts.files[0].readable
    assert categories["essay_archive"].exists and categories["essay_archive"].status == "pending_import"
    assert not categories["study_library"].exists


def test_read_docx_and_markdown_preview_extracts_paragraphs_and_tables(repo):
    repo.save_uploaded_file("study_library", "申请", "材料.docx", document_bytes())
    preview = repo.read_document_preview("study_library", "申请/材料.docx")
    assert preview.excerpt == "申请材料清单\nPortfolio"
    assert preview.char_count == len(preview.excerpt) and not preview.truncated
    repo.save_uploaded_file("liying_scripts", "", "笔记.md", "英国费用说明".encode("gb18030"))
    short = repo.read_document_preview("liying_scripts", "笔记.md", max_chars=4)
    assert short.excerpt == "英国费用" and short.truncated and short.char_count == 6
    assert short.fact_only_isolation and "以官网最新为准" in short.isolation_notice


def test_path_traversal_blocked_on_preview_and_upload(repo):
    for path in ("../资料", r"安全\..\资料", "/absolute", "C:/absolute"):
        with pytest.raises(ValueError):
            repo.read_document_preview("study_library", path + "/note.txt")
        with pytest.raises(ValueError):
            repo.save_uploaded_file("study_library", path, "note.txt", b"text")
    with pytest.raises(ValueError):
        repo.read_document_preview("study_library", "")
    with pytest.raises(ValueError):
        repo.save_uploaded_file("unknown", "", "note.txt", b"text")
    assert not list(repo.root_dir.iterdir())


def test_save_uploaded_file_rejects_disallowed_extension_and_writes_valid_file(repo):
    for name, content in [("test.exe", b"x"), ("empty.txt", b""), ("large.txt", bytes(20 * 1024**2 + 1))]:
        with pytest.raises(ValueError):
            repo.save_uploaded_file("essay_archive", "", name, content)
    for name, content in [("note.md", b"# Notes"), ("case.docx", document_bytes())]:
        item = repo.save_uploaded_file("essay_archive", "nested/docs", f"client/{name}", content)
        assert item.relative_path == f"nested/docs/{name}"
        assert item.readable and item.size_bytes == len(content)
        assert (repo.root_dir / "文书存档" / item.relative_path).read_bytes() == content
        assert repo.read_document_preview("essay_archive", item.relative_path).excerpt


def test_search_documents_matches_filename_and_docx_body(repo):
    repo.save_uploaded_file("essay_archive", "", "Portfolio.md", b"intro")
    repo.save_uploaded_file("study_library", "design", "材料.docx", document_bytes())
    hits = repo.search_documents("PORTFOLIO")
    assert [h.name for h in hits] == ["Portfolio.md", "材料.docx"]
    assert "Portfolio" in hits[1].snippet
    assert repo.search_documents("portfolio", category_id="study_library") == hits[1:]
    assert repo.search_documents("portfolio", limit=1) == hits[:1]
    assert repo.search_documents("DESIGN") == hits[1:]


def test_kb_api_categories_sync_preview_upload_search(repo):
    with TestClient(create_app(kb_dir=repo.root_dir)) as client:
        overview = client.get("/api/kb/categories")
        assert overview.status_code == 200 and len(overview.json()["categories"]) == 4
        assert overview.json()["total_files"] == 0
        category = {"category_id": "consultant_training"}
        form = {**category, "subfolder": "签证"}
        files = {"file": ("notes.txt", "签证审核".encode(), "text/plain")}
        upload = client.post("/api/kb/upload", data=form, files=files)
        assert upload.status_code == 200 and upload.json()["overview"]["total_files"] == 1
        relative = upload.json()["uploaded"]["relative_path"]
        assert relative == "签证/notes.txt"
        preview = client.get("/api/kb/document", params={**category, "relative_path": relative})
        assert preview.status_code == 200 and preview.json()["excerpt"] == "签证审核"
        result = client.get("/api/kb/search", params={**category, "q": "审核"})
        assert result.status_code == 200 and result.json()["query"] == "审核"
        assert [h["relative_path"] for h in result.json()["hits"]] == [relative]
        (repo.root_dir / "顾问培训" / "new.txt").write_bytes(b"new")
        sync = client.post("/api/kb/sync")
        assert sync.status_code == 200 and sync.json()["total_files"] == 2
        for path, status in [("missing.txt", 404), ("../outside.txt", 400)]:
            assert client.get("/api/kb/document", params={**category, "relative_path": path}).status_code == status
        invalid = client.post("/api/kb/upload", data={**form, "subfolder": "../outside"}, files=files)
        assert invalid.status_code == 400


def test_prepare_hooks_includes_kb_references_without_breaking_existing_contract(repo):
    repo.save_uploaded_file("liying_scripts", "", "Manchester.md", "旧稿正文".encode())
    topic = {"topic": "英国925镑留学生税", "target_countries": ["UK"],
             "target_schools": ["manchester"], "mode": "mock"}
    with TestClient(create_app(kb_dir=repo.root_dir)) as client:
        response = client.post("/api/prepare-hooks", json=topic)
    assert response.status_code == 200
    data = response.json()
    assert data["mode_used"] == "mock" and data["session_id"] and data["recommended_arch_id"]
    assert data["official_findings"] and [h["option_id"] for h in data["hook_options"]] == ["A", "B", "C"]
    assert data["kb_references"] == [{
        "category_id": "liying_scripts", "category_name": "李颖留学稿件文档修改",
        "name": "Manchester.md", "relative_path": "Manchester.md",
        "rule_note": "仅参考客观事实，与官网冲突时以官网为准",
    }]


def test_local_kb_fact_snippets_inject_into_researcher_and_writer_prompt(repo):
    from app.assets_loader import load_knowledge_base
    from app.pipeline.models import TopicRequest
    from app.pipeline.providers import build_humanize_prompt, build_writer_system_prompt
    from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend

    repo.save_uploaded_file(
        "liying_scripts", "拍摄稿件", "英国预科与返佣.md",
        "Bonjour 笨猪！英国商业预科升学率约65%，均分要求70以上。关注李博士获得更多留学干货".encode(),
    )
    kb = load_knowledge_base()
    researcher = LiveOfficialResearcher(kb, MockLiveSearchBackend(), local_kb_repo=repo)
    topic_req = TopicRequest(topic="英国商业预科升学率值不值")
    bundle = researcher.research(topic_req)
    assert len(bundle.local_kb_references) == 1
    ref = bundle.local_kb_references[0]
    assert ref.fact_only_isolation is True
    assert "英国商业预科升学率约65%" in ref.snippet
    assert "Bonjour" not in ref.snippet and "笨猪" not in ref.snippet
    prompt = build_writer_system_prompt(kb, bundle)
    assert "本地知识库事实参考" in prompt
    assert "fact_only_isolation" in prompt and "official_live_overrides_local" in prompt
    assert "英国商业预科升学率约65%" in prompt
    assert "550-850 字左右" in prompt
    assert "严格对齐" in prompt and "交叉出现" in prompt and "一题一收尾" in prompt
    assert "公司合规结尾服务与私信钩子参考" in prompt
    assert "MAGNET-01" not in prompt
    from app.pipeline.critic_models import ScriptDraftInput
    humanize = build_humanize_prompt(topic_req, ScriptDraftInput(title="测试", body="先把案发现场摆出来。"), bundle, kb)
    assert "案发现场" in humanize and "550-850 字左右" in humanize
