"""MCP 防死循环烧钱护栏：每日预算熔断、每日次数熔断、并发上限、每分钟限流与 5 分钟同题防重。"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

_BEIJING_TZ = timezone(timedelta(hours=8))

DEFAULT_MCP_DAILY_BUDGET_CNY = 20.0
DEFAULT_MCP_DAILY_CALL_LIMIT = 30
DEFAULT_MCP_MAX_CONCURRENT_JOBS = 5
DEFAULT_MCP_DEDUP_WINDOW_SECONDS = 300.0
DEFAULT_MCP_MAX_CALLS_PER_MINUTE = 10


def _today_beijing() -> str:
    return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%d")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def is_mcp_enabled() -> bool:
    raw = os.getenv("MCP_ENABLED", "true").strip().lower()
    return raw not in {"false", "0", "off", "no", "disabled"}


class McpGuardBlockedError(RuntimeError):
    """触发 MCP 护栏熔断或限流时抛出的明确业务异常（0 Token 拦截）。"""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class _DedupEntry:
    status: str  # "running" | "done"
    started_at: float
    finished_at: float | None = None
    result: dict[str, Any] | None = None
    job_id: str | None = None


class McpCostGuard:
    """线程安全、重启持久化的 MCP 成本与防重试风暴护栏。"""

    def __init__(
        self,
        ledger_path: Path | None = None,
        *,
        daily_budget_cny: float | None = None,
        daily_call_limit: int | None = None,
        max_concurrent_jobs: int | None = None,
        dedup_window_seconds: float | None = None,
        max_calls_per_minute: int | None = None,
    ) -> None:
        if ledger_path is None:
            ledger_path = Path(__file__).resolve().parents[1] / ".local_data" / "mcp_guard_usage.json"
        self.ledger_path = Path(ledger_path)
        self._daily_budget_override = daily_budget_cny
        self._daily_call_override = daily_call_limit
        self._max_concurrent_override = max_concurrent_jobs
        self._dedup_window_override = dedup_window_seconds
        self._max_per_min_override = max_calls_per_minute

        self._lock = threading.RLock()
        self._active_jobs = 0
        self._minute_calls: deque[float] = deque()
        self._dedup: dict[str, _DedupEntry] = {}
        self._date = _today_beijing()
        self._daily_calls = 0
        self._daily_cost_cny = 0.0
        self._load_ledger()

    @property
    def daily_budget_cny(self) -> float:
        if self._daily_budget_override is not None:
            return self._daily_budget_override
        return _env_float("MCP_DAILY_BUDGET_CNY", DEFAULT_MCP_DAILY_BUDGET_CNY)

    @property
    def daily_call_limit(self) -> int:
        if self._daily_call_override is not None:
            return self._daily_call_override
        return _env_int("MCP_DAILY_CALL_LIMIT", DEFAULT_MCP_DAILY_CALL_LIMIT)

    @property
    def max_concurrent_jobs(self) -> int:
        if self._max_concurrent_override is not None:
            return self._max_concurrent_override
        return _env_int("MCP_MAX_CONCURRENT_JOBS", DEFAULT_MCP_MAX_CONCURRENT_JOBS)

    @property
    def dedup_window_seconds(self) -> float:
        if self._dedup_window_override is not None:
            return self._dedup_window_override
        return _env_float("MCP_DEDUP_WINDOW_SECONDS", DEFAULT_MCP_DEDUP_WINDOW_SECONDS)

    @property
    def max_calls_per_minute(self) -> int:
        if self._max_per_min_override is not None:
            return self._max_per_min_override
        return _env_int("MCP_MAX_CALLS_PER_MINUTE", DEFAULT_MCP_MAX_CALLS_PER_MINUTE)

    def _roll_day_if_needed(self) -> None:
        today = _today_beijing()
        if self._date != today:
            self._date = today
            self._daily_calls = 0
            self._daily_cost_cny = 0.0
            self._save_ledger()

    def _load_ledger(self) -> None:
        with self._lock:
            if not self.ledger_path.is_file():
                return
            try:
                data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
                if data.get("date") == _today_beijing():
                    self._date = data["date"]
                    self._daily_calls = int(data.get("calls", 0))
                    self._daily_cost_cny = float(data.get("cost_cny", 0.0))
            except Exception:
                pass

    def _save_ledger(self) -> None:
        payload = json.dumps(
            {
                "date": self._date,
                "calls": self._daily_calls,
                "cost_cny": round(self._daily_cost_cny, 4),
            },
            ensure_ascii=False,
            indent=2,
        )
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ledger_path.with_name(f".{self.ledger_path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.ledger_path)
                return
            except PermissionError:
                time.sleep(0.03 * (attempt + 1))
        tmp.unlink(missing_ok=True)

    def _prune_runtime(self, now: float) -> None:
        cutoff_min = now - 60.0
        while self._minute_calls and self._minute_calls[0] <= cutoff_min:
            self._minute_calls.popleft()
        window = self.dedup_window_seconds
        expired = [
            k for k, entry in self._dedup.items()
            if entry.status == "done" and entry.finished_at is not None and (now - entry.finished_at) > window
        ]
        for k in expired:
            self._dedup.pop(k, None)

    @staticmethod
    def make_dedup_key(kind: str, payload: dict[str, Any]) -> str:
        canonical = json.dumps({"kind": kind, **payload}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            self._roll_day_if_needed()
            self._prune_runtime(time.monotonic())
            return {
                "enabled": is_mcp_enabled(),
                "date": self._date,
                "today_cost_cny": round(self._daily_cost_cny, 4),
                "daily_budget_cny": self.daily_budget_cny,
                "remaining_budget_cny": round(max(0.0, self.daily_budget_cny - self._daily_cost_cny), 4),
                "today_calls": self._daily_calls,
                "daily_call_limit": self.daily_call_limit,
                "remaining_calls": max(0, self.daily_call_limit - self._daily_calls),
                "active_jobs": self._active_jobs,
                "max_concurrent_jobs": self.max_concurrent_jobs,
                "dedup_window_seconds": int(self.dedup_window_seconds),
                "max_calls_per_minute": self.max_calls_per_minute,
            }

    def acquire(
        self,
        *,
        call_units: int = 1,
        dedup_key: str | None = None,
    ) -> dict[str, Any] | None:
        """
        尝试获取 MCP 计费执行许可。
        - 若命中 5 分钟同题防抖去重：返回已有结果字典（包含 deduplicated=True），不扣次数、不占新并发；
        - 若触发每日预算/每日次数/并发上限/单分钟限流：抛出 McpGuardBlockedError；
        - 若允许执行：预占次数与并发槽位，返回 None（调用方必须在结束后调用 release()）。
        """
        units = max(1, int(call_units))
        now = time.monotonic()
        with self._lock:
            self._roll_day_if_needed()
            self._prune_runtime(now)

            # 1. 同题 5 分钟防抖去重优先检查（0 成本，不消耗每日配额与并发槽）
            if dedup_key and dedup_key in self._dedup:
                entry = self._dedup[dedup_key]
                if entry.status == "running":
                    elapsed = round(max(0.0, now - entry.started_at), 1)
                    return {
                        "deduplicated": True,
                        "status": "in_progress",
                        "job_id": entry.job_id or "",
                        "elapsed_seconds": elapsed,
                        "message": f"相同选题正在生成中（已运行 {elapsed} 秒），已拦截重复请求防止重复扣费，请稍后重试或查询结果。",
                    }
                if entry.status == "done" and entry.result is not None:
                    cached_copy = dict(entry.result)
                    cached_copy["deduplicated"] = True
                    cached_copy["cost_cny"] = 0.0
                    cached_copy["dedup_notice"] = (
                        f"命中 {int(self.dedup_window_seconds // 60)} 分钟内同题防重缓存，直接复用刚生成的成稿（未重复扣费）。"
                    )
                    return cached_copy

            # 2. 每日预算硬熔断
            if self._daily_cost_cny >= self.daily_budget_cny:
                raise McpGuardBlockedError(
                    "MCP_DAILY_BUDGET_EXCEEDED",
                    f"已触发 MCP 每日预算熔断：今日累计花费 ¥{self._daily_cost_cny:.2f}，已达上限 ¥{self.daily_budget_cny:.2f}。明日自动恢复或由管理员调整 MCP_DAILY_BUDGET_CNY。",
                    details=self.get_status(),
                )

            # 3. 每日计费调用次数硬熔断
            if self._daily_calls + units > self.daily_call_limit:
                raise McpGuardBlockedError(
                    "MCP_DAILY_CALL_LIMIT_EXCEEDED",
                    f"已触发 MCP 每日次数熔断：今日已调用 {self._daily_calls}/{self.daily_call_limit} 次（本次需要 {units} 次）。明日自动恢复或由管理员调整 MCP_DAILY_CALL_LIMIT。",
                    details=self.get_status(),
                )

            # 4. 并发硬上限
            if self._active_jobs + units > self.max_concurrent_jobs:
                raise McpGuardBlockedError(
                    "MCP_CONCURRENCY_LIMIT_EXCEEDED",
                    f"MCP 并发任务已满：当前运行 {self._active_jobs}/{self.max_concurrent_jobs} 个任务，请等待现有任务完成后再试。",
                    details=self.get_status(),
                )

            # 5. 每分钟速率限制（防死循环瞬间打满）
            if len(self._minute_calls) + units > self.max_calls_per_minute:
                raise McpGuardBlockedError(
                    "MCP_RATE_LIMIT_EXCEEDED",
                    f"触发 MCP 频率限流：1 分钟内最多允许 {self.max_calls_per_minute} 次计费调用，请 60 秒后再试。",
                    details=self.get_status(),
                )

            # 放行：预占槽位与次数，写入 in_progress 去重标记
            self._active_jobs += units
            self._daily_calls += units
            for _ in range(units):
                self._minute_calls.append(now)
            self._save_ledger()
            if dedup_key:
                self._dedup[dedup_key] = _DedupEntry(status="running", started_at=now)
            return None

    def attach_batch_job_id(self, dedup_key: str, job_id: str) -> None:
        with self._lock:
            entry = self._dedup.get(dedup_key)
            if entry is not None:
                entry.job_id = job_id

    def release(
        self,
        *,
        call_units: int = 1,
        cost_cny: float = 0.0,
        dedup_key: str | None = None,
        result: dict[str, Any] | None = None,
        succeeded: bool = True,
        refund_call_if_zero_cost: bool = False,
    ) -> None:
        """释放并发槽位、累计真实花费并更新 5 分钟防重缓存。"""
        units = max(1, int(call_units))
        now = time.monotonic()
        with self._lock:
            self._roll_day_if_needed()
            self._active_jobs = max(0, self._active_jobs - units)
            if cost_cny > 0:
                self._daily_cost_cny += float(cost_cny)
            elif not succeeded and refund_call_if_zero_cost:
                self._daily_calls = max(0, self._daily_calls - units)
            self._save_ledger()

            if dedup_key:
                if succeeded and result is not None:
                    self._dedup[dedup_key] = _DedupEntry(
                        status="done",
                        started_at=self._dedup.get(dedup_key, _DedupEntry("done", now)).started_at,
                        finished_at=now,
                        result=dict(result),
                        job_id=result.get("job_id"),
                    )
                else:
                    # 失败时不缓存错误结果，清理运行中标记以便排查后重试
                    self._dedup.pop(dedup_key, None)

    def record_async_batch_cost(self, cost_cny: float) -> None:
        """异步批量任务完成后补记真实花费（不重复扣调用次数）。"""
        if cost_cny <= 0:
            return
        with self._lock:
            self._roll_day_if_needed()
            self._daily_cost_cny += float(cost_cny)
            self._save_ledger()
