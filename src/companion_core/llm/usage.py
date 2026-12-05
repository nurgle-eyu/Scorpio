"""Token, TTFT, cache hit rate, and estimated cost tracking for ModelRouter."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.config import ModelSlotConfig


class CostBudgetExceededError(RuntimeError):
    """Raised when accumulated real LLM spend exceeds the configured budget cap."""


@dataclass(frozen=True)
class ModelPricing:
    """USD per 1M tokens for input, cached input, and output."""

    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float


# Approximate reference pricing (USD / 1M tokens) for Phase 1 cost estimation.
_DEFAULT_PRICING: dict[str, ModelPricing] = {
    "deepseek-chat": ModelPricing(0.27, 0.07, 1.10),
    "deepseek-reasoner": ModelPricing(0.55, 0.14, 2.19),
    "glm-4-flash": ModelPricing(0.015, 0.005, 0.015),
    "glm-4-air": ModelPricing(0.14, 0.04, 0.14),
    "glm-4-plus": ModelPricing(0.70, 0.20, 0.70),
    "kimi-k2": ModelPricing(0.60, 0.15, 2.50),
    "moonshot-v1-8k": ModelPricing(0.50, 0.15, 0.50),
    "gpt-4o-mini": ModelPricing(0.15, 0.075, 0.60),
    "gpt-4o": ModelPricing(2.50, 1.25, 10.00),
}
_FALLBACK_PRICING = ModelPricing(0.50, 0.125, 1.50)
_ZERO_PRICING = ModelPricing(0.0, 0.0, 0.0)


def resolve_model_pricing(
    slot_cfg: ModelSlotConfig, *, strict: bool = False
) -> ModelPricing:
    """Resolve per-1M token pricing from slot overrides or built-in model table.

    When `strict=True` (used for real-eval budget reservation), raises ValueError if
    a paid provider model has neither built-in pricing nor explicit slot overrides.
    """
    if slot_cfg.provider in ("mock", "ollama"):
        return _ZERO_PRICING

    matched: ModelPricing | None = None
    model_lower = slot_cfg.model.lower()
    for prefix, pricing in _DEFAULT_PRICING.items():
        if model_lower == prefix or model_lower.startswith(prefix):
            matched = pricing
            break

    if strict and matched is None and (
        slot_cfg.input_price_per_1m is None or slot_cfg.output_price_per_1m is None
    ):
        raise ValueError(
            f"Unknown pricing for model '{slot_cfg.model}'. "
            "Configure input_price_per_1m and output_price_per_1m before real evaluation."
        )

    base = matched or _FALLBACK_PRICING
    return ModelPricing(
        input_per_1m=(
            slot_cfg.input_price_per_1m
            if slot_cfg.input_price_per_1m is not None
            else base.input_per_1m
        ),
        cached_input_per_1m=(
            slot_cfg.cached_input_price_per_1m
            if slot_cfg.cached_input_price_per_1m is not None
            else base.cached_input_per_1m
        ),
        output_per_1m=(
            slot_cfg.output_price_per_1m
            if slot_cfg.output_price_per_1m is not None
            else base.output_per_1m
        ),
    )


def estimate_cost_usd(
    slot_cfg: ModelSlotConfig,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    strict: bool = False,
) -> float:
    """Estimate USD cost for one LLM call, discounting cached prefix tokens."""
    pricing = resolve_model_pricing(slot_cfg, strict=strict)
    effective_cached = max(0, min(cached_tokens, prompt_tokens))
    uncached_prompt = max(0, prompt_tokens - effective_cached)
    cost = (
        (uncached_prompt / 1_000_000.0) * pricing.input_per_1m
        + (effective_cached / 1_000_000.0) * pricing.cached_input_per_1m
        + (max(0, completion_tokens) / 1_000_000.0) * pricing.output_per_1m
    )
    return round(cost, 8)


class CallUsageRecord(BaseModel):
    """Telemetry captured for a single ModelRouter call."""

    slot: Literal["chat", "memory", "writing", "embedding"]
    provider: str
    model: str
    ttft_ms: float = 0.0
    total_latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    estimated_cost_usd: float = 0.0
    is_background: bool = False
    timestamp: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )


class UsageSummary(BaseModel):
    """Aggregated token, cache, latency, and cost metrics across a run."""

    total_calls: int = 0
    chat_calls: int = 0
    background_calls: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_cached_tokens: int = 0
    total_tokens: int = 0
    chat_tokens: int = 0
    background_tokens: int = 0
    cache_hit_rate: float = 0.0
    avg_ttft_ms: float = 0.0
    p95_ttft_ms: float = 0.0
    total_cost_usd: float = 0.0


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * pct) - 1))
    return ordered[idx]


class UsageTracker:
    """In-memory ledger of ModelRouter calls with optional spend budget enforcement."""

    def __init__(self, *, max_cost_usd: float | None = None) -> None:
        self.max_cost_usd = max_cost_usd
        self.records: list[CallUsageRecord] = []

    def record(self, entry: CallUsageRecord) -> None:
        self.records.append(entry)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(r.estimated_cost_usd for r in self.records), 8)

    def check_budget(self) -> None:
        """Raise CostBudgetExceededError if spend has reached or exceeded max_cost_usd."""
        if self.max_cost_usd is not None and self.total_cost_usd >= self.max_cost_usd:
            raise CostBudgetExceededError(
                f"Estimated LLM spend ${self.total_cost_usd:.4f} reached cap "
                f"${self.max_cost_usd:.4f}."
            )

    def reset(self) -> None:
        self.records.clear()

    def summary(self) -> UsageSummary:
        if not self.records:
            return UsageSummary()

        total_prompt = sum(r.prompt_tokens for r in self.records)
        total_completion = sum(r.completion_tokens for r in self.records)
        total_cached = sum(r.cached_tokens for r in self.records)
        chat_records = [r for r in self.records if not r.is_background and r.slot != "embedding"]
        bg_records = [r for r in self.records if r.is_background or r.slot == "memory"]

        chat_tokens = sum(r.prompt_tokens + r.completion_tokens for r in chat_records)
        bg_tokens = sum(r.prompt_tokens + r.completion_tokens for r in bg_records)
        ttfts = [r.ttft_ms for r in chat_records if r.ttft_ms > 0]

        cache_rate = (total_cached / total_prompt) if total_prompt > 0 else 0.0
        avg_ttft = (sum(ttfts) / len(ttfts)) if ttfts else 0.0

        return UsageSummary(
            total_calls=len(self.records),
            chat_calls=len(chat_records),
            background_calls=len(bg_records),
            total_prompt_tokens=total_prompt,
            total_completion_tokens=total_completion,
            total_cached_tokens=total_cached,
            total_tokens=total_prompt + total_completion,
            chat_tokens=chat_tokens,
            background_tokens=bg_tokens,
            cache_hit_rate=round(cache_rate, 4),
            avg_ttft_ms=round(avg_ttft, 2),
            p95_ttft_ms=round(_percentile(ttfts, 0.95), 2),
            total_cost_usd=self.total_cost_usd,
        )
