"""全领域 IP 档案隔离 + 解除写稿/核验/红线留学硬编码专项单元测试。"""

import shutil
import time
from pathlib import Path

from fastapi.testclient import TestClient
from team_client import login_headers

from app.assets_loader import load_knowledge_base
from app.ip_profile_store import GENERAL_IP_PROFILE_ID, STUDY_ABROAD_IP_PROFILE_ID
from app.pipeline.critic import evaluate_script
from app.pipeline.critic_models import ScriptDraftInput
from app.pipeline.models import LiveOfficialEvidence, TopicRequest
from app.pipeline.providers import build_writer_system_prompt
from app.pipeline.researcher import LiveOfficialResearcher, MockLiveSearchBackend
from app.server import create_app
from app.style_packs import StylePackRegistry

MEMBER_A_HEADERS, MEMBER_B_HEADERS, ADMIN_HEADERS = {}, {}, {}


def _make_client(tmp_path: Path) -> TestClient:
    packs_dir = tmp_path / "style_packs"
    src_packs = Path(__file__).resolve().parents[1] / "style_packs"
    shutil.copytree(src_packs / "xiaolin", packs_dir / "xiaolin")
    api = create_app(
        history_path=tmp_path / "history.json",
        kb_dir=tmp_path / "kb",
        audit_path=tmp_path / "audit.json",
        accounts_path=tmp_path / "accounts.json",
        rules_path=tmp_path / "rules.json",
        proposals_path=tmp_path / "proposals.json",
        hot_news_path=tmp_path / "hot_news.json",
        mcp_guard_path=tmp_path / "mcp_guard.json",
        style_packs_dir=packs_dir,
        disassembly_jobs_path=tmp_path / "disassembly_jobs.json",
        creator_kb_dir=tmp_path / "creator_kb_docs",
        asr_cache_dir=tmp_path / "asr_cache",
        ip_profiles_path=tmp_path / "ip_profiles.json",
    )
    MEMBER_A_HEADERS.update(login_headers(api, "alice"))
    MEMBER_B_HEADERS.update(login_headers(api, "bob"))
    ADMIN_HEADERS.update(login_headers(api, "testadmin", "admin"))
    return TestClient(api)


def test_ip_profile_crud_and_member_isolation(tmp_path: Path):
    client = _make_client(tmp_path)

    # 内置两个空间：全领域通用 + 留学规划
    resp = client.get("/api/ip-profiles", headers=MEMBER_A_HEADERS)
    assert resp.status_code == 200
    ids = [p["profile_id"] for p in resp.json()["profiles"]]
    assert GENERAL_IP_PROFILE_ID in ids
    assert STUDY_ABROAD_IP_PROFILE_ID in ids

    # 成员 A 创建汽车领域 IP 档案
    created = client.post(
        "/api/ip-profiles",
        headers=MEMBER_A_HEADERS,
        json={
            "name": "张工聊电车",
            "industry": "automotive",
            "persona_name": "张工",
            "persona_bio": "10年新能源汽车三电研发工程师",
            "target_audience": "预算15到30万准备买车的家庭",
            "knowledge_notes": "2026年新能源汽车购置税减免政策调整，三电质保须看首任车主条款。",
            "forbidden_terms": ["某品牌黑料", "保值神车"],
        },
    )
    assert created.status_code == 200, created.text
    profile = created.json()["profile"]
    pid = profile["profile_id"]
    assert profile["industry"] == "automotive"
    assert profile["industry_label"] == "汽车与新能源"

    # 成员隔离：B 看不到也无法改/删 A 的 IP
    ids_b = [p["profile_id"] for p in client.get("/api/ip-profiles", headers=MEMBER_B_HEADERS).json()["profiles"]]
    assert pid not in ids_b
    assert client.patch(f"/api/ip-profiles/{pid}", headers=MEMBER_B_HEADERS, json={"name": "越权修改"}).status_code == 403
    assert client.delete(f"/api/ip-profiles/{pid}", headers=MEMBER_B_HEADERS).status_code == 403

    # 内置空间受保护
    assert client.delete(f"/api/ip-profiles/{STUDY_ABROAD_IP_PROFILE_ID}", headers=ADMIN_HEADERS).status_code == 400

    # A 可正常修改并删除自己的 IP
    patched = client.patch(f"/api/ip-profiles/{pid}", headers=MEMBER_A_HEADERS, json={"persona_name": "老张工程师"})
    assert patched.status_code == 200
    assert patched.json()["profile"]["persona_name"] == "老张工程师"
    assert client.delete(f"/api/ip-profiles/{pid}", headers=MEMBER_A_HEADERS).status_code == 200


