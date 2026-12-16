from __future__ import annotations

import math
import os
import re
import threading
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


@dataclass(frozen=True)
class ModelPricing:
    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float


MODEL_PRICING_USD_PER_1M = {
    "gemini-4-hydrogen": ModelPricing(1.50, 0.075, 7.50),
    "gemini-4-neon": ModelPricing(3.00, 0.15, 15.00),
    "gemini-4-carbon": ModelPricing(4.00, 0.20, 20.00),
    "gemini-3.5-flash": ModelPricing(0.30, 0.03, 2.50),
    "gemini-3.5-flash-lite": ModelPricing(0.30, 0.03, 2.50),
}


def resolve_model_pricing(model: str) -> ModelPricing:
    name = re.sub(r"-(low|medium|high|xhigh)$", "", model.removeprefix("models/"))
    matches = (key for key in MODEL_PRICING_USD_PER_1M if name.startswith(key))
    key = max(matches, key=len, default="gemini-4-hydrogen")
    return MODEL_PRICING_USD_PER_1M[key]


def get_usd_to_cny_rate() -> float:
    try:
        rate = float(os.getenv("USD_TO_CNY_RATE", "7.25"))
    except ValueError:
        return 7.25
    return rate if math.isfinite(rate) and rate > 0 else 7.25


class CostSummary(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    cost_cny: float = 0.0
    usd_to_cny_rate: float = 7.25
    call_count: int = 0
    model: str = ""
    thinking_level: str = ""


_COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens",
             "thoughts_tokens", "total_tokens", "call_count")
_AMOUNTS = ("cost_usd", "cost_cny")


class UsageTracker:
    def __init__(self, default_model: str = "", default_thinking_level: str = "",
                 usd_to_cny_rate: float | None = None):
        self._lock = threading.Lock()
        self._model = default_model
        self._thinking_level = default_thinking_level
        self._rate = get_usd_to_cny_rate() if usd_to_cny_rate is None else usd_to_cny_rate
        self._totals = dict.fromkeys((*_COUNTERS, *_AMOUNTS), 0)

    def record(self, model: str, usage_metadata: Any) -> CostSummary:
        def count(name: str) -> int:
            if isinstance(usage_metadata, dict):
                return int(usage_metadata.get(name) or 0)
            return int(getattr(usage_metadata, name, 0) or 0)

        prompt = count("prompt_token_count")
        cached = count("cached_content_token_count")
        candidates = count("candidates_token_count")
        thoughts = count("thoughts_token_count")
        prices = resolve_model_pricing(model)
        usd = (max(0, prompt - cached) * prices.input_per_1m
               + cached * prices.cached_input_per_1m
               + (candidates + thoughts) * prices.output_per_1m) / 1_000_000
        usage = CostSummary(
            input_tokens=prompt, cached_input_tokens=cached, output_tokens=candidates,
            thoughts_tokens=thoughts, total_tokens=count("total_token_count"),
            cost_usd=usd, cost_cny=usd * self._rate, usd_to_cny_rate=self._rate,
            call_count=1, model=model, thinking_level=self._thinking_level,
        )
        with self._lock:
            for key in self._totals:
                self._totals[key] += getattr(usage, key)
            self._model = model
        return usage

    def merge(self, other: UsageTracker | CostSummary | None, divisor: float = 1.0) -> None:
        if other is None:
            return
        if isinstance(other, UsageTracker):
            with other._lock:
                values = other._totals.copy()
                model, level = other._model, other._thinking_level
        else:
            values = other.model_dump()
            model, level = other.model, other.thinking_level
        divisor = divisor if divisor > 0 else 1.0
        with self._lock:
            for key in self._totals:
                self._totals[key] += values[key] / divisor
            self._model = self._model or model
            self._thinking_level = self._thinking_level or level

    def summary(self) -> CostSummary:
        with self._lock:
            return CostSummary(
                **{key: round(self._totals[key]) for key in _COUNTERS},
                cost_usd=round(self._totals["cost_usd"], 6),
                cost_cny=round(self._totals["cost_cny"], 4),
                usd_to_cny_rate=self._rate, model=self._model,
                thinking_level=self._thinking_level,
            )
