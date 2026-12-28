"""阶段 3 博主拆解工坊（Disassembly Studio）：确定性 6 步拆解流水线、FunASR 单队列限流转写与 HITL 一键上线。

严格落实 PRD 4 条工程底线：
1. 绝不用视频配文（caption_body）冒充口播稿；缺失逐字稿的视频必须走 FunASR 转写，无法转写则明确过滤；
2. 强制人工确认（HITL）与违规词/原博主身份词剥离，校验 0 错误后才落盘至 style_packs/<pack_id>/；
3. 本机 RTX 3080 FunASR 严格走单队列（max_workers=1）限流排队，不拖慢线上写稿；
4. 所有拆解任务状态持久化到 .local_data/disassembly_jobs.json，刷新页面不丢失体检单。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import os
import re
import shutil
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Literal
from uuid import uuid4

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.style_packs import (
    ARCHETYPE_LABELS,
    DEFAULT_STYLE_PACK_ID,
    FORMAT_LABELS,
    ArchetypeType,
    FormatType,
    StylePack,
    StylePackArchitecture,
    StylePackBridge,
    StylePackCadenceMove,
    StylePackEndingExample,
    StylePackGoldenAnchor,
    StylePackGoldenAnchors,
    StylePackHook,
    StylePackLengthPolicy,
    StylePackManifest,
    StylePackOralBank,
    StylePackPatterns,
    StylePackRegistry,
    StylePackRewritePair,
    StylePackRhythmValve,
    StylePackSourceSummary,
    StylePackOralSlot as StylePackTransitionSlot,
)

_LOG = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DISASSEMBLY_JOBS_PATH = _REPO_ROOT / ".local_data" / "disassembly_jobs.json"
DEFAULT_DISASSEMBLY_UPLOADS_DIR = _REPO_ROOT / ".local_data" / "disassembly_uploads"
DEFAULT_ASR_CACHE_DIR = _REPO_ROOT / ".local_data" / "asr_cache"
MAX_MEDIA_UPLOAD_BYTES = 200 * 1024 * 1024  # 单文件上限 200MB
ALLOWED_MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".flv", ".webm", ".mp3", ".m4a", ".wav", ".aac", ".ogg"}

JobStatus = Literal[
    "queued",
    "transcribing",
    "diagnosing",
    "extracting",
    "awaiting_confirmation",
    "published",
    "error",
]

HIGH_RISK_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"保录|包录|包过|保过", "保录/包过类绝对化承诺"),
    (r"100%\s*(?:录取|拿到|通过|稳录|成功)", "100% 绝对化成功率承诺"),
    (r"白纸黑字写进合同|不过全退|不录全退", "兜底退款类违规承诺"),
    (r"内部名额|走后门|关系渠道|直接拿offer", "内部名额/灰色渠道违规话术"),
    (r"加我微信|私聊微信|扫码进群|加V|微信号|留联系方式", "站外硬导流违禁词"),
    (r"稳进|稳上岸|闭眼冲必录|必胜诉|包赢官司", "绝对化结果保证"),
)

HARD_AD_SIGNALS = (
    "评论区领券",
    "点击左下角",
    "小黄车",
    "团购链接",
    "限时秒杀",
    "抽奖送",
    "品牌方赞助",
    "广告合作",
)


def _now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat()


def _today_str() -> str:
    return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%d")


def _slugify_pack_id(raw: str) -> str:
    ascii_only = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_")
    if ascii_only and len(ascii_only) >= 2 and ascii_only != DEFAULT_STYLE_PACK_ID:
        return ascii_only[:32]
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"creator_{digest}"


def _clean_chars_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？!?；;\n]+", text or "") if s.strip()]


class _BaseModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CreatorInfo(_BaseModel):
    platform: str = "xiaohongshu"
    creator_id: str = ""
    nickname: str = Field(min_length=1)
    bio: str = ""
    profile_url: str = ""


class CreatorSampleItem(_BaseModel):
    note_id: str = Field(default_factory=lambda: f"note_{uuid4().hex[:10]}")
    note_url: str = ""
    note_type: Literal["video", "image_text"] = "video"
    title: str = ""
    caption_body: str = ""
    video_url: str | None = None
    local_media_path: str | None = None
    transcript: str | None = None
    speaker_segments: list[dict[str, Any]] = Field(default_factory=list)
    like_count: int = 0
    collect_count: int = 0
    comment_count: int = 0
    publish_time: str = ""
    top_comments: list[str] = Field(default_factory=list)


class CreatorSampleBundle(_BaseModel):
    schema_version: str = "1.0"
    source_adapter: Literal["browser", "socialdatax", "local_upload", "pasted_text"] = "local_upload"
    collected_at: str = Field(default_factory=_now_iso)
    creator: CreatorInfo
    samples: list[CreatorSampleItem] = Field(default_factory=list)


class FilteredSampleNotice(_BaseModel):
    note_id: str
    title: str = ""
    reason: str


class RiskFinding(_BaseModel):
    pattern_label: str
    matched_text: str
    sample_title: str = ""


class DisassemblyCheckupReport(_BaseModel):
    creator_nickname: str
    platform: str = "xiaohongshu"
    sample_total: int = 0
    sample_selected: int = 0
    sample_filtered_out: int = 0
    transcribed_count: int = 0
    asr_cache_hits: int = 0
    filtered_samples: list[FilteredSampleNotice] = Field(default_factory=list)
    median_chars: int = 0
    p25_chars: int = 0
    p75_chars: int = 0
    avg_sentence_chars: float = 0.0
    recommended_archetype: ArchetypeType = "short_sharp_pain"
    recommended_archetype_label: str = "短平快犀利避坑"
    recommended_format_type: FormatType = "solo_teleprompter"
    recommended_format_label: str = "单人口播提词器"
    archetype_scores: dict[str, int] = Field(default_factory=dict)
    diagnosis_reasons: list[str] = Field(default_factory=list)
    suggested_forbidden_terms: list[str] = Field(default_factory=list)
    stripped_risk_findings: list[RiskFinding] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)


class DisassemblyJobRecord(_BaseModel):
    job_id: str = Field(default_factory=lambda: f"dis_{uuid4().hex[:10]}")
    created_at: str = Field(default_factory=_now_iso)
    updated_at: str = Field(default_factory=_now_iso)
    created_by: str = ""
    source_adapter: str = "pasted_text"
    mode_used: str = "mock"
    status: JobStatus = "queued"
    stage: str = "等待开始"
    progress_percent: int = 0
    creator_nickname: str = ""
    profile_url: str = ""
    preferred_format_type: FormatType = "solo_teleprompter"
    error: str | None = None
    checkup: DisassemblyCheckupReport | None = None
    draft_pack: StylePack | None = None
    published_pack_id: str | None = None
    published_at: str | None = None


class PublishStylePackOverrides(_BaseModel):
    pack_id: str | None = None
    display_name: str | None = None
    archetype: ArchetypeType | None = None
    format_type: FormatType | None = None
    notes: str | None = None
    forbidden_identity_terms: list[str] | None = None
    length_policy: StylePackLengthPolicy | None = None
    selected_architecture_ids: list[str] | None = None
    overwrite: bool = False


def parse_pasted_or_json_samples(
    *,
    creator_nickname: str,
    raw_text: str,
    platform: str = "xiaohongshu",
    profile_url: str = "",
    creator_bio: str = "",
) -> CreatorSampleBundle:
    """将粘贴的批量逐字稿文本或标准 CreatorSampleBundle JSON 归一化为标准样本包。"""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise ValueError("请输入至少 1 条口播逐字稿或上传标准样本包 JSON")

    # 1) 优先尝试 JSON 解析（支持 CreatorSampleBundle 对象或样本数组）
    if cleaned.startswith("{") or cleaned.startswith("["):
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and "samples" in parsed:
                creator_raw = parsed.get("creator") or {}
                if not creator_raw.get("nickname"):
                    creator_raw = {**creator_raw, "nickname": creator_nickname.strip() or "未命名博主"}
                if profile_url and not creator_raw.get("profile_url"):
                    creator_raw = {**creator_raw, "profile_url": profile_url}
                parsed = {**parsed, "creator": creator_raw}
                return CreatorSampleBundle.model_validate(parsed)
            if isinstance(parsed, list):
                items: list[CreatorSampleItem] = []
                for idx, row in enumerate(parsed, 1):
                    if not isinstance(row, dict):
                        continue
                    transcript = str(row.get("transcript") or row.get("body") or row.get("text") or "").strip()
                    title = str(row.get("title") or f"样本 {idx}").strip()
                    items.append(CreatorSampleItem(
                        note_id=str(row.get("note_id") or f"json_{idx:03d}"),
                        note_type=row.get("note_type") if row.get("note_type") in ("video", "image_text") else "video",
                        title=title,
                        caption_body=str(row.get("caption_body") or ""),
                        transcript=transcript or None,
                        like_count=int(row.get("like_count") or 0),
                        collect_count=int(row.get("collect_count") or 0),
                    ))
                if items:
                    return CreatorSampleBundle(
                        source_adapter="local_upload",
                        creator=CreatorInfo(
                            platform=platform,
                            creator_id=_slugify_pack_id(creator_nickname),
                            nickname=creator_nickname.strip() or "未命名博主",
                            bio=creator_bio.strip(),
                            profile_url=profile_url.strip(),
                        ),
                        samples=items,
                    )
        except json.JSONDecodeError:
            pass

    # 2) 按 === 标题 === 或 --- 或 Markdown 标题切分多篇逐字稿
    chunks: list[tuple[str, str]] = []
    heading_blocks = re.split(r"(?m)^\s*(?:={3,}\s*([^\n=]+?)\s*={3,}|#{1,3}\s+([^\n]+))\s*$", cleaned)
    if len(heading_blocks) >= 4:
        # split 带 2 个捕获组：pre, g1, g2, body, g1, g2, body ...
        preamble = heading_blocks[0].strip()
        if _clean_chars_count(preamble) >= 40:
            chunks.append(("样本 1", preamble))
        for i in range(1, len(heading_blocks), 3):
            title = (heading_blocks[i] or heading_blocks[i + 1] or f"样本 {len(chunks) + 1}").strip()
            body = heading_blocks[i + 2].strip() if i + 2 < len(heading_blocks) else ""
            if body:
                chunks.append((title, body))
    else:
        sep_blocks = [b.strip() for b in re.split(r"(?m)^\s*-{3,}\s*$", cleaned) if b.strip()]
        if len(sep_blocks) == 1:
            sep_blocks = [b.strip() for b in re.split(r"\n{3,}", cleaned) if b.strip()]
        for idx, block in enumerate(sep_blocks, 1):
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            if len(lines) >= 2 and len(lines[0]) <= 36 and not re.search(r"[。！？!?]$", lines[0]):
                title = lines[0].lstrip("《「【# ").rstrip("》」】")
                body = "\n".join(lines[1:])
            else:
                title = f"口播样本 {idx}"
                body = "\n".join(lines)
            chunks.append((title, body))

    if not chunks:
        raise ValueError("未能解析出有效口播逐字稿，请检查输入格式")

    samples = [
        CreatorSampleItem(
            note_id=f"txt_{hashlib.sha1(f'{idx}:{title}:{body[:40]}'.encode('utf-8')).hexdigest()[:12]}",
            note_type="video",
            title=title[:80],
            transcript=body,
            like_count=max(100, 1000 - idx * 20),
        )
        for idx, (title, body) in enumerate(chunks, 1)
    ]
    return CreatorSampleBundle(
        source_adapter="pasted_text",
        creator=CreatorInfo(
            platform=platform,
            creator_id=_slugify_pack_id(creator_nickname),
            nickname=creator_nickname.strip() or "未命名博主",
            bio=creator_bio.strip(),
            profile_url=profile_url.strip(),
        ),
        samples=samples,
    )


class FunASRQueueService:
    """本机 RTX 3080 FunASR 单队列限流转写服务（严格 max_workers=1，复用 note_id 缓存）。"""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir or DEFAULT_ASR_CACHE_DIR
        self._lock = RLock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="funasr-single-queue"
        )
        self._runner: Any = None
        self._pending_count = 0

    def status(self) -> dict[str, Any]:
        with self._lock:
            pending = self._pending_count
        cached_files = len(list(self.cache_dir.glob("*.json"))) if self.cache_dir.is_dir() else 0
        return {
            "max_workers": 1,
            "pending_tasks": pending,
            "cache_dir": str(self.cache_dir),
            "cached_transcripts": cached_files,
        }

    def _safe_key(self, raw: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip())
        return cleaned[:96] if cleaned else hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def read_cached(self, note_id: str) -> dict[str, Any] | None:
        path = self.cache_dir / f"{self._safe_key(note_id)}.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and str(data.get("transcript") or "").strip():
                return data
        except Exception:
            return None
        return None

    def transcribe_item(self, item: CreatorSampleItem, *, diarize: bool = False) -> tuple[str, list[dict[str, Any]], bool]:
        """返回 (transcript, speaker_segments, from_cache)。"""
        if (item.transcript or "").strip():
            return (item.transcript or "").strip(), list(item.speaker_segments), True
        cached = self.read_cached(item.note_id)
        if cached is not None:
            return str(cached.get("transcript") or "").strip(), list(cached.get("speaker_segments") or []), True

        if not item.local_media_path and not item.video_url:
            raise ValueError(f"视频作品 {item.note_id} 缺少逐字稿与音视频源，严禁用配文替代")

        with self._lock:
            self._pending_count += 1
        try:
            future = self._executor.submit(self._run_single_gpu_job, item, diarize)
            return future.result()
        finally:
            with self._lock:
                self._pending_count = max(0, self._pending_count - 1)

    def _run_single_gpu_job(self, item: CreatorSampleItem, diarize: bool) -> tuple[str, list[dict[str, Any]], bool]:
        from tools.asr.transcribe_bundle import FunASRRunner, transcribe_sample

        if self._runner is None or getattr(self._runner, "diarize", False) != diarize:
            self._runner = FunASRRunner(device="auto", diarize=diarize)
        sample_dict = item.model_dump()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        out = transcribe_sample(sample_dict, runner=self._runner, cache_dir=self.cache_dir)
        transcript = str(out.get("transcript") or "").strip()
        segments = list(out.get("speaker_segments") or [])
        return transcript, segments, False


def _sample_effective_text(item: CreatorSampleItem) -> str | None:
    """严格落实底线 1：视频笔记只认 transcript，绝不用 caption_body 冒充！"""
    if item.note_type == "video":
        text = (item.transcript or "").strip()
        return text or None
    text = (item.transcript or item.caption_body or "").strip()
    return text or None


def _token_set(text: str) -> set[str]:
    compact = re.sub(r"[\s，。！？、；：,.!?;:\"'“”‘’()（）\[\]【】]+", "", text)
    if len(compact) < 4:
        return {compact} if compact else set()
    return {compact[i:i + 3] for i in range(0, len(compact) - 2, 2)}


def _clean_and_dedup_samples(
    samples: list[CreatorSampleItem],
) -> tuple[list[tuple[CreatorSampleItem, str]], list[FilteredSampleNotice]]:
    kept: list[tuple[CreatorSampleItem, str]] = []
    filtered: list[FilteredSampleNotice] = []
    seen_sets: list[set[str]] = []

    ranked = sorted(
        samples,
        key=lambda s: (s.like_count + s.collect_count * 2, _clean_chars_count(_sample_effective_text(s) or "")),
        reverse=True,
    )
    for item in ranked:
        text = _sample_effective_text(item)
        if not text:
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason="视频笔记缺少真实口播逐字稿（已按工程底线拒绝用配文替代）",
            ))
            continue
        char_len = _clean_chars_count(text)
        if char_len < 80:
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason=f"有效正文仅 {char_len} 字，低于 80 字水贴阈值",
            ))
            continue
        ad_hit = next((kw for kw in HARD_AD_SIGNALS if kw in text), None)
        if ad_hit:
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason=f"疑似纯硬广/带货贴（命中「{ad_hit}」）",
            ))
            continue
        toks = _token_set(text)
        is_dup = False
        for prev in seen_sets:
            if toks and prev:
                overlap = len(toks & prev) / max(1, len(toks | prev))
                if overlap >= 0.72:
                    is_dup = True
                    break
        if is_dup:
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason="与已入选高赞样本高度雷同（矩阵微调去重）",
            ))
            continue
        seen_sets.append(toks)
        kept.append((item, text))
        if len(kept) >= 24:
            break

    return kept, filtered


def _diagnose_archetype(
    selected: list[tuple[CreatorSampleItem, str]],
    preferred_format_type: FormatType = "solo_teleprompter",
) -> tuple[ArchetypeType, FormatType, dict[str, int], list[str], dict[str, Any]]:
    lengths = [_clean_chars_count(text) for _, text in selected]
    lengths_sorted = sorted(lengths)
    n = len(lengths_sorted)
    median_c = int(statistics.median(lengths_sorted)) if n else 420
    p25_c = lengths_sorted[max(0, int(n * 0.25))] if n else 320
    p75_c = lengths_sorted[min(n - 1, int(n * 0.75))] if n else 550

    sent_lens = [
        _clean_chars_count(s)
        for _, text in selected
        for s in _split_sentences(text)
        if _clean_chars_count(s) > 0
    ]
    avg_sent = round(sum(sent_lens) / max(1, len(sent_lens)), 1)

    all_text = "\n".join(text for _, text in selected)
    sample_count = max(1, len(selected))
    dialogue_hits = len(re.findall(r"(?:^|\n)\s*\[[^\]]{1,10}\]", all_text))
    story_markers = len(re.findall(r"有个|有位|前几天|上周|去年|后来|结果|反转|没想到|客户|候选人|案例|复盘|叫停|当事人|面试", all_text))
    sharp_markers = len(re.findall(r"别再|千万别|听我一句劝|什么？|你以为|醒醒|踩坑|踩雷|大错特错|亏死|别自己骗自己|死盯", all_text))
    deep_markers = len(re.findall(r"原理|机制|财报|数据|对比|模型|周期|底层|拆解|为什么|打个比方|好比", all_text))

    story_density = story_markers / sample_count
    sharp_density = sharp_markers / sample_count
    deep_density = deep_markers / sample_count

    score_deep = 25 + (35 if median_c >= 620 else 12 if median_c >= 500 else 0) + min(35, int(deep_density * 9))
    score_sharp = (
        25
        + (28 if median_c <= 460 and sharp_density >= 1.5 else 14 if median_c <= 460 else 0)
        + (10 if avg_sent <= 16 and sharp_density >= 1.5 else 0)
        + min(35, int(sharp_density * 11))
    )
    score_story = (
        25
        + (22 if 260 <= median_c <= 700 else 10)
        + min(45, int(story_density * 10))
        + min(25, dialogue_hits * 5)
    )

    scores = {
        "solo_deep_knowledge": min(99, score_deep),
        "short_sharp_pain": min(99, score_sharp),
        "story_dialogue_reversal": min(99, score_story),
    }
    best_arch: ArchetypeType = max(scores, key=lambda k: scores[k])  # type: ignore[assignment]
    reasons: list[str] = [
        f"有效样本篇幅中位数 {median_c} 字（P25={p25_c}，P75={p75_c}），平均句长 {avg_sent} 字。",
    ]
    if best_arch == "solo_deep_knowledge":
        reasons.append("篇幅偏长且包含大量因果/机制拆解信号，命中「原型 1：深度知识拆解」。")
    elif best_arch == "short_sharp_pain":
        reasons.append("篇幅紧凑、短句密度高且反常识痛点/避坑词密集，命中「原型 2：短平快犀利避坑」。")
    else:
        reasons.append("案例叙事与冲突反转密度最高，命中「原型 3：案例反转拆局」。")

    if preferred_format_type == "multi_role_script" or dialogue_hits >= 4:
        fmt: FormatType = preferred_format_type
    else:
        fmt = "solo_teleprompter"
    if fmt == "solo_teleprompter":
        reasons.append("按单人出镜口播需求锁定为「单人口播提词器」形态，严禁输出 [角色] 台本标签。")

    stats = {
        "median_chars": median_c,
        "p25_chars": p25_c,
        "p75_chars": p75_c,
        "avg_sentence_chars": avg_sent,
    }
    return best_arch, fmt, scores, reasons, stats


def _extract_risk_and_identity(
    creator: CreatorInfo,
    selected: list[tuple[CreatorSampleItem, str]],
) -> tuple[list[RiskFinding], list[str]]:
    risks: list[RiskFinding] = []
    seen_risk: set[tuple[str, str]] = set()
    for item, text in selected:
        for pat, label in HIGH_RISK_PATTERNS:
            for match in re.finditer(pat, text):
                key = (label, match.group(0))
                if key not in seen_risk:
                    seen_risk.add(key)
                    risks.append(RiskFinding(
                        pattern_label=label,
                        matched_text=match.group(0),
                        sample_title=item.title or item.note_id,
                    ))

    forbidden: list[str] = []
    nick = creator.nickname.strip()
    if nick:
        forbidden.append(nick)
        for piece in re.split(r"[\s_\-|｜/·・]+", nick):
            p = piece.strip()
            if len(p) >= 2 and p not in forbidden:
                forbidden.append(p)

    combined = "\n".join(text for _, text in selected)
    for m in re.finditer(r"(?:我是|关注|我叫|大家好我是)([\u4e00-\u9fa5A-Za-z0-9]{2,8})", combined):
        cand = m.group(1).strip()
        if cand and cand not in forbidden and not re.match(r"^(?:一个|大家|你们|这里|今天|专门)", cand):
            forbidden.append(cand)
        if len(forbidden) >= 12:
            break

    if not forbidden:
        forbidden = [nick or "原博主"]
    return risks, forbidden


def _compute_length_policy(archetype: ArchetypeType, stats: dict[str, Any]) -> StylePackLengthPolicy:
    median_c = int(stats.get("median_chars") or 420)
    if archetype == "solo_deep_knowledge":
        return StylePackLengthPolicy(
            min_chars=650, target_min_chars=700, target_max_chars=850, max_chars=920,
            max_sentence_chars=25, max_title_chars=19,
        )
    if archetype == "short_sharp_pain":
        tmin = max(220, min(320, int(median_c * 0.8)))
        tmax = max(tmin + 120, min(480, int(median_c * 1.15)))
        return StylePackLengthPolicy(
            min_chars=max(180, tmin - 40),
            target_min_chars=tmin,
            target_max_chars=tmax,
            max_chars=tmax + 50,
            max_sentence_chars=20,
            max_title_chars=18,
        )
    tmin = max(360, min(480, int(median_c * 0.85)))
    tmax = max(tmin + 140, min(680, int(median_c * 1.18)))
    return StylePackLengthPolicy(
        min_chars=max(300, tmin - 60),
        target_min_chars=tmin,
        target_max_chars=tmax,
        max_chars=tmax + 60,
        max_sentence_chars=22,
        max_title_chars=19,
    )


def _strip_forbidden_terms_in_text(text: str, forbidden_terms: list[str]) -> str:
    result = text
    for term in forbidden_terms:
        if term and term in result:
            result = result.replace(term, "")
    for pat, _ in HIGH_RISK_PATTERNS:
        result = re.sub(pat, "", result)
    return result


def _build_deterministic_pack_draft(
    *,
    creator: CreatorInfo,
    selected: list[tuple[CreatorSampleItem, str]],
    filtered_count: int,
    archetype: ArchetypeType,
    format_type: FormatType,
    stats: dict[str, Any],
    forbidden_terms: list[str],
    risks: list[RiskFinding],
) -> StylePack:
    """确定性四维拆解草案（零费用可跑通，并保证 100% 满足 4 件套校验契约）。"""
    pack_id = _slugify_pack_id(creator.creator_id or creator.nickname)
    short_nick = creator.nickname.strip()[:16]
    arch_label = ARCHETYPE_LABELS.get(archetype, archetype)
    length_policy = _compute_length_policy(archetype, stats)
    stripped_labels = list(dict.fromkeys(r.pattern_label for r in risks)) or ["保录/包过类绝对化承诺", "站外导流违禁词"]

    manifest = StylePackManifest(
        schema_version="1.0",
        pack_id=pack_id,
        display_name=f"{short_nick}｜{arch_label}",
        tenant_id="default",
        industry_tags=["study_abroad"],
        archetype=archetype,
        format_type=format_type,
        source_summary=StylePackSourceSummary(
            platform=creator.platform,
            sample_total=len(selected) + filtered_count,
            sample_selected=len(selected),
            sample_filtered_out=filtered_count,
            disassembled_at=_today_str(),
        ),
        length_policy=length_policy,
        forbidden_identity_terms=forbidden_terms,
        stripped_risk_patterns=stripped_labels,
        notes=f"由拆解工坊从 {len(selected)} 篇有效口播样本提炼（{arch_label}，中位篇幅 {stats['median_chars']} 字，{FORMAT_LABELS[format_type]}）。",
    )

    if archetype == "short_sharp_pain":
        hooks = [
            StylePackHook(id="slap_myth_open", name="反常识冷水暴击", psychology="前3秒直接打碎听众固有幻想",
                          template="【目标人群】听我一句劝！别再被【常见误区】忽悠了！", adaptation_hint="直击留学选校/预科/预算误区"),
            StylePackHook(id="callout_audience_pain", name="精准点名人群痛点", psychology="强代入感触发停留",
                          template="均分【区间】想申【目标院校】的先停一下！", adaptation_hint="按双非/低GPA/转专业人群点名"),
            StylePackHook(id="loss_aversion_alert", name="真金白银避损预警", psychology="损失厌恶高于收益吸引",
                          template="花几十万做【决策】前，这笔隐性账你算清楚了吗？", adaptation_hint="切入学费涨价、税费与就业回报"),
        ]
        bridges = [
            StylePackBridge(id="self_rebuttal_bridge", name="替观众嘴硬再当场拆穿", solves_flaw="防止观众心里反驳划走",
                            logic="先用“什么？你说大家都这么选？”接住借口，立刻一句短平快戳破现实。"),
            StylePackBridge(id="bottom_line_bridge", name="一句话撕掉面子直给底线", solves_flaw="铺垫过长导致完播暴跌",
                            logic="直接亮明“别自己骗自己，市场只看结果不看面子”，切入硬事实。"),
        ]
        architectures = [
            StylePackArchitecture(
                id="sharp_slap_action",
                name="泼冷水反问+硬核行动令",
                best_for="留学避坑、选错专业、预算踩雷、反常识真相",
                preview_summary="前3秒泼冷水破幻想 → 替观众反问再戳穿 → 亮真实代价 → 给1条死盯行动令。",
                stages=["反常识冷水暴击开场", "自问自答拆穿常见借口", "亮官网门槛与真实代价", "给死盯一条的硬核行动令", "轻量化私信诊断收口"],
            ),
            StylePackArchitecture(
                id="three_traps_rapid",
                name="三连避坑短刀快拆",
                best_for="择校雷区、中介常见套路、申请时间线陷阱",
                preview_summary="开场点名最容易踩的坑 → 连续三记短刀拆解后果 → 结尾直给替代路线。",
                stages=["开场点名高频踩坑人群", "第一刀戳破表面光环", "第二刀算清隐性成本账", "第三刀给出可落地替代解", "紧扣卡点引导私信核对"],
            ),
            StylePackArchitecture(
                id="myth_vs_reality_flip",
                name="以为vs现实强反差对照",
                best_for="名校录取率差、毕业就业落差、费用预期偏差",
                preview_summary="一句话并置“你以为的”和“官网真实的”反差 → 拆核心分水岭 → 给出可执行底线。",
                stages=["你以为vs真实数据强对照", "拆穿信息差来源", "用脱敏真实案例印证分水岭", "给出下一步底线动作"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="mock_qa_valve", name="自问自答急停阀", mechanism="中段用一句尖锐反问拉回注意力",
                                 triggers_or_phrases=["什么？你说大家都这么申？", "醒醒吧，真不是你想的那样"]),
            StylePackRhythmValve(id="one_rule_anchor", name="死盯一条收束阀", mechanism="结尾把复杂判断压成1条好记规则",
                                 triggers_or_phrases=["你就死盯一条：", "记住这个底线就行"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="blunt_open", name="直给亮底牌", purpose="省去寒暄直接拍板",
                                    phrases=["我直截了当说", "听我一句实在话", "先把话放这儿"]),
            StylePackTransitionSlot(slot_id="rebut_excuse", name="戳穿幻想反问", purpose="替观众嘴硬再拆穿",
                                    phrases=["别自己骗自己", "你真以为这么简单？", "醒醒吧，账不是这么算的"]),
            StylePackTransitionSlot(slot_id="hard_fact", name="甩硬核证据", purpose="切入官网数字和真实代价",
                                    phrases=["官网白纸黑字写着", "把账摊开算一眼", "真刀真枪看结果"]),
            StylePackTransitionSlot(slot_id="action_close", name="硬核行动令", purpose="给出立刻能做的动作",
                                    phrases=["你就死盯一条", "回去先查这三项", "别急着交钱，先核对"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="申英国别乱冲，先把这笔账算清",
                architecture_id="sharp_slap_action",
                avoid_keywords=["英国学费", "2028"],
                body=(
                    "打算申英国研究生的同学听我一句劝！别再稀里糊涂往热门池子里硬撞了。\n"
                    "我直截了当说，很多人不是分数不够，是第一步选项目就把自己送进了高危区。\n"
                    "什么？你说排名高、大家都这么申，应该没问题？别自己骗自己！\n"
                    "官网白纸黑字写着不同学院的录取门槛和先修课要求，同一个学校，隔壁项目的录取率能差出好几倍。\n"
                    "我见过太多均分八十出头的同学，死磕纯泛商科全军覆没，回头一看，同校交叉专业课表更硬、竞争小了一半。\n"
                    "你就死盯一条：提交前先把官网课程模块和近两届真实去向翻透，再决定交不交申请费。\n"
                    "把你的本科背景、均分和预算私信发我，我直接帮你把坑划掉。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="均分不高硬冲名校？先停一下",
                architecture_id="three_traps_rapid",
                avoid_keywords=["低GPA", "双非"],
                body=(
                    "均分刚过八十就想硬冲顶尖名校的同学先停一下！听我一句实在话，硬莽大概率白交申请费。\n"
                    "把账摊开算一眼：名校初筛先卡院校名单和核心专业课均分，不是文书吹得漂亮就能翻盘。\n"
                    "醒醒吧，账不是这么算的！第一刀别碰盲目追高，第二刀别乱报跟本科毫无关联的热门专业。\n"
                    "真想提高胜率，得把核心高分课程、匹配度高的交叉方向和可验证实习摆到前面。\n"
                    "回去先查这三项：目标学院历年偏好、必修先修课、以及你成绩单里最硬的三门课。\n"
                    "把成绩单核心均分和目标专业发我，咱们先把最稳的梯度排出来。"
                ),
            ),
        ]
    elif archetype == "story_dialogue_reversal":
        hooks = [
            StylePackHook(id="client_scene_freeze", name="咨询现场急停开场", psychology="单人复述真实求助瞬间制造悬念",
                          template="前几天有位【背景】同学急着问我：【常见冲动决定】？听到这儿我直接叫停了他。",
                          adaptation_hint="用真实脱敏咨询提问切入"),
            StylePackHook(id="good_hand_trap", name="好牌打烂复盘切入", psychology="反差感引发自我对照",
                          template="上周复盘了一个特别可惜的案例，条件明明不差，却偏偏卡在了【隐蔽误区】。",
                          adaptation_hint="复盘高分被拒或选校踩坑案例"),
            StylePackHook(id="reverse_seat_open", name="换位审核官视角开场", psychology="信息差与专业掌控感",
                          template="站到审核方对面看一眼，你就会明白为什么【直觉做法】反而最吃亏。",
                          adaptation_hint="站在招生官/项目组视角拆局"),
        ]
        bridges = [
            StylePackBridge(id="pause_zoom_out", name="急停拉远拆结构", solves_flaw="避免流水账讲故事",
                            logic="先复述当事人的焦急判断，立刻按暂停键，用顾问视角点破真正卡点。"),
            StylePackBridge(id="perspective_flip", name="对立视角换位揭秘", solves_flaw="听众只看自己忽略对方标准",
                            logic="用“换到审核官桌上来看”把情绪冲突转化为可执行的破局顺序。"),
        ]
        architectures = [
            StylePackArchitecture(
                id="case_freeze_reversal",
                name="咨询急停+换位反转拆局",
                best_for="真实脱敏申请复盘、低分逆袭、高分避坑、选校纠偏",
                preview_summary="单人复述咨询卡点并叫停 → 拆解当事人盲区 → 换位审核方视角给破局顺序 → 落普适提醒。",
                stages=["单人复述咨询现场并急停", "还原当事人的直觉误区", "切换审核方视角点破核心矛盾", "给出调序破局动作与脱敏结果", "输出不针对个人的普适提醒与收口"],
            ),
            StylePackArchitecture(
                id="three_turn_story",
                name="三幕递进案例复盘",
                best_for="跨专业申请、时间线补救、家庭预算分歧沟通",
                preview_summary="开局抛困境 → 中段揭隐藏变量形成反转 → 结尾给出低风险操作清单。",
                stages=["抛出真实脱敏困境", "拆解第一轮失败原因", "引入关键前置核对完成反转", "沉淀普通家庭可直接照抄的法则"],
            ),
            StylePackArchitecture(
                id="calm_myth_diagnosis",
                name="冷静拆局+顺序重排",
                best_for="策略规划、背景短板弥补、多Offer二选一",
                preview_summary="不制造焦虑，用冷静顾问口吻拆出“顺序做反了”的本质，给出三步重排解法。",
                stages=["点出看似合理却暗藏风险的做法", "拆解为什么顺序反了会失主动权", "给出三步前置核对解法", "温和引导私信排查风险"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="calm_freeze", name="冷静急停阀", mechanism="在情绪最高点按暂停，切回理性拆局",
                                 triggers_or_phrases=["听到这儿我直接叫停了他", "先别急着往下走，咱们停一拍"]),
            StylePackRhythmValve(id="reverse_lens", name="对面视角切换阀", mechanism="一句换位让听众恍然大悟",
                                 triggers_or_phrases=["站到审核方对面看一眼", "把位置换一下就全通了"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="scene_open", name="单人现场复述", purpose="自然带出脱敏咨询场景",
                                    phrases=["前几天有位同学问我", "上周复盘了个挺典型的案例", "我碰到过好几位家长这么想"]),
            StylePackTransitionSlot(slot_id="calm_stop", name="顾问急停纠偏", purpose="温和但笃定地按下暂停键",
                                    phrases=["听到这儿我直接叫停了", "没有冒犯的意思，但这一步很险", "先别急着按自己的直觉拍板"]),
            StylePackTransitionSlot(slot_id="lens_flip", name="换位拆穿本质", purpose="切到对面视角讲清规则",
                                    phrases=["站到审核方对面看一眼", "把顺序调一下就不一样了", "真正卡住的其实不是分数"]),
            StylePackTransitionSlot(slot_id="takeaway_close", name="普适复盘收尾", purpose="落到普通人可复用的原则",
                                    phrases=["前期把规则核对透", "少一点想当然的假设", "把主动权留在自己手里"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="条件不错却连收拒信，问题出在哪",
                architecture_id="case_freeze_reversal",
                avoid_keywords=["拒信", "顺序"],
                body=(
                    "前几天有位同学拿着不错的均分急着问我，能不能把热门商科全铺一遍直接递交？\n"
                    "听到这儿我直接叫停了他。没有冒犯的意思，但按这个顺序交表，主动权一下就丢了。\n"
                    "很多家庭最大的误区，就是拿自己的主观期待替招生官做决定，以为分数过线就万事大吉。\n"
                    "站到审核方对面看一眼：同样均分八十五的申请人一抓一大把，对方真正筛的是你的专业课结构和研究方向对不对口。\n"
                    "后来我们把顺序调了一下，先逐条核对官网先修课清单，撤掉两个纯粹凑数的热门方向，换上跟他定量课程高度贴合的交叉项目。\n"
                    "前期把规则核对透，少一点想当然的假设，整套材料的说服力才立得住。\n"
                    "把你的本科院校、专业课均分和打算申的方向私信发我，咱们先把容易踩空的点提前排掉。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="双非想申名校，别把顺序做反了",
                architecture_id="calm_myth_diagnosis",
                avoid_keywords=["双非", "名校"],
                body=(
                    "上周复盘了个挺典型的案例：一位同学早早刷高了语言成绩，却在临递交前发现目标院校根本不在自己能匹配的梯队里。\n"
                    "先别急着按自己的直觉拍板。把位置换一下就全通了：审核官拿到申请材料，先看院校背景和核心课匹配度，语言只是达标门槛。\n"
                    "如果前期没核对清楚各学院的真实门槛和课程偏好，后面花再多时间包装文书，也很难弥补方向偏差。\n"
                    "真正稳妥的节奏是倒推着走：先看官网公开门槛，再对照自己的成绩单挑最契合的梯度项目，最后再围绕这个项目打磨经历。\n"
                    "把主动权留在自己手里，比盲目广撒网省心太多。把你的基本背景私信发我，我帮你一起把申请顺序理顺。"
                ),
            ),
        ]
    else:
        hooks = [
            StylePackHook(id="data_contrast_open", name="反常识数据对照开场", psychology="数字反差制造认知好奇",
                          template="你以为【常规认知】？把官网数字摊开一看，真实差距比想象大得多。", adaptation_hint="切入录取率、学费与周期数据"),
            StylePackHook(id="sandbox_question", name="生活场景提问切入", psychology="降低专业门槛",
                          template="把【复杂政策】换算成日常生活里的一笔账，你一听就懂。", adaptation_hint="用生活类比拆解政策或回报"),
            StylePackHook(id="conclusion_ahead", name="结论前置破题", psychology="前3句给明确判断留住高意向人群",
                          template="【热点问题】别急着听风就是雨，一句话看清底层逻辑。", adaptation_hint="直接给政策或择校判断"),
        ]
        bridges = [
            StylePackBridge(id="one_line_frame", name="一句话定性承接", solves_flaw="避免背景铺垫过长",
                            logic="第3句直接定性核心机制，引出后续分层拆解。"),
            StylePackBridge(id="sandbox_enter", name="生活沙盘直接代入", solves_flaw="术语堆砌导致晦涩",
                            logic="用日常小生意或家庭账本先跑通逻辑，再回扣真实政策。"),
        ]
        architectures = [
            StylePackArchitecture(
                id="deep_layer_breakdown",
                name="剥洋葱逐层拆解",
                best_for="政策变化、院校财政、专业录取机制深度解读",
                preview_summary="抛反常现象 → 先看表面变化 → 拆底层成本与审核机制 → 给出可执行判断。",
                stages=["抛出反常现象与核心判断", "拆解表面直接变化", "切入官网口径与底层机制", "用真实脱敏案例验证", "落到听众可执行核对清单"],
            ),
            StylePackArchitecture(
                id="model_plus_reality",
                name="理想账本加现实摩擦",
                best_for="留学预算回报、学制工签、奖学金测算",
                preview_summary="先算理想账 → 转折引入现实变量（汇率/政策/就业）→ 给出实操底线。",
                stages=["先跑通最直观的理想账本", "转折指出容易漏算的现实变量", "逐项核对官网新口径", "给不同预算家庭的落地建议"],
            ),
            StylePackArchitecture(
                id="multi_path_compare",
                name="多路径横向对照",
                best_for="跨国联申、同校不同专业对比、直申与替代路径",
                preview_summary="抛统领问题 → 拆3条路径对比门槛与回报 → 总结选型铁律。",
                stages=["抛出核心选型问题", "横向拆解三条路径的硬门槛", "点明各自隐性代价", "收束到如何按自身条件匹配"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="breath_brake", name="复杂信息急刹车", mechanism="专业数据后用大白话安抚并给结论",
                                 triggers_or_phrases=["听个大概就行，咱直接看结论", "说白了落到你身上就一件事"]),
            StylePackRhythmValve(id="mid_rehook", name="中段悬念微钩子", mechanism="中段抛出第二层反差维持完播",
                                 triggers_or_phrases=["这事儿还没完", "更关键的还在后面一行"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="plain_truth", name="直给大实话", purpose="拉近距离亮核心观点",
                                    phrases=["讲实在的", "说句大实话", "说白了"]),
            StylePackTransitionSlot(slot_id="detail_zoom", name="细节深挖", purpose="引出容易被忽略的条款",
                                    phrases=["有一点容易看漏", "再往下看一行", "这儿有个细节"]),
            StylePackTransitionSlot(slot_id="key_mark", name="划重点停顿", purpose="提醒听众记住关键信息",
                                    phrases=["这里要划重点", "先看这一条", "最要紧的是这点"]),
            StylePackTransitionSlot(slot_id="audience_q", name="替观众发问", purpose="自然承接下一层逻辑",
                                    phrases=["你可能想问", "那问题来了", "听到这儿你会想"]),
            StylePackTransitionSlot(slot_id="concrete_calc", name="具象算账", purpose="用账本和例子落地",
                                    phrases=["咱们算笔账", "拿课表来看", "打个比方"]),
            StylePackTransitionSlot(slot_id="action_step", name="落地行动", purpose="自然过渡到结尾建议",
                                    phrases=["我的建议很简单", "先从这步来", "回去先看看"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="留学算账别只看学费，这三项最易漏",
                architecture_id="model_plus_reality",
                avoid_keywords=["学费", "汇率"],
                body=(
                    "讲实在的，很多家庭做留学预算，光盯着官网标的那一栏学费数字，算到最后往往超支一大截。\n"
                    "说白了，账面上的学费只是理想账本，真正拉开差距的，是后面加进来的三项现实摩擦。\n"
                    "先看这一条：不同城市的房租和生活费差距非常大，首都圈和非核心城市一年就能差出十来万。\n"
                    "再往下看一行，很多热门项目每年都会按通胀小幅调整学费，加上汇率和签证医疗附加费，整本账必须留出安全垫。\n"
                    "你可能想问，那预算卡在三四十万的家庭是不是就没机会冲好学校了？其实真不是。\n"
                    "咱们算笔账：把一年制紧缩项目、高性价比地区以及奖学金减免口径并排放到一起看，很多时候换个地区或细分专业，总花费能直接降下来一大块。\n"
                    "之前帮一位理工科同学梳理方案时，他原本只盯着最贵的单一城市，后来按官网数据对照完总投入和课程设置，转去同梯队另一所院校，既省了预算，课程含金量还更高。\n"
                    "我的建议很简单：做选校表之前，先把学费、生活费、附加费和目标就业出口写进同一张表，别只看单一榜单做决定。\n"
                    "把你的总预算、本科专业和意向地区私信发我，我帮你按最新官网口径把真实花费和可行梯队先算清楚。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="同校不同专业，申请难度能差多远",
                architecture_id="deep_layer_breakdown",
                avoid_keywords=["同校", "专业"],
                body=(
                    "很多同学选校只看综合排名，觉得进了同一所大学，各个专业难度应该差不多。说句大实话，这恰恰是最容易踩空的误区。\n"
                    "这里要划重点：名校不同学院的招生体量、申请池密度和先修课门槛，完全是几套独立标准。\n"
                    "有一点容易看漏，大家扎堆冲的纯泛商科，往往是申请人数最多、筛选最严的池子；而同校下面偏定量分析、数字管理或交叉学科的项目，不仅课表更扎实，竞争压力也合理得多。\n"
                    "那问题来了，怎么判断自己到底该冲哪个细分方向？拿课表来看，直接翻官网的模块清单和先修要求，看看你成绩单里高分课能对应上几门。\n"
                    "打个比方，同样是参加比赛，硬挤进高手扎堆的赛道容易陪跑，选一个跟自己核心优势完全贴合的分组，胜算会高出很多。\n"
                    "之前有位均分中等的同学，一开始非热门大类不申，后来把成绩单拆开逐门核对，转申同校一个强调数据分析的交叉项目，顺利拿到理想录取。\n"
                    "先从这步来：别光看专业名字好不好听，把目标学院的官网课程表和近两年录取偏好逐条对齐。\n"
                    "把你的本科专业、核心课分数和意向院校私信发我，我帮你筛出匹配度更高的细分方向。"
                ),
            ),
        ]

    cadence_moves = [
        StylePackCadenceMove(id="move_1", name="短句砸重点", technique="核心结论压到 15 字以内单独成句",
                             example="说白了，先看门槛再看排名。"),
        StylePackCadenceMove(id="move_2", name="自问自答提速", technique="用一句听众心里的疑问承接下一层证据",
                             example="你可能想问，那均分一般怎么办？"),
        StylePackCadenceMove(id="move_3", name="具体动作落点", technique="结尾不喊空话，给一个 5 分钟能做完的核对动作",
                             example="回去先翻目标项目官网的必修课列表。"),
    ]
    rewrite_pairs = [
        StylePackRewritePair(before="综上所述", after="说白了"),
        StylePackRewritePair(before="值得注意的是", after="有一点容易看漏"),
        StylePackRewritePair(before="学术含金量", after="专业课硬不硬"),
        StylePackRewritePair(before="综合评估适配度", after="拿你的成绩单逐条对课表"),
        StylePackRewritePair(before="存在较大不确定性", after="变数不小，容易踩空"),
        StylePackRewritePair(before="优化资源配置", after="把钱和时间花在刀刃上"),
    ]
    endings = [
        StylePackEndingExample(topic_type="选校定校", decision_point="背景与梯队不匹配",
                               ending_example="把你的本科院校、均分和预算私信发我，我帮你把最稳的申请梯队排清楚。"),
        StylePackEndingExample(topic_type="政策费用", decision_point="担心涨价或规则变化影响自己这届",
                               ending_example="把你的入学年份和意向地区发我，我按最新官网口径帮你核对一遍。"),
        StylePackEndingExample(topic_type="低分逆袭", decision_point="不确定短板能不能靠选专业绕开",
                               ending_example="把成绩单核心课分数发我，咱们看看哪些交叉方向最能放大你的优势。"),
    ]

    # 强制清洗：确保生成的 4 件套 0 串台词、0 高危词
    for anchor in anchors:
        anchor.title = _strip_forbidden_terms_in_text(anchor.title, forbidden_terms)
        anchor.body = _strip_forbidden_terms_in_text(anchor.body, forbidden_terms)

    patterns = StylePackPatterns(
        meta={
            "version": "1.0.0",
            "updated_at": _today_str(),
            "archetype": archetype,
            "description": f"基于 {len(selected)} 篇有效口播样本提炼的「{arch_label}」骨架与节奏规范。",
        },
        hooks=hooks,
        bridges=bridges,
        architectures=architectures,
        rhythm_valves=valves,
    )
    oral_bank = StylePackOralBank(
        meta={
            "version": "1.0.0",
            "updated_at": _today_str(),
            "description": f"{arch_label}口语衔接槽、节奏微动作与书面转口语改写库。",
        },
        usage_rules=[
            "按当前句子意图自然选用，严禁机械堆砌。",
            "同一衔接词全篇最多出现 1 次，不同功能槽轮换。",
            "严格贴合我方 IP 人设分寸，严禁出现原博主姓名、身份词与专属梗。",
        ],
        transition_slots=slots,
        cadence_moves=cadence_moves,
        written_to_oral_pairs=rewrite_pairs,
    )
    golden_anchors = StylePackGoldenAnchors(
        schema_version="1.0",
        version="1.0.0",
        updated_at=_today_str(),
        anti_cliche_rules=[
            "严禁出现任何原博主姓名、IP 称谓或专属梗。",
            "严禁出现报幕词（第一层/第二层/首先/其次/综上所述）。",
            "严禁脱离我方真实业务底座编造案例或夸大保录承诺。",
        ],
        anchors=anchors,
        topic_specific_ending_examples=endings,
        ending_anti_copy_rule="严禁照抄示范结尾，必须紧扣当前选题的核心卡点现写自然私信收口。",
    )
    return StylePack(
        manifest=manifest,
        patterns=patterns,
        oral_bank=oral_bank,
        golden_anchors=golden_anchors,
    )


def _refine_draft_with_gemini(
    base_draft: StylePack,
    selected: list[tuple[CreatorSampleItem, str]],
) -> StylePack:
    """live 模式下用 Gemini 从真实逐字稿提炼更具原博主辨识度的骨架/钩子/口语短语，失败则无缝回退 base_draft。"""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
    if not api_key:
        return base_draft
    try:
        from google import genai
        from google.genai import types
    except Exception:
        return base_draft

    model = os.getenv("GEMINI_SEARCH_MODEL") or "gemini-3.5-flash"
    excerpts = "\n\n".join(
        f"【样本{i}：{item.title or item.note_id}（{len(re.sub(r'\\s+', '', text))}字）】\n{text[:900]}"
        for i, (item, text) in enumerate(selected[:10], 1)
    )
    forbidden_str = "、".join(base_draft.manifest.forbidden_identity_terms)
    prompt = (
        f"你是小红书爆款口播架构拆解专家。请仅根据以下真实口播逐字稿，提炼该博主可复用的抽象表达骨架（绝不可抄原博主内容或人设）。\n"
        f"已判定原型：{base_draft.manifest.archetype}（{ARCHETYPE_LABELS[base_draft.manifest.archetype]}），呈现形态：{base_draft.manifest.format_type}。\n"
        f"严禁在输出中出现任何以下原博主防串台词：{forbidden_str}。\n"
        f"严禁出现保录/包过/100%录取/加我微信等高危违禁词。\n\n"
        f"请输出一个合法 JSON 对象，字段如下：\n"
        f'{{"notes":"1句话概括该博主最鲜明的表达特色",'
        f'"architectures":[{{"id":"snake_case_id","name":"8-14字架构名","best_for":"适合什么选题","preview_summary":"1句话推进爽感","stages":["阶段1","阶段2","阶段3","阶段4"]}}],'
        f'"transition_slots":[{{"slot_id":"slot_1","name":"功能槽名","purpose":"说话意图","phrases":["短语1","短语2","短语3"]}}],'
        f'"extra_forbidden_terms":["从样本中新发现的原博主专有梗或自称"]}}\n'
        f"要求：architectures 输出 3 到 4 套；transition_slots 至少 {6 if base_draft.manifest.archetype == 'solo_deep_knowledge' else 4} 槽且每槽至少 3 条短语。\n\n"
        f"真实口播逐字稿样本：\n{excerpts}"
    )
    try:
        with genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60000)) as client:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            raw = (resp.text or "").strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return base_draft
    except Exception as exc:
        _LOG.warning("拆解工坊 Gemini 增强提炼失败，自动回退确定性骨架: %s", exc)
        return base_draft

    updated = base_draft.model_copy(deep=True)
    extra_terms = [
        str(t).strip() for t in (data.get("extra_forbidden_terms") or [])
        if isinstance(t, str) and len(t.strip()) >= 2
    ]
    merged_forbidden = list(dict.fromkeys([*updated.manifest.forbidden_identity_terms, *extra_terms]))
    updated.manifest.forbidden_identity_terms = merged_forbidden

    notes = str(data.get("notes") or "").strip()
    if notes:
        updated.manifest.notes = _strip_forbidden_terms_in_text(notes, merged_forbidden)

    raw_archs = data.get("architectures") or []
    parsed_archs: list[StylePackArchitecture] = []
    seen_ids: set[str] = set()
    for idx, row in enumerate(raw_archs, 1):
        if not isinstance(row, dict):
            continue
        aid = re.sub(r"[^a-z0-9_]+", "_", str(row.get("id") or f"arch_{idx}").lower()).strip("_") or f"arch_{idx}"
        if aid in seen_ids:
            aid = f"{aid}_{idx}"
        name = _strip_forbidden_terms_in_text(str(row.get("name") or "").strip(), merged_forbidden)
        stages = [
            _strip_forbidden_terms_in_text(str(s).strip(), merged_forbidden)
            for s in (row.get("stages") or [])
            if str(s).strip()
        ]
        if name and len(stages) >= 3:
            seen_ids.add(aid)
            parsed_archs.append(StylePackArchitecture(
                id=aid[:36],
                name=name[:24],
                best_for=_strip_forbidden_terms_in_text(str(row.get("best_for") or "").strip(), merged_forbidden),
                preview_summary=_strip_forbidden_terms_in_text(str(row.get("preview_summary") or "").strip(), merged_forbidden),
                stages=stages[:6],
            ))
    if len(parsed_archs) >= 3:
        updated.patterns.architectures = parsed_archs[:5]
        # 同步修正黄金样稿引用的 architecture_id
        for idx, anchor in enumerate(updated.golden_anchors.anchors):
            anchor.architecture_id = updated.patterns.architectures[idx % len(updated.patterns.architectures)].id

    raw_slots = data.get("transition_slots") or []
    min_slots = 6 if updated.manifest.archetype == "solo_deep_knowledge" else 4
    parsed_slots: list[StylePackTransitionSlot] = []
    for idx, row in enumerate(raw_slots, 1):
        if not isinstance(row, dict):
            continue
        phrases = [
            _strip_forbidden_terms_in_text(str(p).strip(), merged_forbidden)
            for p in (row.get("phrases") or [])
            if str(p).strip()
        ]
        phrases = [p for p in phrases if p]
        if len(phrases) >= 3:
            parsed_slots.append(StylePackTransitionSlot(
                slot_id=re.sub(r"[^a-z0-9_]+", "_", str(row.get("slot_id") or f"slot_{idx}").lower()).strip("_") or f"slot_{idx}",
                name=_strip_forbidden_terms_in_text(str(row.get("name") or f"口语槽{idx}").strip(), merged_forbidden),
                purpose=_strip_forbidden_terms_in_text(str(row.get("purpose") or "").strip(), merged_forbidden),
                phrases=phrases[:6],
            ))
    if len(parsed_slots) >= min_slots:
        updated.oral_bank.transition_slots = parsed_slots

    return updated


def validate_style_pack_model(pack: StylePack) -> tuple[list[str], list[str]]:
    """与 skills/creator-disassembly/scripts/validate_style_pack.py 完全对齐的 4 件套硬校验。"""
    errors: list[str] = []
    warnings: list[str] = []
    m = pack.manifest
    if not re.fullmatch(r"[a-z0-9_]+", m.pack_id):
        errors.append("pack_id 必须为非空小写字母、数字或下划线")
    if not m.display_name.strip():
        errors.append("缺少风格展示名称 display_name")
    lp = m.length_policy
    if not (lp.min_chars <= lp.target_min_chars <= lp.target_max_chars <= lp.max_chars):
        errors.append("字数边界需满足 min_chars <= target_min_chars <= target_max_chars <= max_chars")
    forbidden = [t.strip() for t in m.forbidden_identity_terms if t.strip()]
    if not forbidden:
        errors.append("forbidden_identity_terms 至少需包含 1 个原博主防串台禁词")

    if len(pack.patterns.architectures) < 3:
        errors.append("patterns.yaml 至少需包含 3 套主干架构")
    arch_ids = {a.id for a in pack.patterns.architectures}
    for arch in pack.patterns.architectures:
        if len(arch.stages) < 3:
            errors.append(f"架构 {arch.name} 的阶段 steps 至少需 3 步")
    if len(pack.patterns.hooks) < 3:
        errors.append("patterns.yaml 至少需包含 3 种开头钩子")
    if len(pack.patterns.bridges) < 2:
        errors.append("patterns.yaml 至少需包含 2 种承接桥")

    min_slots = 6 if m.archetype == "solo_deep_knowledge" else 4
    if len(pack.oral_bank.transition_slots) < min_slots:
        errors.append(f"{ARCHETYPE_LABELS[m.archetype]}原型至少需 {min_slots} 个口语衔接槽")
    for slot in pack.oral_bank.transition_slots:
        if len(slot.phrases) < 3:
            errors.append(f"口语槽「{slot.name}」至少需 3 条可轮换短语")
    if len(pack.oral_bank.cadence_moves) < 3:
        errors.append("oral_style_bank 至少需 3 个节奏微动作")
    if len(pack.oral_bank.written_to_oral_pairs) < 6:
        errors.append("oral_style_bank 至少需 6 组书面转口语对照")

    if len(pack.golden_anchors.anchors) < 2:
        errors.append("golden_anchors 至少需 2 篇黄金示范稿")
    for anchor in pack.golden_anchors.anchors:
        if anchor.architecture_id and anchor.architecture_id not in arch_ids:
            errors.append(f"黄金示范稿 {anchor.anchor_id} 引用了不存在的架构 {anchor.architecture_id}")
        combined = f"{anchor.title}\n{anchor.body}"
        for term in forbidden:
            if term in combined:
                errors.append(f"防串台违规：黄金示范稿 {anchor.anchor_id} 出现原博主禁词「{term}」")
        for pat, label in HIGH_RISK_PATTERNS:
            if re.search(pat, combined):
                errors.append(f"高危违规话术：黄金示范稿 {anchor.anchor_id} 命中「{label}」")
        body_len = _clean_chars_count(anchor.body)
        if body_len < lp.min_chars or body_len > lp.max_chars:
            warnings.append(f"示范稿 {anchor.anchor_id} 字数 {body_len} 略超出 [{lp.min_chars}, {lp.max_chars}]")

    if len(pack.golden_anchors.topic_specific_ending_examples) < 3:
        errors.append("golden_anchors 至少需 3 组一题一收尾示范")

    oral_serialized = json.dumps(pack.oral_bank.model_dump(), ensure_ascii=False)
    for term in forbidden:
        if term in oral_serialized:
            errors.append(f"防串台违规：口语指纹库中混入原博主禁词「{term}」")

    return errors, warnings


def write_style_pack_to_dir(pack: StylePack, packs_dir: Path, *, overwrite: bool = False) -> Path:
    """将校验通过的标准 4 件套风格包原子落盘至 style_packs/<pack_id>/。"""
    pack_dir = packs_dir / pack.pack_id
    if pack_dir.exists() and not overwrite:
        raise ValueError(f"风格包 ID「{pack.pack_id}」已存在，请更换 pack_id 或勾选覆盖更新")
    if pack.pack_id == DEFAULT_STYLE_PACK_ID and not overwrite:
        raise ValueError("默认基准风格包 xiaolin 受保护，不可直接覆盖")

    tmp_dir = packs_dir / f".{pack.pack_id}.{uuid4().hex[:8]}.tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        (tmp_dir / "manifest.yaml").write_text(
            yaml.safe_dump(pack.manifest.model_dump(mode="json"), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (tmp_dir / "patterns.yaml").write_text(
            yaml.safe_dump(pack.patterns.model_dump(mode="json"), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (tmp_dir / "oral_style_bank.yaml").write_text(
            yaml.safe_dump(pack.oral_bank.model_dump(mode="json"), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (tmp_dir / "golden_anchors.json").write_text(
            json.dumps(pack.golden_anchors.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if pack_dir.exists():
            shutil.rmtree(pack_dir)
        tmp_dir.rename(pack_dir)
        return pack_dir
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


class DisassemblyStudioManager:
    """博主拆解工坊异步编排器：持久化任务、单队列 FunASR 限流、HITL 确认上线。"""

    def __init__(
        self,
        *,
        registry: StylePackRegistry,
        jobs_path: Path | None = None,
        uploads_dir: Path | None = None,
        asr_service: FunASRQueueService | None = None,
    ) -> None:
        self.registry = registry
        self.jobs_path = jobs_path or DEFAULT_DISASSEMBLY_JOBS_PATH
        self.uploads_dir = uploads_dir or DEFAULT_DISASSEMBLY_UPLOADS_DIR
        self.asr_service = asr_service or FunASRQueueService()
        self._lock = RLock()
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="disassembly-pipeline"
        )
        self._jobs: dict[str, DisassemblyJobRecord] = {}
        self._load_persisted()

    def _load_persisted(self) -> None:
        if not self.jobs_path.is_file():
            return
        try:
            raw = json.loads(self.jobs_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    job = DisassemblyJobRecord.model_validate(item)
                    if job.status in ("queued", "transcribing", "diagnosing", "extracting"):
                        job.status = "error"
                        job.stage = "任务因服务重启中断，请重新发起"
                        job.error = "服务重启导致进行中的拆解任务中断"
                    self._jobs[job.job_id] = job
        except Exception as exc:
            _LOG.warning("加载拆解工坊历史任务失败: %s", exc)

    def _persist_locked(self) -> None:
        self.jobs_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)[:100]
        payload = json.dumps([j.model_dump(mode="json") for j in ordered], ensure_ascii=False, indent=2)
        tmp = self.jobs_path.with_name(f".{self.jobs_path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.jobs_path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        tmp.unlink(missing_ok=True)

    def list_jobs(self) -> list[DisassemblyJobRecord]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def get_job(self, job_id: str) -> DisassemblyJobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            removed = self._jobs.pop(job_id, None)
            if removed is None:
                return False
            self._persist_locked()
            return True

    def start_job(
        self,
        bundle: CreatorSampleBundle,
        *,
        created_by: str = "",
        preferred_format_type: FormatType = "solo_teleprompter",
        mode: str = "mock",
        on_done: Callable[[DisassemblyJobRecord], None] | None = None,
    ) -> DisassemblyJobRecord:
        if not bundle.samples:
            raise ValueError("样本包内至少需要包含 1 条有效作品")
        job = DisassemblyJobRecord(
            created_by=created_by,
            source_adapter=bundle.source_adapter,
            mode_used=mode,
            status="queued",
            stage="样本已入库，等待拆解流水线启动",
            progress_percent=5,
            creator_nickname=bundle.creator.nickname,
            profile_url=bundle.creator.profile_url,
            preferred_format_type=preferred_format_type,
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._persist_locked()

        self._pool.submit(self._run_pipeline, job.job_id, bundle, mode, on_done)
        return job

    def _update_job(self, job_id: str, **patch: Any) -> DisassemblyJobRecord:
        with self._lock:
            job = self._jobs[job_id]
            for k, v in patch.items():
                setattr(job, k, v)
            job.updated_at = _now_iso()
            self._persist_locked()
            return job.model_copy(deep=True)

    def _run_pipeline(
        self,
        job_id: str,
        bundle: CreatorSampleBundle,
        mode: str,
        on_done: Callable[[DisassemblyJobRecord], None] | None,
    ) -> None:
        try:
            # Step 1: 针对缺少逐字稿但含音视频源的视频样本，走 FunASR 单队列转写
            transcribed_count = 0
            cache_hits = 0
            video_need_asr = [
                s for s in bundle.samples
                if s.note_type == "video" and not (s.transcript or "").strip() and (s.local_media_path or s.video_url)
            ]
            if video_need_asr:
                self._update_job(
                    job_id,
                    status="transcribing",
                    stage=f"FunASR 单队列转写中（0/{len(video_need_asr)}）",
                    progress_percent=18,
                )
                diarize = bundle.creator.platform != "none" and self.get_job(job_id).preferred_format_type == "multi_role_script"  # type: ignore[union-attr]
                for idx, item in enumerate(video_need_asr, 1):
                    try:
                        text, segs, from_cache = self.asr_service.transcribe_item(item, diarize=diarize)
                        if text:
                            item.transcript = text
                            item.speaker_segments = segs
                            transcribed_count += 1
                            if from_cache:
                                cache_hits += 1
                    except Exception as exc:
                        _LOG.warning("样本 %s FunASR 转写失败，将按工程底线过滤: %s", item.note_id, exc)
                    pct = 18 + int(27 * idx / max(1, len(video_need_asr)))
                    self._update_job(
                        job_id,
                        status="transcribing",
                        stage=f"FunASR 单队列转写中（{idx}/{len(video_need_asr)}）",
                        progress_percent=pct,
                    )

            # Step 2: 清洗去重 + 第 0 步原型诊断 + 违规/身份词扫描
            self._update_job(
                job_id,
                status="diagnosing",
                stage="正在执行样本清洗去重、第 0 步原型路由与违规词扫描",
                progress_percent=52,
            )
            selected, filtered = _clean_and_dedup_samples(bundle.samples)
            if not selected:
                raise ValueError("清洗过滤后没有剩余有效口播逐字稿样本（视频缺失逐字稿或篇幅过短）")

            job_snapshot = self.get_job(job_id)
            pref_fmt = job_snapshot.preferred_format_type if job_snapshot else "solo_teleprompter"
            archetype, fmt, scores, reasons, stats = _diagnose_archetype(selected, preferred_format_type=pref_fmt)
            risks, forbidden_terms = _extract_risk_and_identity(bundle.creator, selected)

            # Step 3: 四维拆骨肉生成标准 4 件套草案
            self._update_job(
                job_id,
                status="extracting",
                stage="正在按命中原型执行四维拆骨肉与 4 件套风格包草案生成",
                progress_percent=75,
            )
            draft = _build_deterministic_pack_draft(
                creator=bundle.creator,
                selected=selected,
                filtered_count=len(filtered),
                archetype=archetype,
                format_type=fmt,
                stats=stats,
                forbidden_terms=forbidden_terms,
                risks=risks,
            )
            if mode == "live":
                draft = _refine_draft_with_gemini(draft, selected)

            # Step 4: 4 件套契约自动体检
            val_errors, val_warnings = validate_style_pack_model(draft)
            checkup = DisassemblyCheckupReport(
                creator_nickname=bundle.creator.nickname,
                platform=bundle.creator.platform,
                sample_total=len(bundle.samples),
                sample_selected=len(selected),
                sample_filtered_out=len(filtered),
                transcribed_count=transcribed_count,
                asr_cache_hits=cache_hits,
                filtered_samples=filtered,
                median_chars=stats["median_chars"],
                p25_chars=stats["p25_chars"],
                p75_chars=stats["p75_chars"],
                avg_sentence_chars=stats["avg_sentence_chars"],
                recommended_archetype=archetype,
                recommended_archetype_label=ARCHETYPE_LABELS[archetype],
                recommended_format_type=fmt,
                recommended_format_label=FORMAT_LABELS[fmt],
                archetype_scores=scores,
                diagnosis_reasons=reasons,
                suggested_forbidden_terms=draft.manifest.forbidden_identity_terms,
                stripped_risk_findings=risks,
                validation_errors=val_errors,
                validation_warnings=val_warnings,
            )
            final_job = self._update_job(
                job_id,
                status="awaiting_confirmation",
                stage="拆解体检单已生成，请人工核对防串台词后一键上线",
                progress_percent=100,
                checkup=checkup,
                draft_pack=draft,
            )
            if on_done:
                on_done(final_job)
        except Exception as exc:
            _LOG.exception("拆解任务 %s 执行失败", job_id)
            final_job = self._update_job(
                job_id,
                status="error",
                stage="拆解失败",
                error=str(exc),
            )
            if on_done:
                on_done(final_job)

    def publish_job(self, job_id: str, overrides: PublishStylePackOverrides) -> tuple[DisassemblyJobRecord, StylePack]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"找不到拆解任务：{job_id}")
            if job.draft_pack is None:
                raise ValueError("该拆解任务尚未生成可上线的风格包草案")
            pack = job.draft_pack.model_copy(deep=True)

        # 应用管理员 HITL 勾选与编辑
        if overrides.pack_id is not None and overrides.pack_id.strip():
            pack.manifest.pack_id = overrides.pack_id.strip().lower()
        if overrides.display_name is not None and overrides.display_name.strip():
            pack.manifest.display_name = overrides.display_name.strip()
        if overrides.archetype is not None:
            pack.manifest.archetype = overrides.archetype
        if overrides.format_type is not None:
            pack.manifest.format_type = overrides.format_type
        if overrides.notes is not None:
            pack.manifest.notes = overrides.notes.strip()
        if overrides.length_policy is not None:
            pack.manifest.length_policy = overrides.length_policy
        if overrides.forbidden_identity_terms is not None:
            cleaned_terms = list(dict.fromkeys(t.strip() for t in overrides.forbidden_identity_terms if t.strip()))
            pack.manifest.forbidden_identity_terms = cleaned_terms
        if overrides.selected_architecture_ids:
            selected_set = set(overrides.selected_architecture_ids)
            kept_archs = [a for a in pack.patterns.architectures if a.id in selected_set]
            if len(kept_archs) < 3:
                raise ValueError("至少需要保留 3 套主干叙事架构才能上线风格包")
            pack.patterns.architectures = kept_archs
            for idx, anchor in enumerate(pack.golden_anchors.anchors):
                if anchor.architecture_id not in selected_set:
                    anchor.architecture_id = kept_archs[idx % len(kept_archs)].id

        # 落盘前再按最新禁词表二次清洗，保证 0 串台
        forbidden = pack.manifest.forbidden_identity_terms
        for anchor in pack.golden_anchors.anchors:
            anchor.title = _strip_forbidden_terms_in_text(anchor.title, forbidden)
            anchor.body = _strip_forbidden_terms_in_text(anchor.body, forbidden)
        for slot in pack.oral_bank.transition_slots:
            slot.phrases = [p for p in (_strip_forbidden_terms_in_text(x, forbidden).strip() for x in slot.phrases) if p]

        errors, warnings = validate_style_pack_model(pack)
        if errors:
            raise ValueError("风格包校验未通过：" + "；".join(errors))

        write_style_pack_to_dir(pack, self.registry.packs_dir, overwrite=overrides.overwrite)
        loaded = self.registry.get_pack(pack.pack_id, fallback_default=False)

        with self._lock:
            job = self._jobs[job_id]
            job.draft_pack = loaded
            if job.checkup is not None:
                job.checkup.validation_errors = errors
                job.checkup.validation_warnings = warnings
            job.status = "published"
            job.stage = f"已上线至创作中心（{loaded.display_name}）"
            job.published_pack_id = loaded.pack_id
            job.published_at = _now_iso()
            job.updated_at = _now_iso()
            self._persist_locked()
            return job.model_copy(deep=True), loaded

    def delete_style_pack(self, pack_id: str) -> bool:
        cleaned = (pack_id or "").strip()
        if not cleaned:
            raise ValueError("pack_id 不能为空")
        if cleaned == DEFAULT_STYLE_PACK_ID:
            raise ValueError("默认基准风格包 xiaolin 受保护，不可删除")
        target = self.registry.packs_dir / cleaned
        if not target.is_dir():
            return False
        shutil.rmtree(target)
        # 触发注册表缓存同步
        self.registry.list_packs()
        return True