def test_universal_domain_prompt_and_research_have_zero_study_abroad_leakage():
    kb = load_knowledge_base()
    ev_evidence = LiveOfficialEvidence(
        title="工信部新能源汽车购置税政策解读",
        url="https://www.miit.gov.cn/ev-tax-2026",
        domain="miit.gov.cn",
        category="industry_authoritative_data",
        snippet="2026年起新能源汽车购置税减半征收，单车减税额不超过1.5万元。",
        retrieved_at="2026-12-28T00:00:00Z",
        extracted_facts={"ev_tax_policy": "2026年起减半征收，上限1.5万元"},
    )
    backend = MockLiveSearchBackend(evidences=[ev_evidence])
    researcher = LiveOfficialResearcher(kb, search_backend=backend)
    req = TopicRequest(
        topic="今年是否能买新能源车，性价比高不高",
        target_countries=["UK"],  # 即使误传国家，非留学行业也应彻底忽略
        target_audience="预算20万准备买车的家庭",
        ip_profile_id="ip_ev_test",
        industry="automotive",
        ip_context={
            "industry": "automotive",
            "industry_label": "汽车与新能源",
            "persona_name": "张工",
            "persona_bio": "10年新能源三电工程师",
            "forbidden_terms": ["保值神车"],
            "knowledge_notes": "三电终身质保通常绑定首任非营运车主且须在4S店保养。",
            "trusted_domains": ["miit.gov.cn"],
        },
    )
    research = researcher.research(req)
    assert research.domain_mode == "automotive"
    assert research.country_codes == []
    assert research.school_ids == []
    assert research.matched_case_ids == []
    assert research.recommended_magnet_id is None
    assert any(c["category"] == "industry_authoritative_data" for c in backend.recorded_calls)
    assert any(f.field_name == "ev_tax_policy" for f in research.resolved_facts)

    pack = StylePackRegistry().get_pack("xiaolin")
    prompt = build_writer_system_prompt(
        kb, research, selected_architecture_id="ideal_model_plus_friction",
        style_pack=pack, traffic_mode="pure_organic", ip_context=req.ip_context,
    )
    assert "张工" in prompt
    assert "三电终身质保" in prompt
    assert "2026年起减半征收" in prompt
    assert "banned_written_connectors" in prompt
    assert "情况一" in prompt
    assert "李颖博士" not in prompt
    assert "高端留学规划" not in prompt
    assert "推荐商业预科" not in prompt
    assert "Bonjour" not in prompt

    # Critic 在非留学模式下应校验 IP 自定义避讳词与全领域书面/清单词，不误报留学旧稿红线
    bad_draft = ScriptDraftInput(
        title="今年买电车值吗？",
        body="今年买电车先看政策红利和硬指标。\n情况一，别听人瞎吹保值神车，实际上电池质保条款要一条条看。\n说白了，把购置税、保险和补能条件算明白再拍板。",
    )
    report = evaluate_script(
        bad_draft, kb=kb, style_pack=pack, traffic_mode="pure_organic",
        domain_mode="automotive", extra_forbidden_terms=["保值神车"],
    )
    codes = {v.code for v in report.violations}
    assert "IP_FORBIDDEN_TERM_HIT" in codes
    assert "WRITTEN_JARGON_WARNING" in codes
    assert "OLD_SCRIPT_PHRASE_HIT" not in codes


def test_batch_generate_with_general_ip_avoids_study_abroad_content(tmp_path: Path):
    client = _make_client(tmp_path)
    resp = client.post(
        "/api/generate-batch",
        headers=MEMBER_A_HEADERS,
        json={
            "topic": "今年是否能买新能源车，性价比高不高",
            "architecture_ids": ["ideal_model_plus_friction"],
            "ip_profile_id": GENERAL_IP_PROFILE_ID,
            "mode": "mock",
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    deadline = time.monotonic() + 10
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/generate-batch/{job['job_id']}", headers=MEMBER_A_HEADERS).json()

    assert job["status"] == "done", job
    script = job["items"][0]["script"]
    body = script["body"]
    assert "李颖" not in body
    assert "留学" not in body
    assert "选校" not in body
