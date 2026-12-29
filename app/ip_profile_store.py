"""全领域 IP 身份档案存储（按成员账号隔离，内置全领域通用与留学规划 1 号预设空间）。"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

_BEIJING_TZ = timezone(timedelta(hours=8))
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_IP_PROFILES_PATH = _REPO_ROOT / ".local_data" / "ip_profiles.json"

GENERAL_IP_PROFILE_ID = "general_creator"
STUDY_ABROAD_IP_PROFILE_ID = "study_abroad_liying"

TrafficMode = Literal["pure_organic", "organic_soft_hook"]

INDUSTRY_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "general",
        "label": "全领域通用",
        "default_audience": "关注该话题的普通观众",
        "placeholder": "输入任意领域选题，例如：今年买新能源车值不值得？20万预算怎么选不踩坑",
        "sample_topics": [
            "今年买新能源车值不值得？20万预算怎么选不踩坑",
            "35岁职场转型，先裸辞还是先攒退路？",
            "普通家庭买房，总价和地段到底怎么权衡？",
        ],
    },
    {
        "id": "study_abroad",
        "label": "留学与国际教育",
        "default_audience": "留学申请学生及家长",
        "placeholder": "输入留学选题，例如：英国商业预科值不值得读？双非均分80怎么直申QS前100",
        "sample_topics": [
            "英国925镑留学生税：苏格兰为何反而赢麻了",
            "申UCL选错专业录取率差20倍",
            "双非均分80怎么冲英国前百",
        ],
    },
    {
        "id": "automotive",
        "label": "汽车与新能源",
        "default_audience": "准备买车或换车的家庭与车主",
        "placeholder": "输入汽车选题，例如：20万预算买纯电还是增程？这3笔账不算出门就亏",
        "sample_topics": [
            "今年买新能源车值不值得？先算清这三笔账",
            "纯电和增程到底怎么选？别被销售话术绕进去",
            "电池质保条款里的3个文字游戏，买车前必看",
        ],
    },
    {
        "id": "law",
        "label": "法律与合规咨询",
        "default_audience": "面临法律风险或合同纠纷的普通人及企业主",
        "placeholder": "输入法律选题，例如：签劳务合同最容易踩的3个坑，签错一分赔偿拿不到",
        "sample_topics": [
            "公司变相降薪逼退，这3个动作千万别乱做",
            "婚前买房加名就稳了？看懂法律实务再拍板",
            "合伙创业签协议，漏掉这一条最容易撕破脸",
        ],
    },
    {
        "id": "finance",
        "label": "财经、财税与理财",
        "default_audience": "关注资产配置、财税规划的个人及中小老板",
        "placeholder": "输入财经选题，例如：存款利率一降再降，普通家庭闲钱怎么放更稳",
        "sample_topics": [
            "利率下行期，普通家庭存钱最容易踩的3个误区",
            "小微企业做账报税，哪些红线碰一次就出事",
            "买保险最容易多花冤枉钱的4个坑",
        ],
    },
    {
        "id": "career",
        "label": "职场、猎头与求职",
        "default_audience": "正在求职、跳槽或谋求晋升的职场人",
        "placeholder": "输入职场选题，例如：面试聊得挺好却没下文，其实问题出在谈薪顺序",
        "sample_topics": [
            "条件很好却面试全挂，其实把谈薪顺序做反了",
            "30岁以后跳槽，到底看平台还是看涨幅",
            "简历写了三页没人看？HR真正筛的只有这三行",
        ],
    },
    {
        "id": "real_estate",
        "label": "房产与家装家居",
        "default_audience": "刚需购房、改善置换或准备装修的家庭",
        "placeholder": "输入房产/家装选题，例如：今年买二手房，砍价前必须先查清楚这3件事",
        "sample_topics": [
            "预算300万买二手房，避开这3类最难转手的户型",
            "全包还是半包？装修公司报价单里藏得最深的增项",
            "老破小和远郊次新房，普通家庭到底怎么选",
        ],
    },
    {
        "id": "business",
        "label": "商业创业与实体经营",
        "default_audience": "实体店老板、个体创业者与中小企业主",
        "placeholder": "输入商业选题，例如：开一家社区小店，为什么90%的人死在选址和房租",
        "sample_topics": [
            "手里有30万想开店，先算清这笔回本账再签合同",
            "流量贵到投不起，高客单服务怎么做自然流获客",
            "员工留不住不是钱少，是激励结构设计反了",
        ],
    },
    {
        "id": "health_beauty",
        "label": "医疗健康与美业护肤",
        "default_audience": "关注健康管理、抗衰护肤与科学变美的消费者",
        "placeholder": "输入健康/护肤选题，例如：动辄上千的贵妇面霜，真正起作用的成分就这几个",
        "sample_topics": [
            "熬夜垮脸狂买护肤品？先搞清这3个底层原因",
            "体检报告里的结节和指标异常，哪些真要紧",
            "减脂期越吃越少反而掉秤慢？代谢真相一次讲透",
        ],
    },
    {
        "id": "custom",
        "label": "其他细分行业",
        "default_audience": "关注本领域的精准受众",
        "placeholder": "输入你想拍的口播选题…",
        "sample_topics": [],
    },
)

INDUSTRY_LABEL_MAP: dict[str, str] = {item["id"]: item["label"] for item in INDUSTRY_PRESETS}


def _now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat(timespec="seconds")


class IPProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    profile_id: str = Field(default_factory=lambda: f"ip_{uuid4().hex[:10]}")
    allowed_account_ids: list[str] = Field(default_factory=list)
    access_version: int = 1
    owner_key: str = "system"
    is_builtin: bool = False
    name: str = Field(min_length=1, max_length=60)
    industry: str = "general"
    industry_label: str = "全领域通用"
    persona_name: str = ""
    persona_bio: str = ""
    target_audience: str = "关注该话题的普通观众"
    business_scope: str = ""
    tone_notes: str = ""
    forbidden_terms: list[str] = Field(default_factory=list)
    knowledge_notes: str = ""
    trusted_domains: list[str] = Field(default_factory=list)
    default_traffic_mode: TrafficMode = "pure_organic"
    created_at: str = Field(default_factory=_now_iso)
    updated_at: str = Field(default_factory=_now_iso)

    def to_prompt_context(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "industry": self.industry,
            "industry_label": self.industry_label or INDUSTRY_LABEL_MAP.get(self.industry, self.industry),
            "persona_name": self.persona_name.strip(),
            "persona_bio": self.persona_bio.strip(),
            "target_audience": self.target_audience.strip(),
            "business_scope": self.business_scope.strip(),
            "tone_notes": self.tone_notes.strip(),
            "forbidden_terms": [t.strip() for t in self.forbidden_terms if t and t.strip()],
            "knowledge_notes": self.knowledge_notes.strip(),
            "trusted_domains": [d.strip().lower() for d in self.trusted_domains if d and d.strip()],
        }


class IPProfileCreatePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=60)
    industry: str = "general"
    industry_label: str = ""
    persona_name: str = Field(default="", max_length=40)
    persona_bio: str = Field(default="", max_length=300)
    target_audience: str = Field(default="", max_length=120)
    business_scope: str = Field(default="", max_length=300)
    tone_notes: str = Field(default="", max_length=300)
    forbidden_terms: list[str] = Field(default_factory=list)
    knowledge_notes: str = Field(default="", max_length=8000)
    trusted_domains: list[str] = Field(default_factory=list)
    default_traffic_mode: TrafficMode = "pure_organic"


class IPProfileUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, min_length=1, max_length=60)
    industry: str | None = None
    industry_label: str | None = None
    persona_name: str | None = Field(default=None, max_length=40)
    persona_bio: str | None = Field(default=None, max_length=300)
    target_audience: str | None = Field(default=None, max_length=120)
    business_scope: str | None = Field(default=None, max_length=300)
    tone_notes: str | None = Field(default=None, max_length=300)
    forbidden_terms: list[str] | None = None
    knowledge_notes: str | None = Field(default=None, max_length=8000)
    trusted_domains: list[str] | None = None
    default_traffic_mode: TrafficMode | None = None


def builtin_ip_profiles() -> list[IPProfile]:
    """返回内置的 2 套核心空间：全领域通用（不绑定人设）+ 留学规划 1 号完整空间。"""
    return [
        IPProfile(
            profile_id=GENERAL_IP_PROFILE_ID,
            owner_key="system",
            is_builtin=True,
            name="全领域通用（不限行业）",
            industry="general",
            industry_label="全领域通用",
            persona_name="",
            persona_bio="",
            target_audience="关注该话题的普通观众",
            business_scope="",
            tone_notes="以懂行的客观内行人视角直接拆透问题，不捏造头衔或虚构个人背景。",
            forbidden_terms=[],
            knowledge_notes="",
            trusted_domains=[],
            default_traffic_mode="pure_organic",
            created_at="2026-12-28T00:00:00+08:00",
            updated_at="2026-12-28T00:00:00+08:00",
        ),
        IPProfile(
            profile_id=STUDY_ABROAD_IP_PROFILE_ID,
            owner_key="system",
            is_builtin=True,
            name="李颖博士 · 留学规划",
            industry="study_abroad",
            industry_label="留学与国际教育",
            persona_name="李颖博士",
            persona_bio="9年高端留学规划经验，浙大保送、南洋理工全奖硕、范德堡全奖博",
            target_audience="留学申请学生及家长",
            business_scope="英港新澳美欧高端本硕博留学规划、选校定位与申请策略",
            tone_notes="统一以老师/李颖博士出镜，严禁自称学姐/学长。",
            forbidden_terms=["Bonjour", "笨猪", "免费送iPad", "推荐商业预科"],
            knowledge_notes="",
            trusted_domains=[],
            default_traffic_mode="pure_organic",
            created_at="2026-12-28T00:00:00+08:00",
            updated_at="2026-12-28T00:00:00+08:00",
        ),
    ]


class IPProfileStore:
    """持久化与按成员隔离的 IP 档案仓库。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_IP_PROFILES_PATH
        self._lock = RLock()
        self._custom_profiles: dict[str, IPProfile] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for row in raw:
                    profile = IPProfile.model_validate(row)
                    if not profile.is_builtin:
                        self._custom_profiles[profile.profile_id] = profile
        except Exception:
            self._custom_profiles = {}

    def _persist_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self._custom_profiles.values(), key=lambda p: p.created_at, reverse=True)
        payload = json.dumps([p.model_dump(mode="json") for p in ordered], ensure_ascii=False, indent=2)
        tmp = self.path.with_name(f".{self.path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        tmp.unlink(missing_ok=True)

    def list_profiles(self, *, operator_key: str = "", is_admin: bool = True) -> list[IPProfile]:
        builtins = builtin_ip_profiles()
        op = (operator_key or "").strip()
        with self._lock:
            customs = sorted(self._custom_profiles.values(), key=lambda p: p.updated_at, reverse=True)
        if is_admin:
            visible = customs
        else:
            visible = [p for p in customs if p.owner_key == op or op in p.allowed_account_ids]
        return [*builtins, *visible]

    def get_profile(
        self,
        profile_id: str | None,
        *,
        operator_key: str = "",
        is_admin: bool = True,
    ) -> IPProfile | None:
        pid = (profile_id or "").strip()
        if not pid:
            return None
        for b in builtin_ip_profiles():
            if b.profile_id == pid:
                return b
        with self._lock:
            found = self._custom_profiles.get(pid)
        if found is None:
            return None
        if not is_admin and found.owner_key != operator_key.strip() and operator_key not in found.allowed_account_ids:
            return None
        return found

    def resolve_or_default(
        self,
        profile_id: str | None,
        *,
        operator_key: str = "",
        is_admin: bool = True,
        default_profile_id: str = STUDY_ABROAD_IP_PROFILE_ID,
    ) -> IPProfile:
        found = self.get_profile(profile_id, operator_key=operator_key, is_admin=is_admin)
        if found is not None:
            return found
        fallback = self.get_profile(default_profile_id)
        assert fallback is not None
        return fallback

    def create_profile(self, payload: IPProfileCreatePayload, *, owner_key: str) -> IPProfile:
        industry = (payload.industry or "general").strip().lower() or "general"
        label = (payload.industry_label or "").strip() or INDUSTRY_LABEL_MAP.get(industry, industry)
        preset = next((item for item in INDUSTRY_PRESETS if item["id"] == industry), INDUSTRY_PRESETS[0])
        audience = payload.target_audience.strip() or preset["default_audience"]
        now = _now_iso()
        profile = IPProfile(
            owner_key=(owner_key or "default").strip() or "default",
            is_builtin=False,
            name=payload.name.strip(),
            industry=industry,
            industry_label=label,
            persona_name=payload.persona_name.strip(),
            persona_bio=payload.persona_bio.strip(),
            target_audience=audience,
            business_scope=payload.business_scope.strip(),
            tone_notes=payload.tone_notes.strip(),
            forbidden_terms=[t.strip() for t in payload.forbidden_terms if t and t.strip()],
            knowledge_notes=payload.knowledge_notes.strip(),
            trusted_domains=[d.strip().lower() for d in payload.trusted_domains if d and d.strip()],
            default_traffic_mode=payload.default_traffic_mode,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._custom_profiles[profile.profile_id] = profile
            self._persist_locked()
        return profile

    def update_profile(
        self,
        profile_id: str,
        payload: IPProfileUpdatePayload,
        *,
        operator_key: str,
        is_admin: bool = False,
    ) -> IPProfile:
        pid = profile_id.strip()
        if pid in {GENERAL_IP_PROFILE_ID, STUDY_ABROAD_IP_PROFILE_ID}:
            raise ValueError("系统内置空间不可修改，请新建自定义 IP 档案")
        with self._lock:
            existing = self._custom_profiles.get(pid)
            if existing is None:
                raise KeyError(f"找不到 IP 档案：{pid}")
            if not is_admin and existing.owner_key != (operator_key or "").strip():
                raise PermissionError("只能编辑自己创建的 IP 档案")
            patch = payload.model_dump(exclude_none=True)
            if "industry" in patch:
                patch["industry"] = (patch["industry"] or "general").strip().lower() or "general"
                if "industry_label" not in patch or not str(patch.get("industry_label") or "").strip():
                    patch["industry_label"] = INDUSTRY_LABEL_MAP.get(patch["industry"], patch["industry"])
            if "forbidden_terms" in patch:
                patch["forbidden_terms"] = [t.strip() for t in patch["forbidden_terms"] if t and t.strip()]
            if "trusted_domains" in patch:
                patch["trusted_domains"] = [d.strip().lower() for d in patch["trusted_domains"] if d and d.strip()]
            patch["updated_at"] = _now_iso()
            updated = existing.model_copy(update=patch)
            updated.access_version += 1
            self._custom_profiles[pid] = updated
            self._persist_locked()
            return updated

    def grant(self, profile_id: str, recipients: list[str], version: int | None = None) -> IPProfile:
        with self._lock:
            profile = self._custom_profiles.get(profile_id)
            if profile is None:
                raise KeyError(profile_id)
            if version is not None and version != profile.access_version:
                raise ValueError("IP 授权已变化，请刷新后再操作")
            if sorted(set(recipients)) == sorted(profile.allowed_account_ids):
                return profile
            updated = profile.model_copy(update={
                "allowed_account_ids": sorted(set(recipients)),
                "access_version": profile.access_version + 1,
                "updated_at": _now_iso(),
            })
            self._custom_profiles[profile_id] = updated
            self._persist_locked()
            return updated

    def delete_profile(self, profile_id: str, *, operator_key: str, is_admin: bool = False) -> bool:
        pid = profile_id.strip()
        if pid in {GENERAL_IP_PROFILE_ID, STUDY_ABROAD_IP_PROFILE_ID}:
            raise ValueError("系统内置空间不可删除")
        with self._lock:
            existing = self._custom_profiles.get(pid)
            if existing is None:
                return False
            if not is_admin and existing.owner_key != (operator_key or "").strip():
                raise PermissionError("只能删除自己创建的 IP 档案")
            self._custom_profiles.pop(pid, None)
            self._persist_locked()
            return True
