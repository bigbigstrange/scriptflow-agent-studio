"""方案 B 多原型博主风格包注册表与热加载器（业务底座与风格包解耦）。

目录约定：
    <repo_root>/style_packs/<pack_id>/
      - manifest.yaml          画像、原型、字数/断句边界、呈现形态、防串台禁词表
      - patterns.yaml          钩子、承接桥、3–5套主干叙事架构、节奏阀、比喻池
      - oral_style_bank.yaml   分槽口语衔接词、节奏微动作、书面转口语对照
      - golden_anchors.json    反套话红线、黄金示范稿（避同题）、一题一收尾示范
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import RLock
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

PUBLIC_PACKS = frozenset({"xiaolin", "bubugao", "yuanzhongxiaoxu"})
DEFAULT_STYLE_PACK_ID = "xiaolin"
DEFAULT_STYLE_PACKS_DIR: Path = Path(__file__).resolve().parents[1] / "style_packs"
REQUIRED_PACK_FILES = (
    "manifest.yaml",
    "patterns.yaml",
    "oral_style_bank.yaml",
    "golden_anchors.json",
)

ArchetypeType = Literal[
    "solo_deep_knowledge",
    "short_sharp_pain",
    "story_dialogue_reversal",
    "structured_carousel_note",
]
FormatType = Literal["solo_teleprompter", "multi_role_script", "carousel_cards"]

ARCHETYPE_LABELS: dict[str, str] = {
    "solo_deep_knowledge": "深度知识拆解",
    "short_sharp_pain": "短平快犀利避坑",
    "story_dialogue_reversal": "案例反转拆局",
    "structured_carousel_note": "干货攻略图文",
}

FORMAT_LABELS: dict[str, str] = {
    "solo_teleprompter": "单人口播提词器",
    "multi_role_script": "多角色台本",
    "carousel_cards": "分页图文卡片",
}


class _PackModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StylePackSourceSummary(_PackModel):
    platform: str = "xiaohongshu"
    sample_total: int = 0
    sample_selected: int = 0
    sample_filtered_out: int = 0
    disassembled_at: str = ""


class StylePackLengthPolicy(_PackModel):
    min_chars: int = Field(default=550, ge=80)
    target_min_chars: int = Field(default=700, ge=80)
    target_max_chars: int = Field(default=850, ge=120)
    max_chars: int = Field(default=1000, ge=150)
    max_sentence_chars: int = Field(default=25, ge=8, le=60)
    max_title_chars: int = Field(default=19, ge=8, le=35)


class StylePackPersonaAxes(_PackModel):
    sharpness: int = Field(default=3, ge=1, le=5)
    warmth: int = Field(default=3, ge=1, le=5)
    authority: int = Field(default=4, ge=1, le=5)
    storytelling: int = Field(default=3, ge=1, le=5)


class StylePackManifest(_PackModel):
    schema_version: str = "1.1"
    pack_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    tenant_id: str = "default"
    owner_key: str = "system"
    visibility: Literal["personal", "shared"] = "shared"
    industry_agnostic: bool = True
    public_persona_label: str = ""
    persona_axes: StylePackPersonaAxes = Field(default_factory=StylePackPersonaAxes)
    content_goals: list[str] = Field(default_factory=list)
    kb_doc_relative_path: str = ""
    industry_tags: list[str] = Field(default_factory=lambda: ["study_abroad"])
    archetype: ArchetypeType = "solo_deep_knowledge"
    format_type: FormatType = "solo_teleprompter"
    source_summary: StylePackSourceSummary = Field(default_factory=StylePackSourceSummary)
    length_policy: StylePackLengthPolicy = Field(default_factory=StylePackLengthPolicy)
    forbidden_identity_terms: list[str] = Field(default_factory=list)
    stripped_risk_patterns: list[str] = Field(default_factory=list)
    notes: str = ""


class StylePackHook(_PackModel):
    id: str
    name: str
    psychology: str = ""
    template: str = ""
    adaptation_hint: str = ""


class StylePackBridge(_PackModel):
    id: str
    name: str
    solves_flaw: str = ""
    logic: str = ""


class StylePackArchitecture(_PackModel):
    id: str
    name: str
    best_for: str = ""
    preview_summary: str = ""
    stages: list[str] = Field(min_length=1)


class StylePackRhythmValve(_PackModel):
    id: str
    name: str
    mechanism: str = ""
    triggers_or_phrases: list[str] = Field(default_factory=list)


class StylePackMetaphorPool(_PackModel):
    id: str
    name: str
    technique: str = ""


class StylePackPatternsMeta(_PackModel):
    version: str = "1.0.0"
    updated_at: str = ""
    archetype: str = ""
    description: str = ""


class StylePackPatterns(_PackModel):
    meta: StylePackPatternsMeta = Field(default_factory=StylePackPatternsMeta)
    hooks: list[StylePackHook] = Field(default_factory=list)
    bridges: list[StylePackBridge] = Field(default_factory=list)
    architectures: list[StylePackArchitecture] = Field(min_length=1)
    rhythm_valves: list[StylePackRhythmValve] = Field(default_factory=list)
    metaphor_pools: list[StylePackMetaphorPool] = Field(default_factory=list)


class StylePackOralSlot(_PackModel):
    slot_id: str
    name: str
    purpose: str = ""
    phrases: list[str] = Field(min_length=1)


class StylePackCadenceMove(_PackModel):
    id: str
    name: str
    technique: str = ""
    example: str = ""


class StylePackRewritePair(_PackModel):
    before: str
    after: str


class StylePackOralBankMeta(_PackModel):
    version: str = "1.0.0"
    updated_at: str = ""
    description: str = ""


class StylePackOralBank(_PackModel):
    meta: StylePackOralBankMeta = Field(default_factory=StylePackOralBankMeta)
    usage_rules: list[str] = Field(default_factory=list)
    transition_slots: list[StylePackOralSlot] = Field(default_factory=list)
    cadence_moves: list[StylePackCadenceMove] = Field(default_factory=list)
    written_to_oral_pairs: list[StylePackRewritePair] = Field(default_factory=list)


class StylePackGoldenAnchor(_PackModel):
    anchor_id: str
    title: str
    architecture_id: str = ""
    avoid_keywords: list[str] = Field(default_factory=list)
    body: str


class StylePackEndingExample(_PackModel):
    topic_type: str
    decision_point: str
    ending_example: str


class StylePackGoldenAnchors(_PackModel):
    schema_version: str = "1.0"
    version: str = "1.0.0"
    updated_at: str = ""
    anti_cliche_rules: list[str] = Field(default_factory=list)
    anchors: list[StylePackGoldenAnchor] = Field(default_factory=list)
    topic_specific_ending_examples: list[StylePackEndingExample] = Field(default_factory=list)
    ending_anti_copy_rule: str = ""


class StylePack(_PackModel):
    manifest: StylePackManifest
    patterns: StylePackPatterns
    oral_bank: StylePackOralBank
    golden_anchors: StylePackGoldenAnchors

    @property
    def pack_id(self) -> str:
        return self.manifest.pack_id

    @property
    def display_name(self) -> str:
        return self.manifest.display_name

    @property
    def is_default(self) -> bool:
        return self.manifest.pack_id == DEFAULT_STYLE_PACK_ID

    def get_architecture(self, arch_id: str | None = None) -> StylePackArchitecture:
        if arch_id:
            found = next((a for a in self.patterns.architectures if a.id == arch_id), None)
            if found is not None:
                return found
        return self.patterns.architectures[0]

    def has_architecture(self, arch_id: str | None) -> bool:
        return bool(arch_id and any(a.id == arch_id for a in self.patterns.architectures))

    def select_golden_anchors(self, topic: str = "", limit: int = 2) -> list[StylePackGoldenAnchor]:
        anchors = list(self.golden_anchors.anchors)
        if not anchors:
            return []
        topic_cf = topic.casefold()
        filtered = [
            item for item in anchors
            if not any(kw.casefold() in topic_cf for kw in item.avoid_keywords if kw)
        ]
        chosen = filtered if filtered else anchors[:1]
        return chosen[:limit]

    def to_api_summary(self) -> dict[str, Any]:
        m = self.manifest
        anchor_by_arch = {a.architecture_id: a for a in self.golden_anchors.anchors if a.architecture_id}
        fallback_anchor = self.golden_anchors.anchors[0] if self.golden_anchors.anchors else None
        arch_items = []
        for arch in self.patterns.architectures:
            sample = anchor_by_arch.get(arch.id) or fallback_anchor
            arch_items.append({
                "id": arch.id,
                "name": arch.name,
                "best_for": arch.best_for,
                "preview_summary": arch.preview_summary or arch.best_for,
                "stages": list(arch.stages),
                "example_title": sample.title if sample else "",
                "example_paragraphs": (
                    [p.strip() for p in sample.body.split("\n\n") if p.strip()]
                    if sample else []
                ),
            })
        return {
            "pack_id": m.pack_id,
            "display_name": m.display_name,
            "short_name": m.display_name.split("｜")[0].strip(),
            "public_persona_label": m.public_persona_label or m.display_name.split("｜")[-1].strip(),
            "tenant_id": m.tenant_id,
            "owner_key": m.owner_key,
            "visibility": m.visibility,
            "industry_agnostic": m.industry_agnostic,
            "persona_axes": m.persona_axes.model_dump(),
            "content_goals": list(m.content_goals),
            "kb_doc_relative_path": m.kb_doc_relative_path,
            "industry_tags": list(m.industry_tags),
            "archetype": m.archetype,
            "archetype_label": ARCHETYPE_LABELS.get(m.archetype, m.archetype),
            "format_type": m.format_type,
            "format_label": FORMAT_LABELS.get(m.format_type, m.format_type),
            "notes": m.notes,
            "is_default": m.pack_id == DEFAULT_STYLE_PACK_ID,
            "length_policy": m.length_policy.model_dump(),
            "forbidden_identity_terms": list(m.forbidden_identity_terms),
            "stripped_risk_patterns": list(m.stripped_risk_patterns),
            "transition_slots": [
                {"slot_id": s.slot_id, "name": s.name, "phrases": list(s.phrases)}
                for s in self.oral_bank.transition_slots
            ],
            "architectures": arch_items,
            "hooks": [h.model_dump() for h in self.patterns.hooks],
            "bridges": [b.model_dump() for b in self.patterns.bridges],
        }


def load_style_pack_from_dir(pack_dir: Path) -> StylePack:
    for fname in REQUIRED_PACK_FILES:
        if not (pack_dir / fname).is_file():
            raise FileNotFoundError(f"风格包目录 {pack_dir} 缺少必需文件：{fname}")
    manifest_raw = yaml.safe_load((pack_dir / "manifest.yaml").read_text(encoding="utf-8"))
    patterns_raw = yaml.safe_load((pack_dir / "patterns.yaml").read_text(encoding="utf-8"))
    oral_raw = yaml.safe_load((pack_dir / "oral_style_bank.yaml").read_text(encoding="utf-8"))
    golden_raw = json.loads((pack_dir / "golden_anchors.json").read_text(encoding="utf-8"))
    # 兼容历史字段名 xiaolin_cadence_moves
    if isinstance(oral_raw, dict) and "cadence_moves" not in oral_raw and "xiaolin_cadence_moves" in oral_raw:
        oral_raw = {**oral_raw, "cadence_moves": oral_raw["xiaolin_cadence_moves"]}
    return StylePack(
        manifest=StylePackManifest.model_validate(manifest_raw),
        patterns=StylePackPatterns.model_validate(patterns_raw),
        oral_bank=StylePackOralBank.model_validate(oral_raw),
        golden_anchors=StylePackGoldenAnchors.model_validate(golden_raw),
    )


class StylePackRegistry:
    """线程安全、基于文件 mtime 自动热加载的博主风格包注册表。"""

    def __init__(self, packs_dir: Path | None = None, *, include_public: bool = False):
        self.include_public = include_public
        env_dir = os.getenv("SCRIPTGEN_STYLE_PACKS_DIR", "").strip()
        self.packs_dir = packs_dir or (Path(env_dir) if env_dir else DEFAULT_STYLE_PACKS_DIR)
        self._lock = RLock()
        self._cache: dict[str, tuple[tuple[int, ...], StylePack]] = {}

    def _dir_signature(self, pack_dir: Path) -> tuple[int, ...] | None:
        mtimes: list[int] = []
        for fname in REQUIRED_PACK_FILES:
            fpath = pack_dir / fname
            if not fpath.is_file():
                return None
            mtimes.append(fpath.stat().st_mtime_ns)
        return tuple(mtimes)

    def _scan_locked(self) -> dict[str, StylePack]:
        loaded: dict[str, StylePack] = {}
        dirs = sorted(self.packs_dir.iterdir()) if self.packs_dir.is_dir() else []
        if self.include_public:
            dirs = [p for p in dirs if p.name not in PUBLIC_PACKS]
            dirs.extend(DEFAULT_STYLE_PACKS_DIR / name for name in PUBLIC_PACKS)
        for sub in dirs:
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            sig = self._dir_signature(sub)
            if sig is None:
                continue
            cached = self._cache.get(sub.name)
            if cached is not None and cached[0] == sig:
                pack = cached[1]
            else:
                pack = load_style_pack_from_dir(sub)
                self._cache[sub.name] = (sig, pack)
            loaded[pack.pack_id] = pack
        # 清理已被移除的目录缓存
        for stale in [k for k in self._cache if k not in {p.pack_id for p in loaded.values()}]:
            self._cache.pop(stale, None)
        return loaded

    def list_packs(
        self,
        tenant_id: str | None = None,
        *,
        operator_key: str | None = None,
        is_admin: bool = True,
    ) -> list[StylePack]:
        with self._lock:
            packs = list(self._scan_locked().values())
        if tenant_id is not None:
            packs = [p for p in packs if p.manifest.tenant_id in (tenant_id, "default")]
        if not is_admin and operator_key is not None:
            op = operator_key.strip()
            packs = [
                p for p in packs
                if p.pack_id == DEFAULT_STYLE_PACK_ID
                or p.manifest.visibility == "shared"
                or (op and p.manifest.owner_key == op)
            ]
        packs.sort(key=lambda p: (
            0 if p.pack_id == DEFAULT_STYLE_PACK_ID else (1 if p.manifest.visibility == "personal" else 2),
            p.pack_id,
        ))
        return packs

    def get_pack(self, pack_id: str | None = None, *, fallback_default: bool = True) -> StylePack:
        target = (pack_id or DEFAULT_STYLE_PACK_ID).strip() or DEFAULT_STYLE_PACK_ID
        with self._lock:
            packs = self._scan_locked()
        if target in packs:
            return packs[target]
        if fallback_default and DEFAULT_STYLE_PACK_ID in packs:
            return packs[DEFAULT_STYLE_PACK_ID]
        if fallback_default and packs:
            return next(iter(packs.values()))
        raise KeyError(f"找不到博主风格包：{target}")

    def has_pack(self, pack_id: str) -> bool:
        with self._lock:
            return pack_id in self._scan_locked()

    def find_pack(self, pack_id: str) -> StylePack | None:
        cleaned = (pack_id or "").strip()
        if not cleaned:
            return None
        with self._lock:
            return self._scan_locked().get(cleaned)

    def resolve_architecture(
        self, pack_id: str | None, arch_id: str | None = None
    ) -> tuple[StylePack, StylePackArchitecture]:
        pack = self.get_pack(pack_id)
        return pack, pack.get_architecture(arch_id)

    def all_architecture_names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        for pack in self.list_packs():
            for arch in pack.patterns.architectures:
                names.setdefault(arch.id, arch.name)
        return names


_DEFAULT_REGISTRY: StylePackRegistry | None = None


def get_style_pack_registry() -> StylePackRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = StylePackRegistry()
    return _DEFAULT_REGISTRY
