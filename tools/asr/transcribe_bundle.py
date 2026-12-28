"""本机 RTX 3080 FunASR 语音转写与 note_id 全局缓存工具。

核心特性：
1. FFmpeg 统一抽 16kHz 单声道 WAV，兼容 mp4/m4a/mp3/wav/flv/webm 等音视频格式；
2. 优先使用本机 CUDA GPU (RTX 3080) 运行开源 FunASR (paraformer-zh + fsmn-vad + ct-punc)，
   开启 --diarize 时自动挂载 cam++ 说话人分离（适配多人对话台本原型）；
3. 所有转写结果按 note_id 写入 code-dev/.local_data/asr_cache/<note_id>.json 永久缓存，
   同一条视频二次命中毫秒返回，零重复算力消耗。

用法示例：
  # 1) 自检 RTX 3080 CUDA + FFmpeg + FunASR 模型加载与缓存命中
  python transcribe_bundle.py --self-test

  # 2) 对 CreatorSampleBundle JSON 中缺失逐字稿的视频批量转写并回填
  python transcribe_bundle.py --bundle bundle.json --output bundle_transcribed.json [--diarize]

  # 3) 对本地单个音视频或目录批量转写并输出标准 CreatorSampleBundle JSON
  python transcribe_bundle.py --media ./videos --output bundle_transcribed.json [--diarize]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = REPO_ROOT / ".local_data" / "asr_cache"
MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".flv", ".webm", ".mp3", ".m4a", ".wav", ".aac", ".ogg"}


def _safe_cache_key(raw_key: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_key.strip())
    if not cleaned:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:24]
    return cleaned[:96]


def _file_sha256_short(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if not found:
        raise RuntimeError("未找到 ffmpeg，请确认 FFmpeg 已安装并加入 PATH。")
    return found


def _extract_wav_16k(media_path: Path, wav_path: Path) -> None:
    ffmpeg = _find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(media_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not wav_path.is_file():
        raise RuntimeError(f"FFmpeg 音频提取失败 ({media_path.name}): {proc.stderr[-400:]}")


def _download_video(url: str, dst_path: Path, timeout_s: int = 120) -> None:
    import httpx

    lower_url = url.lower()
    referer = (
        "https://www.douyin.com/"
        if any(host in lower_url for host in ("douyin", "snssdk", "zjcdn", "byte", "amemv"))
        else "https://www.xiaohongshu.com/"
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": referer,
    }
    with httpx.Client(follow_redirects=True, timeout=timeout_s, headers=headers) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with dst_path.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    f.write(chunk)


def _detect_device(requested: str = "auto") -> str:
    import torch

    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda:0"
    return "cpu"


class FunASRRunner:
    """延迟加载并复用 FunASR 模型实例，避免多条视频重复初始化显存。"""

    def __init__(self, device: str = "auto", diarize: bool = False):
        self.device = _detect_device(device)
        self.diarize = diarize
        self._model = None

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model
        from funasr import AutoModel

        kwargs: dict[str, Any] = {
            "model": "paraformer-zh",
            "vad_model": "fsmn-vad",
            "punc_model": "ct-punc",
            "device": self.device,
            "disable_update": True,
        }
        if self.diarize:
            kwargs["spk_model"] = "cam++"
        print(f"[FunASR] 正在加载模型 (device={self.device}, diarize={self.diarize})...", flush=True)
        t0 = time.perf_counter()
        self._model = AutoModel(**kwargs)
        print(f"[FunASR] 模型加载完成，耗时 {time.perf_counter() - t0:.1f}s", flush=True)
        return self._model

    def transcribe_wav(self, wav_path: Path) -> tuple[str, list[dict[str, Any]]]:
        model = self._ensure_loaded()
        res = model.generate(input=str(wav_path), batch_size_s=300)
        if not res:
            return "", []
        item = res[0] if isinstance(res, list) else res
        full_text = str(item.get("text") or "").strip()
        segments: list[dict[str, Any]] = []
        sentence_info = item.get("sentence_info")
        if isinstance(sentence_info, list):
            for seg in sentence_info:
                if not isinstance(seg, dict):
                    continue
                seg_text = str(seg.get("text") or "").strip()
                if not seg_text:
                    continue
                spk_raw = seg.get("spk")
                speaker = f"spk{spk_raw}" if spk_raw is not None else "spk0"
                segments.append(
                    {
                        "speaker": speaker,
                        "start_ms": int(seg.get("start") or 0),
                        "end_ms": int(seg.get("end") or 0),
                        "text": seg_text,
                    }
                )
        return full_text, segments


def _load_cache(cache_dir: Path, note_id: str, require_diarize: bool) -> dict[str, Any] | None:
    cache_file = cache_dir / f"{_safe_cache_key(note_id)}.json"
    if not cache_file.is_file():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or "transcript" not in data:
        return None
    if require_diarize and not data.get("diarized"):
        return None
    return data


def _save_cache(cache_dir: Path, note_id: str, payload: dict[str, Any]) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{_safe_cache_key(note_id)}.json"
    cache_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache_file


def transcribe_one(
    *,
    note_id: str,
    local_media_path: Path | None,
    video_url: str | None,
    runner: FunASRRunner,
    cache_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    if not force:
        cached = _load_cache(cache_dir, note_id, require_diarize=runner.diarize)
        if cached is not None:
            cached["cache_hit"] = True
            return cached

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="asr_work_") as tmp:
        tmp_dir = Path(tmp)
        media_file = local_media_path
        if media_file is None or not media_file.is_file():
            if not video_url:
                raise ValueError(f"样本 {note_id} 既无有效 local_media_path 也无 video_url")
            media_file = tmp_dir / "source_video.mp4"
            _download_video(video_url, media_file)

        wav_file = tmp_dir / "audio_16k.wav"
        _extract_wav_16k(media_file, wav_file)
        transcript, segments = runner.transcribe_wav(wav_file)

    elapsed = round(time.perf_counter() - t0, 2)
    payload = {
        "note_id": note_id,
        "transcript": transcript,
        "speaker_segments": segments,
        "diarized": runner.diarize,
        "device": runner.device,
        "model": "paraformer-zh+fsmn-vad+ct-punc" + ("+cam++" if runner.diarize else ""),
        "elapsed_sec": elapsed,
        "cached_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_cache(cache_dir, note_id, payload)
    payload["cache_hit"] = False
    return payload


def process_bundle(
    bundle_path: Path,
    output_path: Path,
    runner: FunASRRunner,
    cache_dir: Path,
    force: bool = False,
) -> None:
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    samples = bundle.get("samples")
    if not isinstance(samples, list):
        raise ValueError("输入 JSON 缺少 samples 数组")

    hit_count = 0
    run_count = 0
    skip_count = 0
    for idx, sample in enumerate(samples):
        if not isinstance(sample, dict):
            continue
        if sample.get("note_type") != "video":
            skip_count += 1
            continue
        existing = str(sample.get("transcript") or "").strip()
        if existing and not force and (not runner.diarize or sample.get("speaker_segments")):
            skip_count += 1
            continue

        note_id = str(sample.get("note_id") or f"video_{idx:03d}")
        local_raw = sample.get("local_media_path")
        local_path = Path(local_raw) if isinstance(local_raw, str) and local_raw.strip() else None
        video_url = sample.get("video_url") if isinstance(sample.get("video_url"), str) else None

        try:
            result = transcribe_one(
                note_id=note_id,
                local_media_path=local_path,
                video_url=video_url,
                runner=runner,
                cache_dir=cache_dir,
                force=force,
            )
        except Exception as exc:
            sample["asr_error"] = str(exc)
            print(f"  [FAIL ] {note_id}: {exc}", flush=True)
            continue
        sample["transcript"] = result["transcript"]
        if result.get("speaker_segments"):
            sample["speaker_segments"] = result["speaker_segments"]
        if result["cache_hit"]:
            hit_count += 1
            print(f"  [CACHE] {note_id} ({len(result['transcript'])} 字)", flush=True)
        else:
            run_count += 1
            print(
                f"  [ASR  ] {note_id} -> {len(result['transcript'])} 字 ({result['elapsed_sec']}s)",
                flush=True,
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成回填: 新转写 {run_count} 条, 命中缓存 {hit_count} 条, 跳过 {skip_count} 条 -> {output_path}")


def process_media_path(
    media_target: Path,
    output_path: Path,
    runner: FunASRRunner,
    cache_dir: Path,
    creator_name: str,
    force: bool = False,
) -> None:
    if media_target.is_file():
        files = [media_target]
    elif media_target.is_dir():
        files = sorted(p for p in media_target.iterdir() if p.is_file() and p.suffix.lower() in MEDIA_EXTS)
    else:
        raise FileNotFoundError(f"媒体路径不存在: {media_target}")

    samples: list[dict[str, Any]] = []
    for f in files:
        note_id = f"local_{_file_sha256_short(f)}"
        res = transcribe_one(
            note_id=note_id,
            local_media_path=f,
            video_url=None,
            runner=runner,
            cache_dir=cache_dir,
            force=force,
        )
        status = "CACHE" if res["cache_hit"] else f"ASR {res['elapsed_sec']}s"
        print(f"  [{status}] {f.name} -> {len(res['transcript'])} 字", flush=True)
        samples.append(
            {
                "note_id": note_id,
                "note_url": "",
                "note_type": "video",
                "title": f.stem,
                "caption_body": "",
                "video_url": None,
                "local_media_path": str(f.resolve()),
                "transcript": res["transcript"],
                "speaker_segments": res.get("speaker_segments", []),
                "like_count": 0,
                "collect_count": 0,
                "comment_count": 0,
                "publish_time": "",
                "top_comments": [],
            }
        )

    bundle = {
        "schema_version": "1.0",
        "source_adapter": "local_upload",
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "creator": {
            "platform": "xiaohongshu",
            "creator_id": _safe_cache_key(creator_name),
            "nickname": creator_name,
            "bio": "",
            "profile_url": "",
        },
        "samples": samples,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已输出标准 CreatorSampleBundle ({len(samples)} 条) -> {output_path}")


def run_self_test(cache_dir: Path, diarize: bool = False) -> int:
    import torch

    print("=== FunASR RTX 3080 环境自检 ===")
    print(f"Python       : {sys.version.split()[0]}")
    print(f"PyTorch      : {torch.__version__}")
    print(f"CUDA Ready   : {torch.cuda.is_available()}")
    if torch.cuda.is_available():
        print(f"GPU Device   : {torch.cuda.get_device_name(0)}")
    print(f"FFmpeg       : {_find_ffmpeg()}")
    print(f"Cache Dir    : {cache_dir}")

    runner = FunASRRunner(device="auto", diarize=diarize)
    with tempfile.TemporaryDirectory(prefix="asr_selftest_") as tmp:
        wav_path = Path(tmp) / "silence_1s.wav"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 16000)

        test_note_id = "__selftest_gpu_smoke__"
        # 1st run: real model inference + write cache
        r1 = transcribe_one(
            note_id=test_note_id,
            local_media_path=wav_path,
            video_url=None,
            runner=runner,
            cache_dir=cache_dir,
            force=True,
        )
        # 2nd run: verify cache hit
        r2 = transcribe_one(
            note_id=test_note_id,
            local_media_path=wav_path,
            video_url=None,
            runner=runner,
            cache_dir=cache_dir,
            force=False,
        )
        # Remove selftest artifact from cache
        selftest_cache = cache_dir / f"{_safe_cache_key(test_note_id)}.json"
        if selftest_cache.is_file():
            selftest_cache.unlink()

    assert r1["cache_hit"] is False, "首次运行应执行真实推理"
    assert r2["cache_hit"] is True, "二次运行应命中 note_id 缓存"
    print(f"GPU Smoke OK : device={r1['device']}, model={r1['model']}, elapsed={r1['elapsed_sec']}s, cache_hit=True")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="本机 RTX 3080 FunASR 语音转写与缓存工具")
    parser.add_argument("--self-test", action="store_true", help="运行 GPU / FFmpeg / FunASR / 缓存端到端自检")
    parser.add_argument("--bundle", type=Path, help="输入 CreatorSampleBundle JSON 路径")
    parser.add_argument("--media", type=Path, help="输入本地音视频文件或目录路径")
    parser.add_argument("--output", type=Path, help="输出回填后的 JSON 路径")
    parser.add_argument("--creator-name", default="unknown_creator", help="--media 模式下的博主名称")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="转写缓存目录")
    parser.add_argument("--device", default="auto", help="计算设备: auto | cuda:0 | cpu")
    parser.add_argument("--diarize", action="store_true", help="开启 cam++ 多人说话人分离")
    parser.add_argument("--force", action="store_true", help="忽略缓存强制重新转写")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test(args.cache_dir, diarize=args.diarize)

    if not args.output:
        parser.error("非自检模式下必须指定 --output")
    if bool(args.bundle) == bool(args.media):
        parser.error("必须且只能指定 --bundle 或 --media 之一")

    runner = FunASRRunner(device=args.device, diarize=args.diarize)
    if args.bundle:
        process_bundle(args.bundle, args.output, runner, args.cache_dir, force=args.force)
    else:
        process_media_path(args.media, args.output, runner, args.cache_dir, args.creator_name, force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
