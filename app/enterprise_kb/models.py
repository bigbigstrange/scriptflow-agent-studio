"""企业知识库 V2 核心数据模型与常量定义。"""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

AssetKind = Literal[
    "官方与行业",
    "企业与产品",
    "专业经验",
    "真实案例",
    "客户痛点",
    "表达素材",
]

ALL_ASSET_KINDS: tuple[AssetKind, ...] = (
    "官方与行业",
    "企业与产品",
    "专业经验",
    "真实案例",
    "客户痛点",
    "表达素材",
)

# 允许企业预授权自动启用的常规类别（含经三层自动脱敏复检通过的真实案例）
AUTO_POLICY_KINDS: tuple[AssetKind, ...] = (
    "企业与产品",
    "专业经验",
    "真实案例",
    "客户痛点",
    "表达素材",
)

CardStatus = Literal["active", "verify", "review", "quarantined", "disabled"]
ConfidenceLevel = Literal["high", "medium", "low"]
Volatility = Literal["high", "medium", "low"]
ProcessingMode = Literal["cloud_flash", "local_ollama"]

VOLATILITY_HOURS: dict[Volatility, int] = {
    "high": 24,
    "medium": 24 * 7,
    "low": 24 * 30,
}

ASSET_USAGE_RULES: dict[AssetKind, str] = {
    "官方与行业": "仅使用经核实的适用版本，必须保留原文前提条件与结论强度，严禁外推到其他地区、型号或年份。",
    "企业与产品": "仅客观呈现本企业服务与产品能力，受商业浓度控制，不作跨行业结论或绝对化效果承诺。",
    "专业经验": "必须翻译成观众听得懂的生活化场景与可执行动作，严禁照抄内部书面培训腔，不得包装成官方强制规定。",
    "真实案例": "强制使用团队第三人称脱敏表述（如“我们团队之前遇到过一位……”），严禁冒充当前 IP 亲身经历或编造未给出数字。",
    "客户痛点": "仅用于开场提问、冲突切入与情绪共鸣，不得作为客观统计数据或真实客户个案引用。",
    "表达素材": "仅参考抽象叙事节奏与结构技巧，严禁复用原稿具体事实、旧数字、人设称谓或固定口头禅。",
}


class ParsedBlock(BaseModel):
    """文档结构化解析后的单个语义块。"""
    block_index: int
    node_type: Literal["paragraph", "list", "qa", "case", "table_row", "slide"]
    section_path: str = ""
    location: str = ""
    raw_text: str
    char_count: int = 0


class CandidateUrl(BaseModel):
    """从企业文档中自动发现的候选公开官网链接。"""
    url: str
    domain: str
    location: str = ""
    section_path: str = ""


class ParseResult(BaseModel):
    """多格式文档解析与语义分块结果。"""
    filename: str
    extension: str
    total_chars: int
    blocks: list[ParsedBlock] = Field(default_factory=list)
    candidate_urls: list[CandidateUrl] = Field(default_factory=list)
    filtered_noise_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class KBFileRecord(BaseModel):
    """原始上传文件台账。"""
    file_id: str
    team_id: str
    category_id: str
    name: str
    relative_path: str
    extension: str
    revision: str
    size_bytes: int = 0
    status: Literal["unprocessed", "processing", "ready", "failed"] = "unprocessed"
    processing_mode: ProcessingMode = "cloud_flash"
    industry: str = "通用"
    block_count: int = 0
    card_count: int = 0
    active_count: int = 0
    verify_count: int = 0
    review_count: int = 0
    quarantined_count: int = 0
    error: str = ""
    hint_kind: str = ""
    updated_at: str = ""


class KBCard(BaseModel):
    """企业知识库最小语义知识卡片。"""
    card_id: str
    team_id: str
    file_id: str
    file_revision: str
    source_label: str
    kind: AssetKind
    status: CardStatus
    title: str = ""
    content: str
    structured: dict[str, Any] = Field(default_factory=dict)
    industry: str = "通用"
    market: str = ""
    section_path: str = ""
    location: str = ""
    raw_excerpt: str = ""
    confidence: ConfidenceLevel = "high"
    rationale: str = ""
    reason: str = ""
    anonymized: bool = False
    case_ownership: str = ""  # "", "team_third_person", "ip_personal"
    company_wide: bool = True
    allowed_ip_ids: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    official_source_id: str = ""
    version: int = 1
    created_at: str = ""
    updated_at: str = ""


class OfficialSourceRecord(BaseModel):
    """官网原页核验台账。"""
    source_id: str
    team_id: str
    url: str
    domain: str
    title: str
    industry: str = "通用"
    subjects: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    required_terms: list[str] = Field(default_factory=list)
    region: str = "通用"
    edition: str = "现行版本"
    volatility: Volatility = "medium"
    core_fact: str
    certainty: str = "通常"
    preconditions: str = ""
    forbidden_extrapolation: str = ""
    excerpt: str = ""
    etag: str = ""
    last_modified: str = ""
    body_sha256: str = ""
    status: Literal["valid", "changed", "error", "revoked", "pending"] = "valid"
    last_error: str = ""
    checked_at: str = ""
    updated_at: str = ""
    version: int = 1


class PolicyConfig(BaseModel):
    """团队企业预授权与整理模式配置。"""
    version: int = 0
    enabled_kinds: list[AssetKind] = Field(default_factory=lambda: list(AUTO_POLICY_KINDS))
    permission: str = ""
    processing_mode: ProcessingMode = "cloud_flash"
    auto_anonymize_cases: bool = True
    updated_by: str = ""
    updated_at: str = ""


class SearchBudgetConfig(BaseModel):
    """Search API 兜底搜索预算护栏配置。"""
    daily_limit: int = 30
    monthly_limit: int = 300
    today_used: int = 0
    month_used: int = 0
    cache_hits_month: int = 0
    direct_fetch_hits_month: int = 0
    degraded: bool = False


class CardUpdateInput(BaseModel):
    """管理员卡片级轻量纠偏输入。"""
    kind: AssetKind | None = None
    status: CardStatus | None = None
    title: str | None = None
    content: str | None = None
    industry: str | None = None
    market: str | None = None
    tags: list[str] | None = None
    company_wide: bool | None = None
    allowed_ip_ids: list[str] | None = None
    source_label: str | None = None


class PolicyUpdateInput(BaseModel):
    """更新企业预授权与模型路线输入。"""
    enabled_kinds: list[AssetKind] = Field(default_factory=list)
    permission: str = Field(default="", max_length=240)
    processing_mode: ProcessingMode = "cloud_flash"
    auto_anonymize_cases: bool = True
    confirmed: Literal[True]


class SearchBudgetUpdateInput(BaseModel):
    daily_limit: int = Field(ge=0, le=5000)
    monthly_limit: int = Field(ge=0, le=50000)
