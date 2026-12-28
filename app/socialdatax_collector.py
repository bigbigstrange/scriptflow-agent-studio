"""SocialDataX 博主主页自动采集器（小红书 / 抖音）：分页宽扫 + 按点赞降序取 Top N + note_id 本地缓存。

严格遵循 SocialDataX OpenAPI 契约（mcp.socialdatax.com）：
- 小红书：/socialdatax/api/v1/xhs/user/info、/user/note/list、/note/detail
- 抖音：  /socialdatax/api/v1/douyin/user/info、/user/video/list、/video/detail
- 速率保护：每次翻页/详情调用之间温和限速，避免触发 5 req/s 限流；
- 省点数策略：优先直接读取列表项返回的 video_url / play_url；命中本地 asr_cache 或详情缓存则不重复拉详情。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal
from uuid import uuid4

import httpx

from app.disassembly_studio import CreatorInfo, CreatorSampleBundle, CreatorSampleItem

_LOG = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))
SOCIALDATAX_BASE_URL = "https://mcp.socialdatax.com"
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOCIALDATAX_CACHE_DIR = _REPO_ROOT / ".local_data" / "socialdatax_cache"

SortRule = Literal["likes", "engagement"]


def extract_profile_url_and_platform(raw_input: str, explicit_platform: str = "auto") -> tuple[str, str]:
    """从粘贴的主页链接或手机分享文案中提取干净 URL 并自动识别小红书 / 抖音。"""
    text = (raw_input or "").strip()
    if not text:
        raise ValueError("请粘贴小红书或抖音博主主页链接")

    url_match = re.search(r"https?://[^\s\"'<>，。！？）)]+", text)
    url = url_match.group(0).strip() if url_match else text
    lower = url.lower()

    if explicit_platform in ("xiaohongshu", "douyin"):
        return url, explicit_platform
    if any(host in lower for host in ("xiaohongshu.com", "xhslink.com")):
        return url, "xiaohongshu"
    if any(host in lower for host in ("douyin.com", "iesdouyin.com")):
        return url, "douyin"
    raise ValueError("暂仅支持小红书（xiaohongshu.com / xhslink.com）或抖音（douyin.com）博主主页链接")


def _safe_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    text = str(val or "").strip().replace(",", "")
    if not text:
        return 0
    if text.endswith("万") or text.lower().endswith("w"):
        try:
            return int(float(text[:-1]) * 10000)
        except ValueError:
            return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


def _ts_to_iso(raw_ts: Any) -> str:
    if not raw_ts:
        return ""
    if isinstance(raw_ts, str) and "-" in raw_ts:
        return raw_ts[:19]
    try:
        ts = int(raw_ts)
        if ts > 10_000_000_000:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=_BEIJING_TZ).isoformat()
    except Exception:
        return ""


class SocialDataXCreatorCollector:
    """小红书 / 抖音博主主页宽扫与按点赞降序 Top-N 采集器。"""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = SOCIALDATAX_BASE_URL,
        timeout: float = 35.0,
        cache_dir: Path | None = None,
        asr_cache_dir: Path | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("SOCIALDATAX_API_KEY", "")).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cache_dir = cache_dir or DEFAULT_SOCIALDATAX_CACHE_DIR
        self.asr_cache_dir = asr_cache_dir or (_REPO_ROOT / ".local_data" / "asr_cache")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _post(self, path: str, payload: dict[str, Any], *, retries: int = 3) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("未配置 SOCIALDATAX_API_KEY，无法自动抓取博主主页链接")
        clean_payload = {k: v for k, v in payload.items() if v is not None and v != ""}
        last_err: Exception | None = None
        for attempt in range(1, max(1, retries) + 1):
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-API-Key": self.api_key,
                "X-Request-ID": str(uuid4()),
            }
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(f"{self.base_url}{path}", headers=headers, json=clean_payload)
                if resp.status_code >= 500 or resp.status_code == 429:
                    raise RuntimeError(f"SocialDataX 接口 {path} 临时繁忙（HTTP {resp.status_code}）")
                if resp.status_code != 200:
                    detail = resp.text[:200]
                    raise ValueError(f"SocialDataX 接口 {path} 返回 HTTP {resp.status_code}：{detail}")
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("code"), int) and data["code"] != 0:
                    code = data.get("code")
                    msg = data.get("message") or str(data)
                    if code in (1005, 429, 500, 502, 503, 504):
                        raise RuntimeError(f"SocialDataX 业务临时不可用({code})：{msg}")
                    raise ValueError(f"SocialDataX 业务错误({code})：{msg}")
                if isinstance(data, dict) and isinstance(data.get("data"), dict):
                    return data["data"]
                return data if isinstance(data, dict) else {}
            except ValueError:
                raise
            except Exception as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(0.8 * attempt)
                    continue
        raise RuntimeError(str(last_err) if last_err else f"SocialDataX 接口 {path} 请求失败")

    def _has_asr_cache(self, note_id: str) -> bool:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", note_id.strip())[:96]
        path = self.asr_cache_dir / f"{safe}.json"
        return path.is_file()

    def _read_detail_cache(self, platform: str, note_id: str) -> dict[str, Any] | None:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{platform}_{note_id}")[:100]
        path = self.cache_dir / f"{safe}.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _write_detail_cache(self, platform: str, note_id: str, data: dict[str, Any]) -> None:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{platform}_{note_id}")[:100]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{safe}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def collect_creator(
        self,
        raw_profile_url: str,
        *,
        limit: int = 20,
        sort_by: SortRule = "likes",
        explicit_platform: str = "auto",
        creator_nickname_override: str = "",
        progress_callback: Callable[[str], None] | None = None,
    ) -> tuple[CreatorSampleBundle, dict[str, Any]]:
        """自动抓取博主信息 + 宽扫主页作品 + 按点赞量降序取 Top N 视频作品。"""
        url, platform = extract_profile_url_and_platform(raw_profile_url, explicit_platform=explicit_platform)
        capped_limit = max(1, min(100, int(limit or 20)))
        scan_target = min(200, max(30, capped_limit * 2))
        points_cost = 0

        if platform == "xiaohongshu":
            return self._collect_xhs(
                url,
                capped_limit=capped_limit,
                scan_target=scan_target,
                sort_by=sort_by,
                creator_nickname_override=creator_nickname_override,
                progress_callback=progress_callback,
            )
        return self._collect_douyin(
            url,
            capped_limit=capped_limit,
            scan_target=scan_target,
            sort_by=sort_by,
            creator_nickname_override=creator_nickname_override,
            progress_callback=progress_callback,
        )

    def _collect_xhs(
        self,
        profile_url: str,
        *,
        capped_limit: int,
        scan_target: int,
        sort_by: SortRule,
        creator_nickname_override: str,
        progress_callback: Callable[[str], None] | None,
    ) -> tuple[CreatorSampleBundle, dict[str, Any]]:
        points_cost = 0
        if progress_callback:
            progress_callback("正在读取小红书博主主页信息")
        user_info = self._post("/socialdatax/api/v1/xhs/user/info", {"profile_url": profile_url})
        points_cost += _safe_int((user_info.get("points") or {}).get("cost"))
        user_id = str(user_info.get("user_id") or "").strip()
        nickname = (creator_nickname_override or str(user_info.get("name") or "")).strip() or "小红书博主"
        bio = str(user_info.get("bio") or "").strip()

        raw_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        page_token = ""
        for page in range(1, 11):
            if progress_callback:
                progress_callback(f"正在按分页宽扫小红书主页作品（第 {page} 页，已扫描 {len(raw_items)} 条）")
            req_body: dict[str, Any] = {"user_id": user_id} if user_id else {"profile_url": profile_url}
            if page_token:
                req_body["page_token"] = page_token
            try:
                res = self._post("/socialdatax/api/v1/xhs/user/note/list", req_body)
            except Exception as exc:
                if raw_items:
                    _LOG.warning("小红书第 %d 页宽扫中断，已保留前 %d 条作品继续拆解: %s", page, len(raw_items), exc)
                    break
                raise
            points_cost += _safe_int((res.get("points") or {}).get("cost"))
            page_items = res.get("items") or []
            if not page_items:
                break
            for row in page_items:
                if not isinstance(row, dict):
                    continue
                nid = str(row.get("note_id") or "").strip()
                if not nid or nid in seen_ids:
                    continue
                seen_ids.add(nid)
                raw_items.append(row)
            page_token = str(res.get("next_page_token") or "").strip()
            if not page_token or len(raw_items) >= scan_target:
                break
            time.sleep(0.25)

        # 优先筛选视频笔记，按点赞量降序取 Top N
        video_rows = [
            r for r in raw_items
            if str(r.get("note_type") or "").lower() == "video" or isinstance(r.get("video"), dict)
        ]
        if not video_rows:
            raise ValueError("该小红书主页近期未扫描到可转写的口播视频作品（仅含图文或无公开作品）")

        def sort_key(row: dict[str, Any]) -> int:
            likes = _safe_int(row.get("like_count"))
            collects = _safe_int(row.get("collect_count"))
            return likes + collects * 2 if sort_by == "engagement" else likes

        top_rows = sorted(video_rows, key=sort_key, reverse=True)[:capped_limit]

        samples: list[CreatorSampleItem] = []
        detail_calls = 0
        for idx, row in enumerate(top_rows, 1):
            nid = str(row.get("note_id") or "").strip()
            video_obj = row.get("video") if isinstance(row.get("video"), dict) else {}
            video_url = str(video_obj.get("video_url") or "").strip() or None
            note_url = str(row.get("note_url") or "").strip()
            caption = str(row.get("summary") or row.get("content") or "").strip()

            # 仅当无视频直链且本地无 ASR 缓存时才拉取笔记详情（省点数）
            if not video_url and not self._has_asr_cache(nid):
                cached_detail = self._read_detail_cache("xiaohongshu", nid)
                if cached_detail is None:
                    if progress_callback:
                        progress_callback(f"正在补全高赞视频直链（{idx}/{len(top_rows)}）")
                    try:
                        cached_detail = self._post("/socialdatax/api/v1/xhs/note/detail", {"note_id": nid})
                        points_cost += _safe_int((cached_detail.get("points") or {}).get("cost"))
                        detail_calls += 1
                        self._write_detail_cache("xiaohongshu", nid, cached_detail)
                        time.sleep(0.22)
                    except Exception as exc:
                        _LOG.warning("补全小红书笔记详情失败 (%s): %s", nid, exc)
                        cached_detail = {}
                det_video = cached_detail.get("video") if isinstance(cached_detail.get("video"), dict) else {}
                video_url = str(det_video.get("video_url") or "").strip() or video_url
                note_url = str(cached_detail.get("note_url") or "").strip() or note_url
                caption = str(cached_detail.get("content") or "").strip() or caption

            samples.append(CreatorSampleItem(
                note_id=nid,
                note_url=note_url,
                note_type="video",
                title=str(row.get("title") or "").strip() or f"小红书视频 {idx}",
                caption_body=caption,
                video_url=video_url,
                like_count=_safe_int(row.get("like_count")),
                collect_count=_safe_int(row.get("collect_count")),
                comment_count=_safe_int(row.get("comment_count")),
                publish_time=_ts_to_iso(row.get("publish_time")),
            ))

        bundle = CreatorSampleBundle(
            source_adapter="socialdatax",
            creator=CreatorInfo(
                platform="xiaohongshu",
                creator_id=user_id,
                nickname=nickname,
                bio=bio,
                profile_url=str(user_info.get("profile_url") or profile_url),
            ),
            samples=samples,
        )
        meta = {
            "platform": "xiaohongshu",
            "scanned_total": len(raw_items),
            "video_candidates": len(video_rows),
            "selected_count": len(samples),
            "detail_calls": detail_calls,
            "points_cost": points_cost,
        }
        return bundle, meta

    def _collect_douyin(
        self,
        profile_url: str,
        *,
        capped_limit: int,
        scan_target: int,
        sort_by: SortRule,
        creator_nickname_override: str,
        progress_callback: Callable[[str], None] | None,
    ) -> tuple[CreatorSampleBundle, dict[str, Any]]:
        points_cost = 0
        if progress_callback:
            progress_callback("正在读取抖音博主主页信息")
        user_info = self._post("/socialdatax/api/v1/douyin/user/info", {"profile_url": profile_url})
        points_cost += _safe_int((user_info.get("points") or {}).get("cost"))
        sec_user_id = str(user_info.get("sec_user_id") or "").strip()
        nickname = (creator_nickname_override or str(user_info.get("name") or "")).strip() or "抖音博主"
        bio = str(user_info.get("bio") or "").strip()

        raw_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        page_token = ""
        for page in range(1, 11):
            if progress_callback:
                progress_callback(f"正在按分页宽扫抖音主页作品（第 {page} 页，已扫描 {len(raw_items)} 条）")
            req_body: dict[str, Any] = {"sec_user_id": sec_user_id} if sec_user_id else {"profile_url": profile_url}
            if page_token:
                req_body["page_token"] = page_token
            try:
                res = self._post("/socialdatax/api/v1/douyin/user/video/list", req_body)
            except Exception as exc:
                if raw_items:
                    _LOG.warning("抖音第 %d 页宽扫中断，已保留前 %d 条作品继续拆解: %s", page, len(raw_items), exc)
                    break
                raise
            points_cost += _safe_int((res.get("points") or {}).get("cost"))
            page_items = res.get("items") or []
            if not page_items:
                break
            for row in page_items:
                if not isinstance(row, dict):
                    continue
                aid = str(row.get("aweme_id") or "").strip()
                if not aid or aid in seen_ids:
                    continue
                seen_ids.add(aid)
                raw_items.append(row)
            page_token = str(res.get("next_page_token") or "").strip()
            if not page_token or len(raw_items) >= scan_target:
                break
            time.sleep(0.25)

        video_rows = [
            r for r in raw_items
            if str(r.get("content_type") or "").lower() != "image"
            and (isinstance(r.get("video"), dict) or str(r.get("content_type") or "").lower() == "video")
        ]
        if not video_rows:
            raise ValueError("该抖音主页近期未扫描到可转写的口播视频作品")

        def sort_key(row: dict[str, Any]) -> int:
            likes = _safe_int(row.get("like_count"))
            collects = _safe_int(row.get("collect_count"))
            return likes + collects * 2 if sort_by == "engagement" else likes

        top_rows = sorted(video_rows, key=sort_key, reverse=True)[:capped_limit]

        samples: list[CreatorSampleItem] = []
        detail_calls = 0
        for idx, row in enumerate(top_rows, 1):
            aid = str(row.get("aweme_id") or "").strip()
            video_obj = row.get("video") if isinstance(row.get("video"), dict) else {}
            play_url = str(video_obj.get("play_url") or "").strip() or None
            share_url = str(row.get("share_url") or "").strip()
            desc = str(row.get("description") or "").strip()

            if not play_url and not self._has_asr_cache(aid):
                cached_detail = self._read_detail_cache("douyin", aid)
                if cached_detail is None:
                    if progress_callback:
                        progress_callback(f"正在补全抖音高赞视频直链（{idx}/{len(top_rows)}）")
                    try:
                        cached_detail = self._post("/socialdatax/api/v1/douyin/video/detail", {"aweme_id": aid})
                        points_cost += _safe_int((cached_detail.get("points") or {}).get("cost"))
                        detail_calls += 1
                        self._write_detail_cache("douyin", aid, cached_detail)
                        time.sleep(0.22)
                    except Exception as exc:
                        _LOG.warning("补全抖音视频详情失败 (%s): %s", aid, exc)
                        cached_detail = {}
                det_video = cached_detail.get("video") if isinstance(cached_detail.get("video"), dict) else {}
                play_url = str(det_video.get("play_url") or "").strip() or play_url
                share_url = str(cached_detail.get("share_url") or "").strip() or share_url
                desc = str(cached_detail.get("description") or "").strip() or desc

            title = desc.splitlines()[0][:60] if desc else f"抖音视频 {idx}"
            samples.append(CreatorSampleItem(
                note_id=aid,
                note_url=share_url,
                note_type="video",
                title=title,
                caption_body=desc,
                video_url=play_url,
                like_count=_safe_int(row.get("like_count")),
                collect_count=_safe_int(row.get("collect_count")),
                comment_count=_safe_int(row.get("comment_count")),
                publish_time=_ts_to_iso(row.get("publish_time")),
            ))

        bundle = CreatorSampleBundle(
            source_adapter="socialdatax",
            creator=CreatorInfo(
                platform="douyin",
                creator_id=sec_user_id or str(user_info.get("user_id") or ""),
                nickname=nickname,
                bio=bio,
                profile_url=str(user_info.get("profile_url") or profile_url),
            ),
            samples=samples,
        )
        meta = {
            "platform": "douyin",
            "scanned_total": len(raw_items),
            "video_candidates": len(video_rows),
            "selected_count": len(samples),
            "detail_calls": detail_calls,
            "points_cost": points_cost,
        }
        return bundle, meta
