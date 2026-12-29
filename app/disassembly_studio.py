"""阶段 3 博主拆解工坊（冲刺 A 升级版）：SocialDataX 自动采集 + FunASR 单队列缓存转写 + Skill 100% 同源精拆 + 知识库双写与成员隔离。

严格落实 PRD 4 条工程底线：
1. 绝不用视频配文（caption_body）冒充口播稿；缺失逐字稿的视频必须走 FunASR 转写，无法转写则明确过滤；
2. 100% 同源读取 skills/creator-disassembly/ 成熟 Skill 4 文件驱动主力大模型精拆，全流程锁定单人口播稿（solo_teleprompter）；
3. 本机 RTX 3080 FunASR 严格走单队列（max_workers=1）限流排队 + note_id 永久缓存；
4. 确认后双写落库：① 可读 Markdown 架构拆解手册存入个人/共享知识库（structure_only 隔离）；② 4 件套风格包热加载（默认个人私有，管理员可设全团队共享）。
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
    StylePackOralSlot as StylePackTransitionSlot,
    StylePackPatterns,
    StylePackPersonaAxes,
    StylePackRegistry,
    StylePackRewritePair,
    StylePackRhythmValve,
    StylePackSourceSummary,
)

_LOG = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))
_REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = _REPO_ROOT / "skills" / "creator-disassembly"
DEFAULT_DISASSEMBLY_JOBS_PATH = _REPO_ROOT / ".local_data" / "disassembly_jobs.json"
DEFAULT_ASR_CACHE_DIR = _REPO_ROOT / ".local_data" / "asr_cache"
DEFAULT_CREATOR_KB_DIR = _REPO_ROOT / ".local_data" / "creator_kb_docs"

JobStatus = Literal[
    "queued",
    "collecting",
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
    "点击下方链接",
    "小黄车",
    "团购链接",
    "同款链接",
    "限时秒杀",
    "限时优惠",
    "下单立减",
    "立刻下单",
    "专属优惠券",
    "直播间拍",
    "扫码报名",
    "报名费仅需",
    "抽奖送",
    "品牌方赞助",
    "广告合作",
)

_SOFT_HOOK_TAIL_RE = re.compile(
    r"(?:私信我|私信问我|私信聊|后台私信|评论区(?:留言|评论|聊聊|问我|告诉我|打出来|扣)|"
    r"有问题.{0,10}(?:私信|评论区)|欢迎.{0,8}(?:私信|评论区))"
)


def classify_sample_traffic_type(text: str) -> tuple[Literal["organic_pure", "organic_soft_hook", "paid_ad"], str]:
    """按老板三类视频口径自动分类：1.纯自然流无钩子 / 2.自然流轻互动钩子 / 3.纯信息流广告。"""
    ad_hit = next((kw for kw in HARD_AD_SIGNALS if kw in (text or "")), None)
    if ad_hit:
        return "paid_ad", ad_hit
    tail = (text or "")[-140:]
    if match := _SOFT_HOOK_TAIL_RE.search(tail):
        return "organic_soft_hook", match.group(0)
    return "organic_pure", ""

_MULTI_ROLE_TAG_RE = re.compile(r"(?m)^\s*\[[^\]]{1,12}\]\s*")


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


def _safe_owner_slug(owner_key: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff-]+", "_", (owner_key or "default").strip()).strip("_")
    return cleaned[:32] or "default"


def _clean_chars_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？!?；;\n]+", text or "") if s.strip()]


def load_skill_methodology_files() -> dict[str, str]:
    """实时从磁盘读取成熟 creator-disassembly Skill 文件，确保网站拆解与 Skill 100% 同源。"""
    files = {
        "skill_md": SKILL_DIR / "SKILL.md",
        "archetypes_md": SKILL_DIR / "references" / "archetypes.md",
        "schemas_md": SKILL_DIR / "references" / "schemas_and_templates.md",
    }
    loaded: dict[str, str] = {}
    for key, path in files.items():
        if path.is_file():
            loaded[key] = path.read_text(encoding="utf-8")
        else:
            loaded[key] = ""
    return loaded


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


class SelectedSampleSummary(_BaseModel):
    note_id: str
    title: str = ""
    like_count: int = 0
    collect_count: int = 0
    char_count: int = 0
    note_url: str = ""
    traffic_type: Literal["organic_pure", "organic_soft_hook"] = "organic_pure"


class RiskFinding(_BaseModel):
    pattern_label: str
    matched_text: str
    sample_title: str = ""


class DisassemblyCheckupReport(_BaseModel):
    creator_nickname: str
    platform: str = "xiaohongshu"
    skill_source_loaded: bool = True
    sample_total: int = 0
    sample_selected: int = 0
    sample_filtered_out: int = 0
    transcribed_count: int = 0
    asr_cache_hits: int = 0
    collection_meta: dict[str, Any] = Field(default_factory=dict)
    traffic_type_breakdown: dict[str, int] = Field(default_factory=dict)
    selected_samples: list[SelectedSampleSummary] = Field(default_factory=list)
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
    owner_key: str = "default"
    visibility: Literal["personal", "shared"] = "personal"
    source_adapter: str = "pasted_text"
    mode_used: str = "mock"
    status: JobStatus = "queued"
    stage: str = "等待开始"
    progress_percent: int = 0
    creator_nickname: str = ""
    profile_url: str = ""
    requested_limit: int = 20
    sort_by: Literal["likes", "engagement"] = "likes"
    preferred_format_type: FormatType = "solo_teleprompter"
    error: str | None = None
    checkup: DisassemblyCheckupReport | None = None
    draft_pack: StylePack | None = None
    published_pack_id: str | None = None
    published_handbook_path: str | None = None
    published_at: str | None = None


class PublishStylePackOverrides(_BaseModel):
    pack_id: str | None = None
    display_name: str | None = None
    public_persona_label: str | None = None
    archetype: ArchetypeType | None = None
    format_type: FormatType | None = None
    visibility: Literal["personal", "shared"] | None = None
    notes: str | None = None
    forbidden_identity_terms: list[str] | None = None
    length_policy: StylePackLengthPolicy | None = None
    selected_architecture_ids: list[str] | None = None
    content_goals: list[str] | None = None
    overwrite: bool = False


class CreatorHandbookSummary(_BaseModel):
    pack_id: str
    display_name: str
    public_persona_label: str = ""
    archetype_label: str = ""
    owner_key: str = "system"
    visibility: Literal["personal", "shared"] = "shared"
    relative_path: str
    updated_at: str = ""
    size_bytes: int = 0


class FunASRQueueService:
    """本机 RTX 3080 FunASR 单队列限流转写服务（严格 max_workers=1，自动路由至 .venv-asr 并复用 note_id 缓存）。"""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir or DEFAULT_ASR_CACHE_DIR
        self._lock = RLock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="funasr-single-queue"
        )
        self._pending_count = 0

    def _resolve_asr_python(self) -> Path:
        configured = os.getenv("FUNASR_PYTHON", "").strip()
        if configured and Path(configured).is_file():
            return Path(configured)
        candidates = (
            _REPO_ROOT / ".venv-asr" / "Scripts" / "python.exe",
            _REPO_ROOT / ".venv-asr" / "bin" / "python",
            _REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        )
        for cand in candidates:
            if cand.is_file():
                return cand
        import sys
        return Path(sys.executable)

    def status(self) -> dict[str, Any]:
        with self._lock:
            pending = self._pending_count
        cached_files = len(list(self.cache_dir.glob("*.json"))) if self.cache_dir.is_dir() else 0
        asr_py = self._resolve_asr_python()
        return {
            "max_workers": 1,
            "pending_tasks": pending,
            "cache_dir": str(self.cache_dir),
            "cached_transcripts": cached_files,
            "asr_python": str(asr_py),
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

    def transcribe_batch(
        self,
        items: list[CreatorSampleItem],
        *,
        diarize: bool = False,
        progress_callback: Callable[[int, int, int], None] | None = None,
    ) -> tuple[int, int, list[str]]:
        """批量转写视频（优先命中缓存，未命中部分单次拉起 .venv-asr 加载一次 RTX 3080 模型完成全批）。

        返回 (transcribed_count, cache_hits, errors)。
        """
        transcribed_count = 0
        cache_hits = 0
        errors: list[str] = []
        need_gpu: list[CreatorSampleItem] = []

        for item in items:
            if (item.transcript or "").strip():
                transcribed_count += 1
                cache_hits += 1
                continue
            cached = self.read_cached(item.note_id)
            if cached is not None:
                item.transcript = str(cached.get("transcript") or "").strip()
                item.speaker_segments = list(cached.get("speaker_segments") or [])
                transcribed_count += 1
                cache_hits += 1
                continue
            if not item.local_media_path and not item.video_url:
                continue
            need_gpu.append(item)

        if progress_callback:
            progress_callback(transcribed_count, len(items), cache_hits)
        if not need_gpu:
            return transcribed_count, cache_hits, errors

        with self._lock:
            self._pending_count += 1
        try:
            future = self._executor.submit(
                self._run_asr_subprocess_batch,
                need_gpu,
                diarize,
                len(items),
                transcribed_count,
                cache_hits,
                progress_callback,
            )
            sub_ok, sub_hits, sub_errs = future.result()
            transcribed_count += sub_ok
            cache_hits += sub_hits
            errors.extend(sub_errs)
            return transcribed_count, cache_hits, errors
        finally:
            with self._lock:
                self._pending_count = max(0, self._pending_count - 1)

    def _run_asr_subprocess_batch(
        self,
        need_gpu: list[CreatorSampleItem],
        diarize: bool,
        total_items: int,
        base_done: int,
        base_hits: int,
        progress_callback: Callable[[int, int, int], None] | None,
    ) -> tuple[int, int, list[str]]:
        import subprocess
        import tempfile

        asr_python = self._resolve_asr_python()
        script_path = _REPO_ROOT / "tools" / "asr" / "transcribe_bundle.py"
        if not script_path.is_file():
            raise RuntimeError(f"找不到转写脚本：{script_path}")

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        errors: list[str] = []
        done_now = 0
        hits_now = 0

        with tempfile.TemporaryDirectory(prefix="disassembly_asr_") as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / "bundle_in.json"
            out_path = tmp_dir / "bundle_out.json"
            payload = {"samples": [item.model_dump() for item in need_gpu]}
            in_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

            cmd = [
                str(asr_python),
                "-u",
                str(script_path),
                "--bundle",
                str(in_path),
                "--output",
                str(out_path),
                "--cache-dir",
                str(self.cache_dir),
            ]
            if diarize:
                cmd.append("--diarize")

            sub_env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
            proc = subprocess.Popen(
                cmd,
                cwd=str(_REPO_ROOT),
                env=sub_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            tail_lines: list[str] = []
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                tail_lines.append(line)
                if len(tail_lines) > 25:
                    tail_lines.pop(0)
                if line.startswith("[FAIL"):
                    errors.append(line)
                elif line.startswith("[ASR") or line.startswith("[CACHE]"):
                    done_now += 1
                    if line.startswith("[CACHE]"):
                        hits_now += 1
                    if progress_callback:
                        progress_callback(min(total_items, base_done + done_now), total_items, base_hits + hits_now)
            rc = proc.wait()

            if out_path.is_file():
                out_data = json.loads(out_path.read_text(encoding="utf-8"))
                by_id = {
                    str(s.get("note_id") or ""): s
                    for s in (out_data.get("samples") or [])
                    if isinstance(s, dict)
                }
                ok_count = 0
                for item in need_gpu:
                    matched = by_id.get(item.note_id)
                    if matched and str(matched.get("transcript") or "").strip():
                        item.transcript = str(matched["transcript"]).strip()
                        item.speaker_segments = list(matched.get("speaker_segments") or [])
                        ok_count += 1
                    else:
                        cached = self.read_cached(item.note_id)
                        if cached:
                            item.transcript = str(cached.get("transcript") or "").strip()
                            item.speaker_segments = list(cached.get("speaker_segments") or [])
                            ok_count += 1
                if rc != 0 and ok_count == 0:
                    errors.append(" / ".join(tail_lines[-4:]) or f"FunASR 进程退出码 {rc}")
                return ok_count, hits_now, errors

            # 若整批中断，仍尝试从 cache_dir 回收已完成的单条转写
            recovered = 0
            for item in need_gpu:
                cached = self.read_cached(item.note_id)
                if cached:
                    item.transcript = str(cached.get("transcript") or "").strip()
                    item.speaker_segments = list(cached.get("speaker_segments") or [])
                    recovered += 1
            if recovered == 0:
                errors.append(" / ".join(tail_lines[-4:]) or f"FunASR 子进程异常退出 (code={rc})")
            return recovered, hits_now, errors

    def transcribe_item(self, item: CreatorSampleItem, *, diarize: bool = False) -> tuple[str, list[dict[str, Any]], bool]:
        """单条兼容接口，底层复用批量单队列逻辑。"""
        ok, hits, errs = self.transcribe_batch([item], diarize=diarize)
        if ok and (item.transcript or "").strip():
            return (item.transcript or "").strip(), list(item.speaker_segments), hits > 0
        raise RuntimeError(errs[0] if errs else f"视频 {item.note_id} 转写失败")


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
    *,
    sort_by: Literal["likes", "engagement"] = "likes",
) -> tuple[list[tuple[CreatorSampleItem, str]], list[FilteredSampleNotice]]:
    """清洗并筛选高赞有效口播样本。

    处理流水线：按点赞/综合热度降序 -> 剔除无真实口播逐字稿的视频 -> 隔离第 3 类纯信息流广告
    -> 过滤低于 80 字的水贴 -> 基于 3-gram 重合度（>=0.72）去除矩阵微调重复稿（上限保留 24 篇）。
    """
    kept: list[tuple[CreatorSampleItem, str]] = []
    filtered: list[FilteredSampleNotice] = []
    seen_sets: list[set[str]] = []

    def rank_key(s: CreatorSampleItem) -> tuple[int, int]:
        primary = (s.like_count + s.collect_count * 2) if sort_by == "engagement" else s.like_count
        return primary, _clean_chars_count(_sample_effective_text(s) or "")

    ranked = sorted(samples, key=rank_key, reverse=True)
    for item in ranked:
        text = _sample_effective_text(item)
        if not text:
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason="视频笔记缺少真实口播逐字稿（已按工程底线拒绝用配文替代）",
            ))
            continue
        traffic_type, hit_signal = classify_sample_traffic_type(text)
        if traffic_type == "paid_ad":
            filtered.append(FilteredSampleNotice(
                note_id=item.note_id,
                title=item.title or item.note_id,
                reason=f"第3类·纯信息流/广告样本（命中「{hit_signal}」，已隔离不混入自然流拆解）",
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
) -> tuple[ArchetypeType, FormatType, dict[str, int], list[str], dict[str, Any]]:
    """基于语料信号密度与篇幅分位数诊断博主最优原型（深度知识 / 短平快避坑 / 案例反转）。

    设计要点：弱化纯字数对原型 1 的硬偏置，以故事/痛点/机制关键词密度为主导，
    并统一锁定输出拍摄形态为单人口播提词器（solo_teleprompter）。
    """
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
    story_markers = len(re.findall(
        r"有个|有位|前几天|上周|去年|后来|结果|反转|没想到|客户|候选人|案例|复盘|叫停|当事人|面试|案子|案情|现场|凶手|故事|误判",
        all_text,
    ))
    sharp_markers = len(re.findall(
        r"别再|千万别|听我一句劝|什么？|你以为|醒醒|踩坑|踩雷|大错特错|亏死|别自己骗自己|死盯|别信|劝退|智商税|大实话|真不是",
        all_text,
    ))
    deep_markers = len(re.findall(r"原理|机制|财报|数据|对比|模型|周期|底层|拆解|为什么|打个比方|好比", all_text))

    story_density = story_markers / sample_count
    sharp_density = sharp_markers / sample_count
    deep_density = deep_markers / sample_count

    # 降低纯字数对深度原型的硬偏置：小红书真实高赞口播普遍 700–1500 字，应以叙事/痛点/机制信号密度为主导
    score_deep = 22 + (16 if median_c >= 750 else 8 if median_c >= 520 else 0) + min(45, int(deep_density * 10))
    score_sharp = (
        22
        + (22 if median_c <= 520 and sharp_density >= 1.5 else 10 if median_c <= 520 else 0)
        + (10 if avg_sent <= 18 and sharp_density >= 1.5 else 0)
        + min(45, int(sharp_density * 12))
    )
    score_story = (
        22
        + (16 if 260 <= median_c <= 1400 else 8)
        + min(48, int(story_density * 11))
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

    # 按用户明确要求：目前统一锁定单人口播稿（solo_teleprompter），杜绝多角色标签
    fmt: FormatType = "solo_teleprompter"
    reasons.append("已按当前拍摄形态锁定为「单人口播提词器（solo_teleprompter）」，即使原样本含情景互动也统一提纯为单人出镜口播。")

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
    """扫描样本中的高危合规承诺词，并提炼原博主专属身份禁用词清单。

    禁词正则仅捕获显式自我介绍称谓并排除通用高频词，避免写稿阶段误触发红线拦截。
    """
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
    # 仅匹配明确的自我介绍称谓（严禁捕获“关注这个话题 / 我是打工的”等普通高频词，防止误触红线）
    generic_intro_stop = re.compile(
        r"^(?:一个|大家|你们|我们|这里|今天|专门|打工|老板|你的|男领导|女领导|职场|话题|这个|那个|"
        r"觉得|真的|现在|以前|最近|当时|其实|如果|因为|所以|比如|单身|前夫|异类|非常|希望|可以|拿自己)"
    )
    for m in re.finditer(r"(?:大家好[，,\s]*我是|哈喽[，,\s]*我是|我是你们的|我叫)([\u4e00-\u9fa5A-Za-z0-9]{2,6})", combined):
        cand = m.group(1).strip()
        if (
            cand
            and cand not in forbidden
            and not generic_intro_stop.match(cand)
            and not cand.endswith(("的", "了", "吗", "呢", "啊", "吧", "呀", "哦"))
        ):
            forbidden.append(cand)
        if len(forbidden) >= 10:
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


def _default_commercial_meta(archetype: ArchetypeType) -> tuple[str, StylePackPersonaAxes, list[str]]:
    if archetype == "short_sharp_pain":
        return (
            "犀利避坑嘴替",
            StylePackPersonaAxes(sharpness=5, warmth=2, authority=4, storytelling=3),
            ["犀利避坑", "痛点引流", "高评论互动"],
        )
    if archetype == "story_dialogue_reversal":
        return (
            "冷静案例拆局顾问",
            StylePackPersonaAxes(sharpness=3, warmth=3, authority=5, storytelling=5),
            ["案例复盘", "建立信任", "高客单转化"],
        )
    return (
        "理性硬核拆解师",
        StylePackPersonaAxes(sharpness=3, warmth=3, authority=5, storytelling=4),
        ["深度拆解", "建立权威", "高收藏涨粉"],
    )


def _strip_forbidden_terms_in_text(text: str, forbidden_terms: list[str]) -> str:
    result = _MULTI_ROLE_TAG_RE.sub("", text or "")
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
    owner_key: str = "default",
    visibility: Literal["personal", "shared"] = "personal",
) -> StylePack:
    """确定性四维拆解草案（零费用可跑通，并保证 100% 满足 4 件套校验契约与商业化字段）。"""
    pack_id = _slugify_pack_id(creator.creator_id or creator.nickname)
    short_nick = creator.nickname.strip()[:16]
    arch_label = ARCHETYPE_LABELS.get(archetype, archetype)
    length_policy = _compute_length_policy(archetype, stats)
    stripped_labels = list(dict.fromkeys(r.pattern_label for r in risks)) or ["保录/包过类绝对化承诺", "站外导流违禁词"]
    pub_label, axes, goals = _default_commercial_meta(archetype)

    manifest = StylePackManifest(
        schema_version="1.1",
        pack_id=pack_id,
        display_name=f"{short_nick}｜{arch_label}",
        tenant_id="default",
        owner_key=owner_key or "default",
        visibility=visibility,
        industry_agnostic=True,
        public_persona_label=pub_label,
        persona_axes=axes,
        content_goals=goals,
        industry_tags=["study_abroad"],
        archetype=archetype,
        format_type="solo_teleprompter",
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
        notes=f"从 {len(selected)} 篇高赞口播视频提炼，风格偏向{arch_label}（约 {stats['median_chars']} 字/篇）。",
    )

    if archetype == "short_sharp_pain":
        hooks = [
            StylePackHook(id="slap_myth_open", name="反常识冷水暴击", psychology="前3秒直接打碎听众固有幻想",
                          template="【目标人群】听我一句劝！别再被【常见误区】忽悠了！", adaptation_hint="直击消费/决策/预算常见误区"),
            StylePackHook(id="callout_audience_pain", name="精准点名人群痛点", psychology="强代入感触发停留",
                          template="预算【区间】准备做【目标决策】的先停一下！", adaptation_hint="按预算/阶段/核心场景精准点名"),
            StylePackHook(id="loss_aversion_alert", name="真金白银避损预警", psychology="损失厌恶高于收益吸引",
                          template="花大钱做【决策】前，这笔隐性账你算清楚了吗？", adaptation_hint="切入涨价、税费、维护与长期回报"),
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
                best_for="大件消费避坑、选型踩雷、预算误区、反常识真相",
                preview_summary="前3秒泼冷水破幻想 → 替观众反问再戳穿 → 亮真实代价 → 给1条死盯行动令。",
                stages=["反常识冷水暴击开场", "自问自答拆穿常见借口", "亮官方口径与真实隐性代价", "给死盯一条的硬核行动令", "一句扎心反转金句自然收刀"],
            ),
            StylePackArchitecture(
                id="three_traps_rapid",
                name="三连避坑短刀快拆",
                best_for="行业套路拆穿、报价陷阱、决策时间线误区",
                preview_summary="开场点名最容易踩的坑 → 连续三记短刀拆解后果 → 结尾直给替代路线。",
                stages=["开场点名高频踩坑人群", "第一刀戳破表面卖点", "第二刀算清隐性成本账", "第三刀给出可落地替代解", "一句直白现实原则干脆定音"],
            ),
            StylePackArchitecture(
                id="myth_vs_reality_flip",
                name="以为vs现实强反差对照",
                best_for="宣传落差、投入回报偏差、关键条款对照",
                preview_summary="一句话并置“你以为的”和“真实落地的”反差 → 拆核心分水岭 → 给出可执行底线。",
                stages=["你以为vs真实数据强对照", "拆穿信息差来源", "用真实生活场景印证分水岭", "给出下一步底线动作"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="mock_qa_valve", name="自问自答急停阀", mechanism="中段用一句尖锐反问拉回注意力",
                                 triggers_or_phrases=["什么？你说大家都这么选？", "醒醒吧，真不是你想的那样"]),
            StylePackRhythmValve(id="one_rule_anchor", name="死盯一条收束阀", mechanism="结尾把复杂判断压成1条好记规则",
                                 triggers_or_phrases=["你就死盯一条：", "记住这个底线就行"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="blunt_open", name="直给亮底牌", purpose="省去寒暄直接拍板",
                                    phrases=["我直截了当说", "听我一句实在话", "先把话放这儿"]),
            StylePackTransitionSlot(slot_id="rebut_excuse", name="戳穿幻想反问", purpose="替观众嘴硬再拆穿",
                                    phrases=["别自己骗自己", "你真以为这么简单？", "醒醒吧，账不是这么算的"]),
            StylePackTransitionSlot(slot_id="hard_fact", name="甩硬核证据", purpose="切入公开条款和真实代价",
                                    phrases=["合同白纸黑字写着", "把账摊开算一眼", "真刀真枪看结果"]),
            StylePackTransitionSlot(slot_id="action_close", name="硬核行动令", purpose="给出立刻能做的动作",
                                    phrases=["你就死盯一条", "回去先查这三项", "别急着交钱，先核对"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="买大件别乱冲，先把这笔账算清",
                architecture_id="sharp_slap_action",
                avoid_keywords=["大件消费", "家电"],
                body=(
                    "准备花大钱买大件的听我一句劝！别再盯着宣传海报上的特价直接交定金了。\n"
                    "我直截了当说，很多人不是预算不够，是第一步看报价就把自己送进了坑里。\n"
                    "什么？你说大家都这么选，应该没问题？别自己骗自己！\n"
                    "合同白纸黑字写着核心件保修年限和安装加项，看着便宜八百块，上门加完材料费反倒多掏两千。\n"
                    "我见过太多人图省事扫两眼就签字，真出故障找售后扯皮，耗掉的精力比省下的钱贵多了。\n"
                    "你就死盯一条：掏钱前先把保修条款和全部附带费用摊开问透，再决定下不下单。\n"
                    "记住，花钱是为了给自己买省心，不是为了给面子买单。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="预算紧还硬冲高配？先停一下",
                architecture_id="three_traps_rapid",
                avoid_keywords=["高配", "预算"],
                body=(
                    "预算卡得紧还想硬冲旗舰高配的先停一下！听我一句实在话，硬莽大概率买回来吃灰。\n"
                    "把账摊开算一眼：宣传单上最花哨的那堆功能，普通人一年到头根本用不上三次。\n"
                    "醒醒吧，账不是这么算的！第一刀别碰华而不实的噱头配置，第二刀别忽略后面的长期维护费。\n"
                    "真想买得划算，得把每天高频用得上的核心性能和靠谱售后摆在最前面。\n"
                    "回去先查这三项：核心部件质保几年、日常耗材贵不贵、真坏了本地好不好修。\n"
                    "挑配置拿不准的，评论区聊聊或者私信问我都行。"
                ),
            ),
        ]
    elif archetype == "story_dialogue_reversal":
        hooks = [
            StylePackHook(id="client_scene_freeze", name="咨询现场急停开场", psychology="单人复述真实求助瞬间制造悬念",
                          template="前几天有位朋友急着问我：【常见冲动决定】？听到这儿我直接叫停了他。",
                          adaptation_hint="用真实脱敏求助提问切入"),
            StylePackHook(id="good_hand_trap", name="好牌打烂复盘切入", psychology="反差感引发自我对照",
                          template="上周复盘了一个特别可惜的案例，条件明明不差，却偏偏卡在了【隐蔽误区】。",
                          adaptation_hint="复盘高预期却踩坑的真实经历"),
            StylePackHook(id="reverse_seat_open", name="换位对面视角开场", psychology="信息差与专业掌控感",
                          template="站到对方立场对面看一眼，你就会明白为什么【直觉做法】反而最吃亏。",
                          adaptation_hint="站在决策对方/供应方视角拆局"),
        ]
        bridges = [
            StylePackBridge(id="pause_zoom_out", name="急停拉远拆结构", solves_flaw="避免流水账讲故事",
                            logic="先复述当事人的焦急判断，立刻按暂停键，用过来人视角点破真正卡点。"),
            StylePackBridge(id="perspective_flip", name="对立视角换位揭秘", solves_flaw="听众只看自己忽略对方标准",
                            logic="用“换到对方桌子上来看”把情绪冲突转化为可执行的破局顺序。"),
        ]
        architectures = [
            StylePackArchitecture(
                id="case_freeze_reversal",
                name="现场急停+换位反转拆局",
                best_for="真实脱敏案例复盘、谈判避坑、方案纠偏",
                preview_summary="单人复述咨询卡点并叫停 → 拆解当事人盲区 → 换位对面视角给破局顺序 → 落普适提醒。",
                stages=["单人复述现场并急停", "还原当事人的直觉误区", "切换对面视角点破核心矛盾", "给出调序破局动作与结果", "输出不针对个人的普适提醒与收口"],
            ),
            StylePackArchitecture(
                id="three_turn_story",
                name="三幕递进案例复盘",
                best_for="复杂决策、临时补救、预算分歧沟通",
                preview_summary="开局抛困境 → 中段揭隐藏变量形成反转 → 结尾给出低风险操作思路。",
                stages=["抛出真实脱敏困境", "拆解第一轮踩坑原因", "引入关键前置核对完成反转", "沉淀普通人可直接照抄的法则"],
            ),
            StylePackArchitecture(
                id="calm_myth_diagnosis",
                name="冷静拆局+顺序重排",
                best_for="策略规划、短板弥补、多方案二选一",
                preview_summary="不制造焦虑，用冷静口吻拆出“顺序做反了”的本质，给出三步重排解法。",
                stages=["点出看似合理却暗藏风险的做法", "拆解为什么顺序反了会失主动权", "给出三步前置核对解法", "一句克制专业原则自然收口"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="calm_freeze", name="冷静急停阀", mechanism="在情绪最高点按暂停，切回理性拆局",
                                 triggers_or_phrases=["听到这儿我直接叫停了他", "先别急着往下走，咱们停一拍"]),
            StylePackRhythmValve(id="reverse_lens", name="对面视角切换阀", mechanism="一句换位让听众恍然大悟",
                                 triggers_or_phrases=["站到对面看一眼", "把位置换一下就全通了"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="scene_open", name="单人现场复述", purpose="自然带出脱敏真实场景",
                                    phrases=["前几天有位朋友问我", "上周复盘了个挺典型的案例", "我碰到过好几位这么想的人"]),
            StylePackTransitionSlot(slot_id="calm_stop", name="冷静急停纠偏", purpose="温和但笃定地按下暂停键",
                                    phrases=["听到这儿我直接叫停了", "没有冒犯的意思，但这一步很险", "先别急着按自己的直觉拍板"]),
            StylePackTransitionSlot(slot_id="lens_flip", name="换位拆穿本质", purpose="切到对面视角讲清规则",
                                    phrases=["站到对面看一眼", "把顺序调一下就不一样了", "真正卡住的其实不是价格"]),
            StylePackTransitionSlot(slot_id="takeaway_close", name="普适复盘收尾", purpose="落到普通人可复用的原则",
                                    phrases=["前期把规则核对透", "少一点想当然的假设", "把主动权留在自己手里"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="报价看着最低却超支？顺序搞反了",
                architecture_id="case_freeze_reversal",
                avoid_keywords=["装修", "报价"],
                body=(
                    "前几天有位朋友拿着一份低得惊人的打包报价急着问我，能不能趁月底优惠赶紧把合同签了？\n"
                    "听到这儿我直接叫停了他。没有冒犯的意思，但按这个顺序拍板，主动权一下就丢了。\n"
                    "很多人最大的误区，就是只盯最底下的总价数字，以为砍掉两万就是捡了便宜。\n"
                    "站到对面看一眼：人工和主材成本都明摆在那儿，总价硬压低两万，利润一定得从漏报项目里补回来。\n"
                    "后来我们把顺序调了一下，先不谈总价，让对方把材料型号、施工范围和增项上限逐条写死在附件里再比三家。\n"
                    "单子一摊平，原先看着最便宜的那家，算上隐形增项反而是总价最高的一家。\n"
                    "前期把规则核对透，少一点想当然的假设，把能控的变量先控住，比临门一脚赌运气稳得多。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="条件不差却总谈崩？错在第一步",
                architecture_id="calm_myth_diagnosis",
                avoid_keywords=["谈崩", "顺序"],
                body=(
                    "上周复盘了个挺典型的案例：一位朋友前期花了不少功夫准备方案，却在最后拍板前因为核心预期没对齐直接谈崩。\n"
                    "先别急着按自己的直觉拍板。把位置换一下就全通了：对方做决定前，先看核心底线能不能对得上，细节包装都是锦上添花。\n"
                    "如果前期没核对清楚对方的真实标准和红线，后面花再多精力打磨表面细节，也很难弥补方向偏差。\n"
                    "真正稳妥的节奏是倒推着走：先把核心底线和硬条件摊开对齐，再对照自身筹码选最契合的方案，最后再谈细节优惠。\n"
                    "把主动权留在自己手里，比盲目忙活省心太多。如果正好卡在决策顺序上，评论区聊聊或者私信问我都行。"
                ),
            ),
        ]
    else:
        hooks = [
            StylePackHook(id="data_contrast_open", name="反常识数据对照开场", psychology="数字反差制造认知好奇",
                          template="你以为【常规认知】？把真实账本摊开一看，差距比想象大得多。", adaptation_hint="切入费用、回报与周期反差数据"),
            StylePackHook(id="sandbox_question", name="生活场景提问切入", psychology="降低专业门槛",
                          template="把【复杂规则】换算成日常生活里的一笔账，你一听就懂。", adaptation_hint="用生活类比拆解复杂规则或回报"),
            StylePackHook(id="conclusion_ahead", name="结论前置破题", psychology="前3句给明确判断留住高意向人群",
                          template="【热点问题】别急着听风就是雨，一句话先看清真正划算还是吃亏。", adaptation_hint="直接亮明核心判断"),
        ]
        bridges = [
            StylePackBridge(id="one_line_frame", name="一句话定性承接", solves_flaw="避免背景铺垫过长",
                            logic="第3句直接定性核心机制，引出后续分层拆解。"),
            StylePackBridge(id="sandbox_enter", name="生活沙盘直接代入", solves_flaw="术语堆砌导致晦涩",
                            logic="用日常小生意或家庭账本先跑通逻辑，再回扣真实规则。"),
        ]
        architectures = [
            StylePackArchitecture(
                id="deep_layer_breakdown",
                name="剥洋葱逐层拆解",
                best_for="政策变化、行业规则、价格机制深度解读",
                preview_summary="抛反常现象 → 先看表面变化 → 拆隐性成本与运行机制 → 给出可执行判断。",
                stages=["抛出反常现象与核心判断", "拆解表面直接变化", "切入公开规则与真实利益链", "用贴近生活的场景验证", "落到听众立刻能用的判断法则"],
            ),
            StylePackArchitecture(
                id="model_plus_reality",
                name="理想账本加现实摩擦",
                best_for="大额消费回报、长期投入、补贴优惠测算",
                preview_summary="先算理想账 → 转折引入现实变量（维护/折旧/隐性成本）→ 给出实操底线。",
                stages=["先跑通最直观的理想账本", "转折指出容易漏算的现实摩擦", "逐项核对真实使用代价", "给不同需求人群的落地建议"],
            ),
            StylePackArchitecture(
                id="multi_path_compare",
                name="多路径横向对照",
                best_for="多方案对比、同预算不同选择、替代路线权衡",
                preview_summary="抛统领问题 → 拆3条路径对比门槛与回报 → 总结选型铁律。",
                stages=["抛出核心选型问题", "横向拆解三条路径的硬条件", "点明各自隐性代价", "收束到如何按自身场景匹配"],
            ),
        ]
        valves = [
            StylePackRhythmValve(id="breath_brake", name="复杂信息急刹车", mechanism="专业数据后用大白话安抚并给结论",
                                 triggers_or_phrases=["听个大概就行，咱直接看结论", "说白了落到你身上就一件事"]),
            StylePackRhythmValve(id="mid_rehook", name="中段悬念微钩子", mechanism="中段抛出第二层反差维持完播",
                                 triggers_or_phrases=["这事儿还没完", "更关键的还在后头"]),
        ]
        slots = [
            StylePackTransitionSlot(slot_id="plain_truth", name="直给大实话", purpose="拉近距离亮核心观点",
                                    phrases=["讲实在的", "说句大实话", "说白了"]),
            StylePackTransitionSlot(slot_id="detail_zoom", name="细节深挖", purpose="引出容易被忽略的条款",
                                    phrases=["有一点容易看漏", "再往下看一行", "这儿有个细节"]),
            StylePackTransitionSlot(slot_id="key_mark", name="划重点停顿", purpose="提醒听众记住关键信息",
                                    phrases=["这里要划重点", "最要紧的是这点", "这句话得留意"]),
            StylePackTransitionSlot(slot_id="audience_q", name="替观众发问", purpose="自然承接下一层逻辑",
                                    phrases=["你可能想问", "那问题来了", "听到这儿你会想"]),
            StylePackTransitionSlot(slot_id="concrete_calc", name="具象算账", purpose="用账本和例子落地",
                                    phrases=["咱们算笔账", "把账摊开看", "打个比方"]),
            StylePackTransitionSlot(slot_id="action_step", name="落地行动", purpose="自然过渡到结尾建议",
                                    phrases=["我的建议很简单", "先从这步来", "回去先看看"]),
        ]
        anchors = [
            StylePackGoldenAnchor(
                anchor_id="anchor_01",
                title="大额消费别只看标价，三项最易漏",
                architecture_id="model_plus_reality",
                avoid_keywords=["标价", "维护费"],
                body=(
                    "讲实在的，很多人做大额消费预算，光盯着商品明面上的那栏标价数字，算到最后往往超支一大截。\n"
                    "说白了，账面上的标价只是理想账本，真正拉开差距的，是后面悄悄加进来的隐性摩擦。\n"
                    "最要紧的是这点：买回来之后的日常耗材、保险维护和售后成本，不同产品几年下来能差出好几万。\n"
                    "再往下看一行，很多看似诱人的折扣套餐，往往把核心保修年限悄悄缩短，或者把必装配件拆出来单独收费。\n"
                    "你可能想问，那预算有限的普通家庭，是不是就只能将就凑合了？其实真不是。\n"
                    "咱们算笔账：把入手总价、三年持有成本和二手残值并排放到一张纸上看，很多时候换一个务实配置，总花费直接省下一大块，体验还不打折。\n"
                    "打个比方，同样是买日常高频用的大件，死盯华而不实的噱头款最容易当冤大头，挑核心部件过硬、售后省心的走量款，长期用下来反而最踏实。\n"
                    "我的建议很简单：掏钱之前，把标价、必选加项和三年维护账写在同一张表里对一遍，别只看海报数字拍板。\n"
                    "提前把账算在前面，比交完定金再后悔踏实得多。"
                ),
            ),
            StylePackGoldenAnchor(
                anchor_id="anchor_02",
                title="同样预算选方案，差距能有多大",
                architecture_id="deep_layer_breakdown",
                avoid_keywords=["预算", "方案"],
                body=(
                    "很多人挑服务或者买大件，只看牌子响不响，觉得花差不多的钱，拿到手的体验应该大差不差。说句大实话，这恰恰是最容易踩空的误区。\n"
                    "这里要划重点：同一个大类底下，不同细分产品面向的人群、用料标准和利润结构，完全是几套独立账本。\n"
                    "有一点容易看漏，大家扎堆冲的网红爆款，往往营销费用占了大头，真正花在核心品质上的比例反而不高；而同梯队里低调扎实的务实款，性价比高出很多。\n"
                    "那问题来了，普通人不懂行，怎么一眼筛出靠谱的那一档？把账摊开看，直接翻核心参数、保修细则和老用户用满一年后的真实吐槽。\n"
                    "打个比方，就像去馆子吃饭，门口排队最长的网红店未必最好吃，看后厨食材新不新鲜、回头客多不多，基本就不会踩大雷。\n"
                    "回去先看看你最在乎的那两个核心需求，别被一堆用不上的花哨卖点带偏节奏。\n"
                    "对这类方案挑选还有疑问的，评论区聊聊或者私信问我都行。"
                ),
            ),
        ]

    cadence_moves = [
        StylePackCadenceMove(id="move_1", name="短句砸重点", technique="核心结论压到 15 字以内单独成句",
                             example="说白了，先算总账再看标价。"),
        StylePackCadenceMove(id="move_2", name="自问自答提速", technique="用一句听众心里的疑问承接下一层证据",
                             example="你可能想问，那预算紧怎么办？"),
        StylePackCadenceMove(id="move_3", name="具体动作落点", technique="结尾不喊空话，给一个 5 分钟能做完的核对动作",
                             example="掏钱前先把保修和加项条款翻一遍。"),
    ]
    rewrite_pairs = [
        StylePackRewritePair(before="综上所述", after="说白了"),
        StylePackRewritePair(before="值得注意的是", after="有一点容易看漏"),
        StylePackRewritePair(before="核心竞争力", after="真本事硬不硬"),
        StylePackRewritePair(before="综合评估适配度", after="拿你的真实需求一条条对"),
        StylePackRewritePair(before="存在较大不确定性", after="变数不小，容易踩空"),
        StylePackRewritePair(before="优化资源配置", after="把钱和时间花在刀刃上"),
    ]
    endings = [
        StylePackEndingExample(topic_type="方案选型", decision_point="需求与方案不匹配",
                               ending_example="拿不准哪种方案适合自己的，可以在评论区聊聊，或者私信问我。"),
        StylePackEndingExample(topic_type="政策费用", decision_point="担心规则变化或隐性收费",
                               ending_example="对最新规则和费用细则还有疑问的，评论区留言或者私信问我都行。"),
        StylePackEndingExample(topic_type="避坑复盘", decision_point="担心信息差导致吃亏",
                               ending_example="还在纠结怎么避开这些坑的，欢迎评论区说说，或者私信聊聊。"),
    ]

    for anchor in anchors:
        anchor.title = _strip_forbidden_terms_in_text(anchor.title, forbidden_terms)
        anchor.body = _strip_forbidden_terms_in_text(anchor.body, forbidden_terms)

    patterns = StylePackPatterns(
        meta={
            "version": "1.1.0",
            "updated_at": _today_str(),
            "archetype": archetype,
            "description": f"基于 {len(selected)} 篇有效口播样本提炼的「{arch_label}」单人口播骨架与节奏规范。",
        },
        hooks=hooks,
        bridges=bridges,
        architectures=architectures,
        rhythm_valves=valves,
    )
    oral_bank = StylePackOralBank(
        meta={
            "version": "1.1.0",
            "updated_at": _today_str(),
            "description": f"{arch_label}单人口播衔接槽、节奏微动作与书面转口语改写库。",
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
        version="1.1.0",
        updated_at=_today_str(),
        anti_cliche_rules=[
            "严禁出现任何原博主姓名、IP 称谓或专属梗。",
            "严禁出现报幕词（第一层/第二层/首先/其次/综上所述）及多角色 [角色] 标签。",
            "严禁脱离我方真实业务底座编造案例或夸大保录承诺。",
        ],
        anchors=anchors,
        topic_specific_ending_examples=endings,
        ending_anti_copy_rule="严禁照抄示范结尾；纯自然流模式零私信零推销以观点金句收刀，轻钩子模式仅末尾 1 句自然带评论或私信互动。",
    )
    return StylePack(
        manifest=manifest,
        patterns=patterns,
        oral_bank=oral_bank,
        golden_anchors=golden_anchors,
    )


def _refine_draft_with_skill_llm(
    base_draft: StylePack,
    selected: list[tuple[CreatorSampleItem, str]],
    skill_docs: dict[str, str],
) -> StylePack:
    """100% 同源加载成熟 creator-disassembly Skill 规范，调用主力大模型执行深度单人口播精拆。"""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
    if not api_key:
        return base_draft
    try:
        from google import genai
        from google.genai import types
    except Exception:
        return base_draft

    # 优先使用主力写稿大脑（Gemini 4 Hydrogen），失败时自动降级到搜索模型
    primary_model = os.getenv("GEMINI_WRITER_MODEL") or os.getenv("GEMINI_MODEL") or "gemini-4-hydrogen"
    fallback_model = os.getenv("GEMINI_SEARCH_MODEL") or "gemini-3.5-flash"

    excerpts = "\n\n".join(
        f"【样本{i}｜点赞:{item.like_count}｜字数:{_clean_chars_count(text)}｜标题:{item.title or item.note_id}】\n{text[:1100]}"
        for i, (item, text) in enumerate(selected[:14], 1)
    )
    forbidden_str = "、".join(base_draft.manifest.forbidden_identity_terms)
    min_slots = 6 if base_draft.manifest.archetype == "solo_deep_knowledge" else 4

    skill_context = (
        "=== 成熟拆解 Skill 规范（SKILL.md）===\n" + skill_docs.get("skill_md", "")[:3500]
        + "\n\n=== 多原型分型尺子（archetypes.md）===\n" + skill_docs.get("archetypes_md", "")[:2600]
    )

    prompt = (
        f"{skill_context}\n\n"
        f"---\n"
        f"现在请严格按上述 Skill 规范，对以下 {len(selected[:14])} 篇高赞真实口播逐字稿做深度结构蒸馏。\n"
        f"硬约束：\n"
        f"1. 已命中原型：{base_draft.manifest.archetype}（{ARCHETYPE_LABELS[base_draft.manifest.archetype]}）；\n"
        f"2. 呈现形态严格锁定为 **单人口播提词器（solo_teleprompter）**，严禁生成任何 [学生]/[顾问] 等多角色台本标签；\n"
        f"3. 架构与口语骨架必须跨行业通用（industry_agnostic=true），不得把原博主领域专有词写进架构名或口语槽；\n"
        f"4. 严禁在输出中出现任何原博主防串台词：{forbidden_str}；严禁出现保录/包过/100%录取/加我微信等违规词；\n"
        f"5. 黄金示范稿（anchors）必须采用**跨行业通用的日常消费/决策/避坑场景**（严禁写死留学、选校、均分等单一行业，也严禁照搬原博主行业素材），严格符合字数边界 "
        f"{base_draft.manifest.length_policy.target_min_chars}–{base_draft.manifest.length_policy.target_max_chars} 字；"
        f"严禁把私信/留资推销写死进 architectures 骨架步骤里；2 篇 anchors 固定为 1 篇纯自然流无钩子结尾 + 1 篇自然流极轻 1 句互动收尾。\n\n"
        f"请仅输出一个合法 JSON 对象，结构如下：\n"
        f'{{"public_persona_label":"去名化商业人格名(4-8字，不含博主真名)",'
        f'"persona_axes":{{"sharpness":3,"warmth":3,"authority":4,"storytelling":4}},'
        f'"content_goals":["意图1","意图2","意图3"],'
        f'"notes":"1-2句大白话概括该博主最鲜明的表达特色与适用场景",'
        f'"extra_forbidden_terms":["仅填原博主专有名词：真实姓名/别称/专属品牌/节目名/提及的嘉宾或赞助品牌；严禁填普通通用词如打工/老板/话题/前夫/大学名"],'
        f'"hooks":[{{"id":"snake_id","name":"钩子名","psychology":"留存心理","template":"抽象句式模板","adaptation_hint":"业务切入指引"}}],'
        f'"bridges":[{{"id":"snake_id","name":"承接桥名","solves_flaw":"解决什么问题","logic":"推进逻辑"}}],'
        f'"architectures":[{{"id":"snake_id","name":"8-14字架构名","best_for":"适用选题","preview_summary":"1句话爽感概括","stages":["步骤1","步骤2","步骤3","步骤4"]}}],'
        f'"rhythm_valves":[{{"id":"snake_id","name":"节奏阀名","mechanism":"触发机制","triggers_or_phrases":["短语1","短语2"]}}],'
        f'"transition_slots":[{{"slot_id":"slot_1","name":"功能槽名","purpose":"说话意图","phrases":["短语1","短语2","短语3"]}}],'
        f'"cadence_moves":[{{"id":"move_1","name":"微动作名","technique":"怎么用","example":"跨行业通用的自然口播示例"}}],'
        f'"written_to_oral_pairs":[{{"before":"书面表达","after":"该风格口语表达"}}],'
        f'"anchors":[{{"anchor_id":"anchor_01","title":"19字内强钩子标题","architecture_id":"对应架构id","avoid_keywords":["词1","词2"],"body":"完整单人口播示范稿"}}],'
        f'"topic_specific_ending_examples":[{{"topic_type":"选题类型","decision_point":"听众卡点","ending_example":"仅1句自然流轻互动收尾（严禁硬广服务推销）"}}]}}\n'
        f"数量硬要求：hooks>=3，bridges>=2，architectures 3-5套，transition_slots>={min_slots}(每槽>=3词)，"
        f"cadence_moves>=3，written_to_oral_pairs>=6，anchors=2，topic_specific_ending_examples>=3。\n\n"
        f"真实高赞口播逐字稿样本：\n{excerpts}"
    )

    data: dict[str, Any] | None = None
    for model_name in dict.fromkeys([primary_model, fallback_model]):
        try:
            with genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=95000)) as client:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
                raw = (resp.text or "").strip()
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = parsed
                    break
        except Exception as exc:
            _LOG.warning("Skill 驱动拆解调用 %s 失败: %s", model_name, exc)

    if data is None:
        return base_draft

    updated = base_draft.model_copy(deep=True)
    extra_terms = [
        str(t).strip() for t in (data.get("extra_forbidden_terms") or [])
        if isinstance(t, str) and len(t.strip()) >= 2
    ]
    merged_forbidden = list(dict.fromkeys([*updated.manifest.forbidden_identity_terms, *extra_terms]))
    updated.manifest.forbidden_identity_terms = merged_forbidden
    updated.manifest.format_type = "solo_teleprompter"

    def clean(val: Any, max_len: int = 400) -> str:
        return _strip_forbidden_terms_in_text(str(val or "").strip(), merged_forbidden)[:max_len]

    pub_label = clean(data.get("public_persona_label"), 20)
    if pub_label:
        updated.manifest.public_persona_label = pub_label

    if isinstance(data.get("persona_axes"), dict):
        axes_raw = data["persona_axes"]
        try:
            updated.manifest.persona_axes = StylePackPersonaAxes(
                sharpness=max(1, min(5, int(axes_raw.get("sharpness", 3)))),
                warmth=max(1, min(5, int(axes_raw.get("warmth", 3)))),
                authority=max(1, min(5, int(axes_raw.get("authority", 4)))),
                storytelling=max(1, min(5, int(axes_raw.get("storytelling", 3)))),
            )
        except Exception:
            pass

    goals = [clean(g, 16) for g in (data.get("content_goals") or []) if clean(g, 16)]
    if goals:
        updated.manifest.content_goals = list(dict.fromkeys(goals))[:5]

    notes = clean(data.get("notes"), 240)
    if notes:
        updated.manifest.notes = notes

    # 解析 hooks / bridges / architectures / rhythm_valves
    parsed_hooks = [
        StylePackHook(
            id=re.sub(r"[^a-z0-9_]+", "_", str(r.get("id") or f"hook_{i}").lower()).strip("_") or f"hook_{i}",
            name=clean(r.get("name"), 28),
            psychology=clean(r.get("psychology"), 80),
            template=clean(r.get("template"), 120),
            adaptation_hint=clean(r.get("adaptation_hint"), 120),
        )
        for i, r in enumerate(data.get("hooks") or [], 1)
        if isinstance(r, dict) and clean(r.get("name"))
    ]
    if len(parsed_hooks) >= 3:
        updated.patterns.hooks = parsed_hooks[:6]

    parsed_bridges = [
        StylePackBridge(
            id=re.sub(r"[^a-z0-9_]+", "_", str(r.get("id") or f"bridge_{i}").lower()).strip("_") or f"bridge_{i}",
            name=clean(r.get("name"), 28),
            solves_flaw=clean(r.get("solves_flaw"), 80),
            logic=clean(r.get("logic"), 140),
        )
        for i, r in enumerate(data.get("bridges") or [], 1)
        if isinstance(r, dict) and clean(r.get("name"))
    ]
    if len(parsed_bridges) >= 2:
        updated.patterns.bridges = parsed_bridges[:5]

    parsed_archs: list[StylePackArchitecture] = []
    seen_arch_ids: set[str] = set()
    for i, r in enumerate(data.get("architectures") or [], 1):
        if not isinstance(r, dict):
            continue
        aid = re.sub(r"[^a-z0-9_]+", "_", str(r.get("id") or f"arch_{i}").lower()).strip("_") or f"arch_{i}"
        if aid in seen_arch_ids:
            aid = f"{aid}_{i}"
        name = clean(r.get("name"), 28)
        stages = [clean(s, 60) for s in (r.get("stages") or []) if clean(s, 60)]
        if name and len(stages) >= 3:
            seen_arch_ids.add(aid)
            parsed_archs.append(StylePackArchitecture(
                id=aid[:36],
                name=name,
                best_for=clean(r.get("best_for"), 100),
                preview_summary=clean(r.get("preview_summary"), 140),
                stages=stages[:6],
            ))
    if len(parsed_archs) >= 3:
        updated.patterns.architectures = parsed_archs[:5]

    parsed_valves = [
        StylePackRhythmValve(
            id=re.sub(r"[^a-z0-9_]+", "_", str(r.get("id") or f"valve_{i}").lower()).strip("_") or f"valve_{i}",
            name=clean(r.get("name"), 28),
            mechanism=clean(r.get("mechanism"), 120),
            triggers_or_phrases=[clean(p, 60) for p in (r.get("triggers_or_phrases") or []) if clean(p, 60)][:5],
        )
        for i, r in enumerate(data.get("rhythm_valves") or [], 1)
        if isinstance(r, dict) and clean(r.get("name"))
    ]
    if parsed_valves:
        updated.patterns.rhythm_valves = parsed_valves[:5]

    # 解析 oral_style_bank
    parsed_slots: list[StylePackTransitionSlot] = []
    for i, r in enumerate(data.get("transition_slots") or [], 1):
        if not isinstance(r, dict):
            continue
        phrases = [clean(p, 40) for p in (r.get("phrases") or []) if clean(p, 40)]
        if len(phrases) >= 3:
            parsed_slots.append(StylePackTransitionSlot(
                slot_id=re.sub(r"[^a-z0-9_]+", "_", str(r.get("slot_id") or f"slot_{i}").lower()).strip("_") or f"slot_{i}",
                name=clean(r.get("name") or f"口语槽{i}", 24),
                purpose=clean(r.get("purpose"), 80),
                phrases=list(dict.fromkeys(phrases))[:6],
            ))
    if len(parsed_slots) >= min_slots:
        updated.oral_bank.transition_slots = parsed_slots[:7]

    parsed_moves = [
        StylePackCadenceMove(
            id=re.sub(r"[^a-z0-9_]+", "_", str(r.get("id") or f"move_{i}").lower()).strip("_") or f"move_{i}",
            name=clean(r.get("name"), 28),
            technique=clean(r.get("technique"), 100),
            example=clean(r.get("example"), 120),
        )
        for i, r in enumerate(data.get("cadence_moves") or [], 1)
        if isinstance(r, dict) and clean(r.get("name"))
    ]
    if len(parsed_moves) >= 3:
        updated.oral_bank.cadence_moves = parsed_moves[:6]

    parsed_pairs = [
        StylePackRewritePair(before=clean(r.get("before"), 40), after=clean(r.get("after"), 60))
        for r in (data.get("written_to_oral_pairs") or [])
        if isinstance(r, dict) and clean(r.get("before")) and clean(r.get("after"))
    ]
    if len(parsed_pairs) >= 6:
        updated.oral_bank.written_to_oral_pairs = parsed_pairs[:12]

    # 解析 golden_anchors（严格对齐现有 architecture_id 并防止出现串台词）
    valid_arch_ids = [a.id for a in updated.patterns.architectures]
    parsed_anchors: list[StylePackGoldenAnchor] = []
    for i, r in enumerate(data.get("anchors") or [], 1):
        if not isinstance(r, dict):
            continue
        title = clean(r.get("title"), 30)
        body = clean(r.get("body"), 2000)
        aid = str(r.get("architecture_id") or "").strip()
        if aid not in valid_arch_ids:
            aid = valid_arch_ids[(i - 1) % len(valid_arch_ids)]
        if title and _clean_chars_count(body) >= 160:
            parsed_anchors.append(StylePackGoldenAnchor(
                anchor_id=f"anchor_{i:02d}",
                title=title[:updated.manifest.length_policy.max_title_chars],
                architecture_id=aid,
                avoid_keywords=[clean(k, 20) for k in (r.get("avoid_keywords") or []) if clean(k, 20)][:5],
                body=body,
            ))
    if len(parsed_anchors) >= 2:
        updated.golden_anchors.anchors = parsed_anchors[:3]
    else:
        for idx, anchor in enumerate(updated.golden_anchors.anchors):
            anchor.architecture_id = valid_arch_ids[idx % len(valid_arch_ids)]

    parsed_endings = [
        StylePackEndingExample(
            topic_type=clean(r.get("topic_type"), 24),
            decision_point=clean(r.get("decision_point"), 60),
            ending_example=clean(r.get("ending_example"), 160),
        )
        for r in (data.get("topic_specific_ending_examples") or [])
        if isinstance(r, dict) and clean(r.get("topic_type")) and clean(r.get("ending_example"))
    ]
    if len(parsed_endings) >= 3:
        updated.golden_anchors.topic_specific_ending_examples = parsed_endings[:5]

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


def render_architecture_handbook_markdown(pack: StylePack, checkup: DisassemblyCheckupReport | None = None) -> str:
    """生成人类可读、结构清晰且带 structure_only 隔离标记的 Markdown 架构拆解手册（用于存入个人/共享知识库）。"""
    m = pack.manifest
    axes = m.persona_axes
    lines = [
        "---",
        "isolation: structure_only",
        f"pack_id: {m.pack_id}",
        f"display_name: {m.display_name}",
        f"public_persona_label: {m.public_persona_label}",
        f"owner_key: {m.owner_key}",
        f"visibility: {m.visibility}",
        f"archetype: {m.archetype}",
        f"format_type: {m.format_type}",
        f"updated_at: {_now_iso()}",
        "---",
        "",
        f"# {m.display_name} — 口播架构拆解手册",
        "",
        f"> **隔离声明（structure_only）**：本手册仅沉淀可复用的单人口播叙事骨架、钩子公式与口语节奏，**严禁将原博主个人经历、原行业案例或专有梗作为我方事实引用**。",
        "",
        "## 一、博主画像与原型体检",
        f"- **去名化商业人格**：{m.public_persona_label or '通用口播顾问'}",
        f"- **命中原型**：{ARCHETYPE_LABELS.get(m.archetype, m.archetype)}（`{m.archetype}`）",
        f"- **出稿形态**：{FORMAT_LABELS.get(m.format_type, m.format_type)}（纯单人出镜提词器）",
        f"- **目标字数与断句**：建议 {m.length_policy.target_min_chars}–{m.length_policy.target_max_chars} 字（硬边界 {m.length_policy.min_chars}–{m.length_policy.max_chars} 字），单句 ≤ {m.length_policy.max_sentence_chars} 字，标题 ≤ {m.length_policy.max_title_chars} 字",
        f"- **商业 4 维气质坐标**：犀利度 {axes.sharpness}/5 · 亲和度 {axes.warmth}/5 · 专业权威 {axes.authority}/5 · 故事反转 {axes.storytelling}/5",
        f"- **适用商业意图**：{'、'.join(m.content_goals) or '通用口播'}",
        f"- **一句话总评**：{m.notes}",
        "",
    ]

    if checkup and checkup.selected_samples:
        lines.extend([
            f"### 本次读取的高赞有效样本（精选 {checkup.sample_selected} / 总计 {checkup.sample_total} 条，篇幅中位数 {checkup.median_chars} 字）",
            "| # | 作品标题 | 点赞数 | 转写字数 |",
            "| --- | --- | ---: | ---: |",
        ])
        for idx, s in enumerate(checkup.selected_samples[:15], 1):
            safe_title = s.title.replace("|", "｜")
            lines.append(f"| {idx} | {safe_title} | {s.like_count} | {s.char_count} |")
        lines.append("")

    lines.append("## 二、核心主干叙事架构（可直接切换出稿）")
    for idx, arch in enumerate(pack.patterns.architectures, 1):
        lines.extend([
            f"### {idx}. {arch.name}（`{arch.id}`）",
            f"- **适用选题**：{arch.best_for or '通用选题'}",
            f"- **节奏爽感**：{arch.preview_summary or '—'}",
            f"- **推进流程图**：{' → '.join(arch.stages)}",
            "",
        ])

    lines.append("## 三、前 3 秒开头钩子公式与承接桥")
    for hook in pack.patterns.hooks:
        lines.append(f"- **【钩子】{hook.name}**：`{hook.template}`（原理：{hook.psychology}；切入：{hook.adaptation_hint}）")
    for bridge in pack.patterns.bridges:
        lines.append(f"- **【承接桥】{bridge.name}**：{bridge.logic}（解决：{bridge.solves_flaw}）")
    lines.append("")

    lines.append("## 四、分槽口语词库与书面转口语对照")
    for slot in pack.oral_bank.transition_slots:
        lines.append(f"- **{slot.name}**（{slot.purpose}）：`{'` / `'.join(slot.phrases)}`")
    lines.append("")
    lines.extend(["| 生硬书面表达 | 本风格自然口语 |", "| --- | --- |"])
    for pair in pack.oral_bank.written_to_oral_pairs:
        lines.append(f"| {pair.before} | {pair.after} |")
    lines.append("")

    lines.extend([
        "## 五、防串台禁词表与合规剥离清单",
        f"- **强制拉黑原博主身份词/专属梗（出稿命中即一票否决）**：`{'`、`'.join(m.forbidden_identity_terms)}`",
        f"- **已剥离的高危违规/承诺模式**：{'；'.join(m.stripped_risk_patterns) or '无'}",
        "",
        "## 六、黄金单人口播示范稿（100% 归属我方业务底座）",
    ])
    for anchor in pack.golden_anchors.anchors:
        lines.extend([
            f"### 《{anchor.title}》（对应架构：`{anchor.architecture_id}`）",
            "",
            anchor.body,
            "",
        ])

    return "\n".join(lines).strip() + "\n"


def write_style_pack_to_dir(pack: StylePack, packs_dir: Path, *, overwrite: bool = False) -> Path:
    """将校验通过的标准 4 件套风格包原子落盘至 style_packs/<pack_id>/。"""
    pack_dir = packs_dir / pack.pack_id
    if pack_dir.exists() and not overwrite:
        raise ValueError(f"风格包 ID「{pack.pack_id}」已存在，请更换 pack_id 或勾选覆盖更新")
    if pack.pack_id == DEFAULT_STYLE_PACK_ID and not overwrite:
        raise ValueError("默认基准风格包 xiaolin 受保护，不可直接覆盖")

    tmp_dir = packs_dir / f".{uuid4().hex[:16]}.tmp"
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
    """博主拆解工坊异步编排器：SocialDataX 采集 + FunASR 单队列 + Skill 同源精拆 + 双写知识库。"""

    def __init__(
        self,
        *,
        registry: StylePackRegistry,
        jobs_path: Path | None = None,
        creator_kb_dir: Path | None = None,
        asr_service: FunASRQueueService | None = None,
        collector_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.registry = registry
        self.jobs_path = jobs_path or DEFAULT_DISASSEMBLY_JOBS_PATH
        self.creator_kb_dir = creator_kb_dir or DEFAULT_CREATOR_KB_DIR
        self.asr_service = asr_service or FunASRQueueService()
        self._collector_factory = collector_factory
        self._lock = RLock()
        # 拆解编排层允许 4 路并发（采集 + LLM 精拆互不阻塞），底层本地 GPU 转写仍由 FunASRQueueService 单队列串行保护
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="disassembly-pipeline"
        )
        self._jobs: dict[str, DisassemblyJobRecord] = {}
        self._load_persisted()

    def _job_asr(self, job_id: str):
        from app.workspace import digest

        job = self.get_job(job_id)
        if job is None:
            raise ValueError("拆解任务已取消")
        return FunASRQueueService(self.asr_service.cache_dir / digest(job.owner_key))

    def _get_collector(self, job_id: str) -> Any:
        if self._collector_factory is not None:
            return self._collector_factory()
        from app.socialdatax_collector import SocialDataXCreatorCollector

        cache_dir = self._job_asr(job_id).cache_dir
        return SocialDataXCreatorCollector(cache_dir=cache_dir / "details", asr_cache_dir=cache_dir)

    def _load_persisted(self) -> None:
        if not self.jobs_path.is_file():
            return
        try:
            raw = json.loads(self.jobs_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    job = DisassemblyJobRecord.model_validate(item)
                    if job.status in ("queued", "collecting", "transcribing", "diagnosing", "extracting"):
                        job.status = "error"
                        job.stage = "任务因服务重启中断，请重新发起"
                        job.error = "服务重启导致进行中的拆解任务中断"
                    self._jobs[job.job_id] = job
        except Exception as exc:
            _LOG.warning("加载拆解工坊历史任务失败: %s", exc)

    def _persist_locked(self) -> None:
        self.jobs_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        payload = json.dumps([j.model_dump(mode="json") for j in ordered], ensure_ascii=False, indent=2)
        tmp = self.jobs_path.with_name(f".{self.jobs_path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.jobs_path)
                return
            except PermissionError:
                if attempt == 4:
                    tmp.unlink(missing_ok=True)
                    raise
                time.sleep(0.05 * (attempt + 1))

    def import_legacy(self, job: DisassemblyJobRecord):
        with self._lock:
            previous = self._jobs.get(job.job_id)
            if previous and previous != job:
                raise ValueError("拆解记录已存在，未覆盖")
            if not previous:
                self._jobs[job.job_id] = job
                try:
                    self._persist_locked()
                except Exception:
                    self._jobs.pop(job.job_id, None)
                    raise

    def list_jobs(self, *, operator_key: str | None = None, is_admin: bool = True) -> list[DisassemblyJobRecord]:
        with self._lock:
            all_jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        if is_admin or not operator_key:
            return all_jobs
        op = operator_key.strip()
        return [j for j in all_jobs if j.owner_key == op]

    def get_job(self, job_id: str, *, operator_key: str | None = None, is_admin: bool = True) -> DisassemblyJobRecord | None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return None
        if not is_admin and operator_key and job.owner_key != operator_key.strip():
            return None
        return job

    def delete_job(self, job_id: str, *, operator_key: str | None = None, is_admin: bool = True) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if not is_admin and operator_key and job.owner_key != operator_key.strip():
                raise PermissionError("只能删除自己发起的拆解记录")
            self._jobs.pop(job_id, None)
            self._persist_locked()
            return True

    def start_url_job(
        self,
        *,
        profile_url: str,
        limit: int = 20,
        sort_by: Literal["likes", "engagement"] = "likes",
        creator_nickname: str = "",
        created_by: str = "",
        owner_key: str = "default",
        visibility: Literal["personal", "shared"] = "personal",
        mode: str = "live",
        on_done: Callable[[DisassemblyJobRecord], None] | None = None,
    ) -> DisassemblyJobRecord:
        from app.socialdatax_collector import extract_profile_url_and_platform

        clean_url, platform = extract_profile_url_and_platform(profile_url)
        capped_limit = max(1, min(100, int(limit or 20)))
        job = DisassemblyJobRecord(
            created_by=created_by,
            owner_key=owner_key or "default",
            visibility=visibility,
            source_adapter="socialdatax",
            mode_used=mode,
            status="collecting",
            stage=f"准备通过 SocialDataX 按点赞降序读取前 {capped_limit} 条{('小红书' if platform == 'xiaohongshu' else '抖音')}作品",
            progress_percent=6,
            creator_nickname=creator_nickname.strip() or ("小红书博主" if platform == "xiaohongshu" else "抖音博主"),
            profile_url=clean_url,
            requested_limit=capped_limit,
            sort_by=sort_by,
            preferred_format_type="solo_teleprompter",
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._persist_locked()

        self._pool.submit(
            self._run_url_then_pipeline,
            job.job_id,
            clean_url,
            capped_limit,
            sort_by,
            creator_nickname.strip(),
            mode,
            on_done,
        )
        return job

    def _update_job(self, job_id: str, **patch: Any) -> DisassemblyJobRecord:
        with self._lock:
            job = self._jobs[job_id]
            for k, v in patch.items():
                setattr(job, k, v)
            job.updated_at = _now_iso()
            self._persist_locked()
            return job.model_copy(deep=True)

    def _run_url_then_pipeline(
        self,
        job_id: str,
        profile_url: str,
        limit: int,
        sort_by: Literal["likes", "engagement"],
        creator_nickname_override: str,
        mode: str,
        on_done: Callable[[DisassemblyJobRecord], None] | None,
    ) -> None:
        try:
            collector = self._get_collector(job_id)

            def on_collect_stage(stage_text: str) -> None:
                self._update_job(job_id, status="collecting", stage=stage_text, progress_percent=16)

            bundle, collection_meta = collector.collect_creator(
                profile_url,
                limit=limit,
                sort_by=sort_by,
                creator_nickname_override=creator_nickname_override,
                progress_callback=on_collect_stage,
            )
            self._update_job(
                job_id,
                creator_nickname=bundle.creator.nickname,
                profile_url=bundle.creator.profile_url or profile_url,
                status="transcribing",
                stage=f"已按点赞抓取 {len(bundle.samples)} 条高赞视频，准备进入 FunASR 转写与缓存比对",
                progress_percent=28,
            )
            self._run_pipeline(job_id, bundle, mode, collection_meta, on_done)
        except Exception as exc:
            _LOG.exception("链接采集拆解任务 %s 失败", job_id)
            final_job = self._update_job(job_id, status="error", stage="主页采集失败", error=str(exc))
            if on_done:
                on_done(final_job)

    def _run_pipeline(
        self,
        job_id: str,
        bundle: CreatorSampleBundle,
        mode: str,
        collection_meta: dict[str, Any],
        on_done: Callable[[DisassemblyJobRecord], None] | None,
    ) -> None:
        try:
            transcribed_count = 0
            cache_hits = 0
            asr_errors: list[str] = []
            video_need_asr = [
                s for s in bundle.samples
                if s.note_type == "video" and not (s.transcript or "").strip() and (s.local_media_path or s.video_url)
            ]
            if video_need_asr:
                self._update_job(
                    job_id,
                    status="transcribing",
                    stage=f"本机 RTX 3080 FunASR 单队列加载并转写中（0/{len(video_need_asr)}）",
                    progress_percent=32,
                )

                def on_asr_progress(done_cnt: int, total_cnt: int, hits_cnt: int) -> None:
                    pct = 32 + int(28 * done_cnt / max(1, total_cnt))
                    self._update_job(
                        job_id,
                        status="transcribing",
                        stage=f"本机 RTX 3080 FunASR 单队列转写中（{done_cnt}/{total_cnt}，缓存命中 {hits_cnt}）",
                        progress_percent=pct,
                    )

                transcribed_count, cache_hits, asr_errors = self._job_asr(job_id).transcribe_batch(
                    video_need_asr,
                    diarize=False,
                    progress_callback=on_asr_progress,
                )

            self._update_job(
                job_id,
                status="diagnosing",
                stage="正在加载成熟 Skill 规范，执行样本清洗去重、原型诊断与违规词扫描",
                progress_percent=64,
            )
            job_snapshot = self.get_job(job_id)
            sort_by = job_snapshot.sort_by if job_snapshot else "likes"
            selected, filtered = _clean_and_dedup_samples(bundle.samples, sort_by=sort_by)
            if not selected:
                reason_hint = f"（转写异常：{asr_errors[0]}）" if asr_errors else ""
                raise ValueError(f"清洗过滤后没有剩余有效口播逐字稿样本（视频缺失逐字稿或篇幅过短）{reason_hint}")

            archetype, fmt, scores, reasons, stats = _diagnose_archetype(selected)
            risks, forbidden_terms = _extract_risk_and_identity(bundle.creator, selected)
            skill_docs = load_skill_methodology_files()

            self._update_job(
                job_id,
                status="extracting",
                stage="正在按成熟 creator-disassembly Skill 执行四维精拆（单人口播提词器）",
                progress_percent=78,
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
                owner_key=job_snapshot.owner_key if job_snapshot else "default",
                visibility=job_snapshot.visibility if job_snapshot else "personal",
            )
            if mode == "live":
                draft = _refine_draft_with_skill_llm(draft, selected, skill_docs)

            val_errors, val_warnings = validate_style_pack_model(draft)
            classified_selected = [
                (item, text, classify_sample_traffic_type(text)[0])
                for item, text in selected
            ]
            pure_cnt = sum(1 for _, _, t in classified_selected if t == "organic_pure")
            soft_cnt = sum(1 for _, _, t in classified_selected if t == "organic_soft_hook")
            ad_filtered_cnt = sum(1 for f in filtered if "第3类·纯信息流/广告" in f.reason)
            traffic_breakdown = {
                "organic_pure": pure_cnt,
                "organic_soft_hook": soft_cnt,
                "paid_ad_filtered": ad_filtered_cnt,
            }
            reasons.append(
                f"样本三分类统计：第1类纯自然流（无钩子）{pure_cnt} 篇、第2类自然流（轻互动钩子）{soft_cnt} 篇、"
                f"已自动隔离第3类纯信息流/广告 {ad_filtered_cnt} 篇。"
            )
            checkup = DisassemblyCheckupReport(
                creator_nickname=bundle.creator.nickname,
                platform=bundle.creator.platform,
                skill_source_loaded=bool(skill_docs.get("skill_md")),
                sample_total=len(bundle.samples),
                sample_selected=len(selected),
                sample_filtered_out=len(filtered),
                transcribed_count=transcribed_count,
                asr_cache_hits=cache_hits,
                collection_meta=collection_meta,
                traffic_type_breakdown=traffic_breakdown,
                selected_samples=[
                    SelectedSampleSummary(
                        note_id=item.note_id,
                        title=item.title or item.note_id,
                        like_count=item.like_count,
                        collect_count=item.collect_count,
                        char_count=_clean_chars_count(text),
                        note_url=item.note_url,
                        traffic_type="organic_soft_hook" if t == "organic_soft_hook" else "organic_pure",
                    )
                    for item, text, t in classified_selected
                ],
                filtered_samples=filtered,
                median_chars=stats["median_chars"],
                p25_chars=stats["p25_chars"],
                p75_chars=stats["p75_chars"],
                avg_sentence_chars=stats["avg_sentence_chars"],
                recommended_archetype=archetype,
                recommended_archetype_label=ARCHETYPE_LABELS[archetype],
                recommended_format_type="solo_teleprompter",
                recommended_format_label=FORMAT_LABELS["solo_teleprompter"],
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
                stage="架构拆解完成，请确认核心结构后保存到「我的知识库」",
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

    def _write_handbook_file(self, pack: StylePack, checkup: DisassemblyCheckupReport | None) -> str:
        m = pack.manifest
        bucket = "团队共享" if m.visibility == "shared" else f"个人_{_safe_owner_slug(m.owner_key)}"
        safe_name = re.sub(r'[<>:"/\\|?*]+', "_", m.display_name.split("｜")[0].strip() or m.pack_id)[:32]
        rel_path = f"{bucket}/{m.pack_id}_{safe_name}_架构拆解手册.md"
        target = self.creator_kb_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        markdown = render_architecture_handbook_markdown(pack, checkup)
        target.write_text(markdown, encoding="utf-8")
        return rel_path

    def publish_job(
        self,
        job_id: str,
        overrides: PublishStylePackOverrides,
        *,
        operator_key: str = "default",
        is_admin: bool = True,
    ) -> tuple[DisassemblyJobRecord, StylePack]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"找不到拆解任务：{job_id}")
            if not is_admin and job.owner_key != operator_key.strip():
                raise PermissionError("只能确认保存自己发起的拆解任务")
            if job.draft_pack is None:
                raise ValueError("该拆解任务尚未生成可保存的架构草案")
            pack = job.draft_pack.model_copy(deep=True)
            checkup_copy = job.checkup.model_copy(deep=True) if job.checkup else None

        # 归属与可见范围严格控制：普通成员固定个人空间，管理员可设为全团队共享
        resolved_visibility: Literal["personal", "shared"] = "personal"
        if is_admin and overrides.visibility == "shared":
            resolved_visibility = "shared"
        elif is_admin and overrides.visibility is None and job.visibility == "shared":
            resolved_visibility = "shared"
        pack.manifest.visibility = resolved_visibility
        pack.manifest.owner_key = job.owner_key or operator_key.strip()
        pack.manifest.format_type = "solo_teleprompter"
        pack.manifest.industry_agnostic = True

        if overrides.pack_id is not None and overrides.pack_id.strip():
            pack.manifest.pack_id = overrides.pack_id.strip().lower()
        if overrides.display_name is not None and overrides.display_name.strip():
            pack.manifest.display_name = overrides.display_name.strip()
        if overrides.public_persona_label is not None and overrides.public_persona_label.strip():
            pack.manifest.public_persona_label = overrides.public_persona_label.strip()
        if overrides.archetype is not None:
            pack.manifest.archetype = overrides.archetype
        if overrides.notes is not None:
            pack.manifest.notes = overrides.notes.strip()
        if overrides.content_goals is not None:
            pack.manifest.content_goals = [g.strip() for g in overrides.content_goals if g.strip()][:5]
        if overrides.length_policy is not None:
            pack.manifest.length_policy = overrides.length_policy
        if overrides.forbidden_identity_terms is not None:
            cleaned_terms = list(dict.fromkeys(t.strip() for t in overrides.forbidden_identity_terms if t.strip()))
            pack.manifest.forbidden_identity_terms = cleaned_terms
        if overrides.selected_architecture_ids:
            selected_set = set(overrides.selected_architecture_ids)
            kept_archs = [a for a in pack.patterns.architectures if a.id in selected_set]
            if len(kept_archs) < 3:
                raise ValueError("至少需要保留 3 套主干叙事架构才能保存")
            pack.patterns.architectures = kept_archs
            for idx, anchor in enumerate(pack.golden_anchors.anchors):
                if anchor.architecture_id not in selected_set:
                    anchor.architecture_id = kept_archs[idx % len(kept_archs)].id

        # 权限检查：若非管理员尝试覆盖他人或共享风格包则阻止
        existing = self.registry.find_pack(pack.manifest.pack_id)
        if self.registry.include_public:
            from app.style_packs import PUBLIC_PACKS
            if pack.manifest.pack_id in PUBLIC_PACKS:
                raise PermissionError("不能覆盖公共模板")
        if existing is not None and (not is_admin or existing.manifest.owner_key != operator_key):
            if existing.manifest.visibility == "shared" or existing.manifest.owner_key != pack.manifest.owner_key:
                raise PermissionError(f"风格包 ID「{pack.manifest.pack_id}」已被占用，请更换一个新的 ID")

        forbidden = pack.manifest.forbidden_identity_terms
        for anchor in pack.golden_anchors.anchors:
            anchor.title = _strip_forbidden_terms_in_text(anchor.title, forbidden)
            anchor.body = _strip_forbidden_terms_in_text(anchor.body, forbidden)
        for slot in pack.oral_bank.transition_slots:
            slot.phrases = [p for p in (_strip_forbidden_terms_in_text(x, forbidden).strip() for x in slot.phrases) if p]

        errors, warnings = validate_style_pack_model(pack)
        if errors:
            raise ValueError("风格包校验未通过：" + "；".join(errors))

        # 双写落地：① 写入可读 Markdown 架构手册到知识库目录；② 写入 4 件套风格包热加载
        handbook_rel = self._write_handbook_file(pack, checkup_copy)
        pack.manifest.kb_doc_relative_path = handbook_rel
        write_style_pack_to_dir(pack, self.registry.packs_dir, overwrite=overrides.overwrite)
        loaded = self.registry.get_pack(pack.pack_id, fallback_default=False)

        with self._lock:
            job = self._jobs[job_id]
            job.draft_pack = loaded
            job.visibility = resolved_visibility
            if job.checkup is not None:
                job.checkup.validation_errors = errors
                job.checkup.validation_warnings = warnings
            job.status = "published"
            scope_zh = "全团队共享知识库" if resolved_visibility == "shared" else "我的个人知识库"
            job.stage = f"已双写保存至{scope_zh}与创作中心（{loaded.display_name}）"
            job.published_pack_id = loaded.pack_id
            job.published_handbook_path = handbook_rel
            job.published_at = _now_iso()
            job.updated_at = _now_iso()
            self._persist_locked()
            return job.model_copy(deep=True), loaded

    def list_handbooks(self, *, operator_key: str = "default", is_admin: bool = True) -> list[CreatorHandbookSummary]:
        packs = self.registry.list_packs(operator_key=operator_key, is_admin=is_admin)
        items: list[CreatorHandbookSummary] = []
        for pack in packs:
            rel = pack.manifest.kb_doc_relative_path
            if not rel:
                continue
            full_path = self.creator_kb_dir / rel
            if not full_path.is_file():
                continue
            stat = full_path.stat()
            items.append(CreatorHandbookSummary(
                pack_id=pack.pack_id,
                display_name=pack.display_name,
                public_persona_label=pack.manifest.public_persona_label,
                archetype_label=ARCHETYPE_LABELS.get(pack.manifest.archetype, pack.manifest.archetype),
                owner_key=pack.manifest.owner_key,
                visibility=pack.manifest.visibility,
                relative_path=rel,
                updated_at=datetime.fromtimestamp(stat.st_mtime, tz=_BEIJING_TZ).isoformat(),
                size_bytes=stat.st_size,
            ))
        items.sort(key=lambda x: x.updated_at, reverse=True)
        return items

    def read_handbook(self, pack_id: str, *, operator_key: str = "default", is_admin: bool = True) -> dict[str, Any]:
        pack = self.registry.find_pack(pack_id)
        if pack is None:
            raise KeyError(f"找不到风格包：{pack_id}")
        if not is_admin and pack.manifest.visibility != "shared" and pack.manifest.owner_key != operator_key.strip():
            raise PermissionError("无权查看其他成员的个人架构手册")
        rel = pack.manifest.kb_doc_relative_path
        if rel and (self.creator_kb_dir / rel).is_file():
            content = (self.creator_kb_dir / rel).read_text(encoding="utf-8")
        else:
            content = render_architecture_handbook_markdown(pack, None)
        return {
            "pack_id": pack.pack_id,
            "display_name": pack.display_name,
            "public_persona_label": pack.manifest.public_persona_label,
            "visibility": pack.manifest.visibility,
            "owner_key": pack.manifest.owner_key,
            "relative_path": rel or f"{pack.pack_id}_架构拆解手册.md",
            "markdown": content,
        }

    def delete_style_pack(self, pack_id: str, *, operator_key: str = "default", is_admin: bool = True) -> bool:
        cleaned = (pack_id or "").strip()
        if not cleaned:
            raise ValueError("pack_id 不能为空")
        if cleaned == DEFAULT_STYLE_PACK_ID:
            raise ValueError("默认基准风格包 xiaolin 受保护，不可删除")
        pack = self.registry.find_pack(cleaned)
        if pack is None:
            return False
        if not is_admin:
            if pack.manifest.visibility == "shared" or pack.manifest.owner_key != operator_key.strip():
                raise PermissionError("普通成员仅可删除自己个人空间的风格包")
        # 清理关联的知识库架构手册
        rel = pack.manifest.kb_doc_relative_path
        if rel:
            handbook_path = self.creator_kb_dir / rel
            if handbook_path.is_file():
                handbook_path.unlink(missing_ok=True)
        target = self.registry.packs_dir / cleaned
        if not target.is_dir():
            return False
        shutil.rmtree(target)
        self.registry.list_packs()
        return True
