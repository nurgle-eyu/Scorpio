"""Real heterogeneous slot-based ModelRouter (OpenAI-compatible, Ollama, Mock)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field

from companion_core.config import AppConfig, ModelsConfig, ModelSlotConfig
from companion_core.core.types import (
    ChatMessage,
    ContextBundle,
    LLMStreamEvent,
    ToolCallRequest,
    ToolSchema,
)
from companion_core.eval.budget import RealEvalBudget
from companion_core.llm.context_assembler import estimate_tokens
from companion_core.llm.mock_router import MockModelRouter
from companion_core.llm.usage import (
    CallUsageRecord,
    UsageTracker,
    estimate_cost_usd,
)

T = TypeVar("T", bound=BaseModel)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


class ModelRouterError(RuntimeError):
    """Raised when an upstream LLM provider returns an HTTP or protocol error."""


class HTTPTransport(Protocol):
    """Minimal pluggable async HTTP transport for real providers and offline tests."""

    async def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]: ...

    def stream_lines(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> AsyncIterator[str]: ...


class UrllibStreamingTransport:
    """Zero-dependency non-blocking HTTP transport built on stdlib urllib + threads."""

    @staticmethod
    def _post_json_sync(
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise ModelRouterError(f"HTTP {exc.code} from {url}: {err_body}") from None
        except urllib.error.URLError as exc:
            raise ModelRouterError(f"Network error calling {url}: {exc.reason}") from None

    async def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self._post_json_sync, url, headers, payload, timeout)

    async def stream_lines(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def _worker() -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json", **headers},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        loop.call_soon_threadsafe(queue.put_nowait, ("line", line))
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    ("error", ModelRouterError(f"HTTP {exc.code} from {url}: {err_body}")),
                )
            except urllib.error.URLError as exc:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    ("error", ModelRouterError(f"Network error calling {url}: {exc.reason}")),
                )
            except Exception as exc:  # pragma: no cover - defensive
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    ("error", ModelRouterError(f"Stream error calling {url}: {exc}")),
                )
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, ("eof", None))

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        while True:
            kind, item = await queue.get()
            if kind == "line":
                yield str(item)
            elif kind == "error":
                raise item
            else:
                break


def bundle_to_chat_messages(bundle: ContextBundle) -> list[dict[str, Any]]:
    """Serialize ContextBundle in strict 4-segment Prefix Cache order.

    Segment 1 (static_prefix) + Segment 2 (semi_static_hot) form the leading cached
    system prefix. Segment 3 (dynamic_inject) is emitted strictly AFTER Segments 1 & 2,
    followed by Segment 4 (recent_window) with exact `depth_injections` insertion and
    optional `assistant` prefill elimination/merging compatibility.
    """
    messages: list[dict[str, Any]] = []

    cached_prefix_parts = [
        part.strip()
        for part in (bundle.static_prefix, bundle.semi_static_hot)
        if part and part.strip()
    ]
    if cached_prefix_parts:
        messages.append({"role": "system", "content": "\n\n".join(cached_prefix_parts)})

    if bundle.dynamic_inject and bundle.dynamic_inject.strip():
        messages.append({"role": "system", "content": bundle.dynamic_inject.strip()})

    window_entries: list[dict[str, Any]] = []
    for msg in bundle.recent_window:
        entry: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.tool_call_id:
            entry["tool_call_id"] = msg.tool_call_id
        if msg.name:
            entry["name"] = msg.name
        if msg.tool_calls:
            entry["tool_calls"] = msg.tool_calls
            if not msg.content:
                entry["content"] = None
        window_entries.append(entry)

    # Apply exact depth_injections strictly within Segment 4 (never polluting Segments 1 & 2)
    if bundle.depth_injections:
        orig_len = len(window_entries)
        buckets: dict[int, list[tuple[int, int, int, dict[str, Any], bool]]] = {}
        for seq_idx, inj in enumerate(bundle.depth_injections):
            if not inj.content.strip():
                continue
            slot = max(0, orig_len - inj.depth)
            is_prefill = inj.role == "assistant" and inj.depth == 0
            buckets.setdefault(slot, []).append(
                (
                    -inj.depth,
                    inj.order,
                    seq_idx,
                    {"role": inj.role, "content": inj.content.strip()},
                    is_prefill,
                )
            )

        merged_window: list[tuple[dict[str, Any], bool]] = []
        for idx in range(orig_len + 1):
            for _, _, _, inj_msg, is_prefill in sorted(buckets.get(idx, ())):
                merged_window.append((inj_msg, is_prefill))
            if idx < orig_len:
                merged_window.append((window_entries[idx], False))

        # Optional compatibility conversion for trailing assistant prefill entries
        if bundle.merge_assistant_prefill:
            trailing_prefills: list[str] = []
            while merged_window and merged_window[-1][1]:
                prefill_msg, _ = merged_window.pop()
                text = str(prefill_msg.get("content") or "").strip()
                if text:
                    trailing_prefills.append(text)
            if trailing_prefills:
                trailing_prefills.reverse()
                guidance = (
                    "[Assistant Prefill Guidance]\n"
                    "请自然承接以下开篇风格并继续生成正文：\n"
                    + "\n".join(trailing_prefills)
                )
                guide_msg = {"role": "system", "content": guidance}
                if merged_window and merged_window[-1][0].get("role") == "user":
                    merged_window.insert(len(merged_window) - 1, (guide_msg, False))
                else:
                    merged_window.append((guide_msg, False))

        messages.extend(item[0] for item in merged_window)
    else:
        messages.extend(window_entries)

    return messages


def _tools_to_openai_schema(tools: list[ToolSchema] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters
                or {"type": "object", "properties": {}, "required": []},
            },
        }
        for t in tools
    ]


def _extract_json_object(text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from raw LLM output (handles markdown fences)."""
    cleaned = text.strip()
    if not cleaned:
        return {}
    fence_match = _JSON_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ModelRouterError(f"Failed to parse JSON object from LLM response: {cleaned[:160]}")


def _extract_cached_tokens(usage_obj: dict[str, Any]) -> int:
    """Extract cached prompt tokens across OpenAI / DeepSeek / Kimi / GLM schemas."""
    if not isinstance(usage_obj, dict):
        return 0
    if "prompt_cache_hit_tokens" in usage_obj:
        return int(usage_obj.get("prompt_cache_hit_tokens") or 0)
    details = usage_obj.get("prompt_tokens_details")
    if isinstance(details, dict) and "cached_tokens" in details:
        return int(details.get("cached_tokens") or 0)
    if "cached_tokens" in usage_obj:
        return int(usage_obj.get("cached_tokens") or 0)
    return 0


class HeterogeneousModelRouter:
    """Slot-based ModelRouter supporting OpenAI-compatible, Ollama, and Mock providers."""

    def __init__(
        self,
        models_config: ModelsConfig,
        *,
        transport: HTTPTransport | None = None,
        usage_tracker: UsageTracker | None = None,
        mock_router: MockModelRouter | None = None,
        max_cost_usd: float | None = None,
        real_budget: RealEvalBudget | None = None,
    ) -> None:
        self.models = models_config
        self.transport: HTTPTransport = transport or UrllibStreamingTransport()
        self.usage = usage_tracker or UsageTracker(max_cost_usd=max_cost_usd)
        self.real_budget = real_budget
        self.mock_router = mock_router or MockModelRouter(
            enable_mock_embeddings=(
                models_config.embedding.enabled and models_config.embedding.provider == "mock"
            ),
            embedding_dim=models_config.embedding.dimensions,
        )

    async def _reserve_upper_bound(
        self, slot_cfg: ModelSlotConfig, prompt_tokens: int
    ) -> None:
        """Reserve worst-case call cost in RealEvalBudget prior to network dispatch."""
        if self.real_budget is None or slot_cfg.provider in ("mock", "ollama"):
            return
        if slot_cfg.max_tokens is None:
            raise ValueError("Real evaluation requires an explicit max_tokens for paid models.")
        upper = estimate_cost_usd(
            slot_cfg,
            prompt_tokens=max(prompt_tokens, 256),
            completion_tokens=slot_cfg.max_tokens,
            cached_tokens=0,
            strict=True,
        )
        bound = Decimal(str(max(upper, 0.0001)))

        async def _noop() -> None:
            return None

        await self.real_budget.dispatch(bound, _noop)

    def _build_openai_headers(self, slot_cfg: ModelSlotConfig) -> dict[str, str]:
        api_key = slot_cfg.resolve_api_key()
        if not api_key:
            raise ModelRouterError(
                f"Missing API key for slot model '{slot_cfg.model}'. "
                f"Set environment variable '{slot_cfg.api_key_env}'."
            )
        return {"Authorization": f"Bearer {api_key}"}

    @staticmethod
    def _join_url(base_url: str, suffix: str) -> str:
        return base_url.rstrip("/") + "/" + suffix.lstrip("/")

    async def stream_chat(
        self,
        slot: Literal["chat", "memory", "writing"],
        bundle: ContextBundle,
        tools: list[ToolSchema] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        slot_cfg = self.models.get_slot(slot)
        is_bg = slot == "memory"

        if slot_cfg.provider == "mock":
            t0 = time.perf_counter()
            ttft_ms = 0.0
            prompt_tokens = bundle.token_report.total_tokens
            completion_tokens = 0
            cached_tokens = 0
            async for event in self.mock_router.stream_chat(slot, bundle, tools=tools):
                if event.event_type in ("delta", "tool_call") and ttft_ms == 0.0:
                    ttft_ms = max(0.1, (time.perf_counter() - t0) * 1000.0)
                if event.event_type == "usage":
                    prompt_tokens = event.prompt_tokens
                    completion_tokens = event.completion_tokens
                    cached_tokens = event.cached_tokens
                yield event
            total_ms = (time.perf_counter() - t0) * 1000.0
            self.usage.record(
                CallUsageRecord(
                    slot=slot,
                    provider="mock",
                    model=slot_cfg.model,
                    ttft_ms=round(ttft_ms, 2),
                    total_latency_ms=round(total_ms, 2),
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cached_tokens=cached_tokens,
                    estimated_cost_usd=0.0,
                    is_background=is_bg,
                )
            )
            return

        self.usage.check_budget()
        await self._reserve_upper_bound(slot_cfg, bundle.token_report.total_tokens)

        if slot_cfg.provider == "openai_compatible":
            async for ev in self._stream_openai_compatible(slot, slot_cfg, bundle, tools, is_bg):
                yield ev
            return

        if slot_cfg.provider == "ollama":
            async for ev in self._stream_ollama(slot, slot_cfg, bundle, tools, is_bg):
                yield ev
            return

        raise ModelRouterError(
            f"Provider '{slot_cfg.provider}' is not enabled in Phase 1 transport; "
            f"use 'openai_compatible', 'ollama', or 'mock'."
        )

    async def _stream_openai_compatible(
        self,
        slot: Literal["chat", "memory", "writing"],
        slot_cfg: ModelSlotConfig,
        bundle: ContextBundle,
        tools: list[ToolSchema] | None,
        is_bg: bool,
    ) -> AsyncIterator[LLMStreamEvent]:
        url = self._join_url(slot_cfg.base_url, "chat/completions")
        headers = self._build_openai_headers(slot_cfg)
        overrides = bundle.sampling_overrides or {}
        effective_temp = (
            float(overrides["temperature"])
            if "temperature" in overrides and overrides["temperature"] is not None
            else slot_cfg.temperature
        )
        effective_max_tokens = (
            int(overrides["max_tokens"])
            if "max_tokens" in overrides and overrides["max_tokens"] is not None
            else slot_cfg.max_tokens
        )
        payload: dict[str, Any] = {
            "model": slot_cfg.model,
            "messages": bundle_to_chat_messages(bundle),
            "temperature": effective_temp,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if effective_max_tokens is not None:
            payload["max_tokens"] = effective_max_tokens
        for param_key in ("top_p", "frequency_penalty", "presence_penalty"):
            if overrides.get(param_key) is not None:
                payload[param_key] = float(overrides[param_key])
        if slot_cfg.disable_thinking:
            payload["enable_thinking"] = False
            payload["thinking"] = {"type": "disabled"}
        if tool_defs := _tools_to_openai_schema(tools):
            payload["tools"] = tool_defs

        t0 = time.perf_counter()
        ttft_ms = 0.0
        prompt_tokens = bundle.token_report.total_tokens
        completion_tokens = 0
        cached_tokens = 0
        finish_reason: str | None = None
        saw_reasoning = False
        output_text_parts: list[str] = []
        pending_tool_calls: dict[int, dict[str, str]] = {}

        async for raw_line in self.transport.stream_lines(
            url, headers=headers, payload=payload, timeout=slot_cfg.timeout_sec
        ):
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data_str = raw_line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if isinstance(chunk.get("usage"), dict):
                u = chunk["usage"]
                prompt_tokens = int(u.get("prompt_tokens") or prompt_tokens)
                completion_tokens = int(u.get("completion_tokens") or completion_tokens)
                cached_tokens = _extract_cached_tokens(u)

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                finish_reason = str(choice["finish_reason"])
            delta = choice.get("delta") or {}

            if delta.get("reasoning_content") or delta.get("reasoning"):
                saw_reasoning = True

            content = delta.get("content")
            if content:
                if ttft_ms == 0.0:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                output_text_parts.append(content)
                yield LLMStreamEvent(event_type="delta", delta=content)

            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0))
                entry = pending_tool_calls.setdefault(
                    idx, {"id": f"call_{idx}", "name": "", "arguments": ""}
                )
                if tc.get("id"):
                    entry["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["name"] += str(fn["name"])
                if fn.get("arguments"):
                    entry["arguments"] += str(fn["arguments"])

        for idx in sorted(pending_tool_calls.keys()):
            entry = pending_tool_calls[idx]
            if ttft_ms == 0.0:
                ttft_ms = (time.perf_counter() - t0) * 1000.0
            try:
                args = json.loads(entry["arguments"]) if entry["arguments"] else {}
                if not isinstance(args, dict):
                    args = {"value": args}
            except json.JSONDecodeError:
                args = {"raw": entry["arguments"]}
            yield LLMStreamEvent(
                event_type="tool_call",
                tool_call=ToolCallRequest(
                    call_id=entry["id"],
                    tool_name=entry["name"],
                    arguments=args,
                ),
            )

        if not output_text_parts and not pending_tool_calls:
            if finish_reason == "length" and saw_reasoning:
                fallback_msg = (
                    "（模型本次把输出额度都用在了内部思考上，没能生成正文回复。"
                    "请在「设置 → 模型与 API」调大输出额度，"
                    "或开启「快速响应（关闭深度思考）」后重试。）"
                )
            elif finish_reason == "length":
                fallback_msg = (
                    "（模型回复触及最大输出额度上限而被截断，未能生成正文。"
                    "请在「设置 → 模型与 API」调大输出额度或设为「自动不限制」后重试。）"
                )
            else:
                fallback_msg = (
                    "（上游模型本次返回了空白正文，请稍后重试；如使用思考模型，"
                    "可在「设置 → 模型与 API」中调大输出额度或开启「关闭深度思考」。）"
                )
            if ttft_ms == 0.0:
                ttft_ms = (time.perf_counter() - t0) * 1000.0
            output_text_parts.append(fallback_msg)
            yield LLMStreamEvent(event_type="delta", delta=fallback_msg)

        if completion_tokens == 0 and output_text_parts:
            completion_tokens = estimate_tokens("".join(output_text_parts))

        total_ms = (time.perf_counter() - t0) * 1000.0
        cost = estimate_cost_usd(
            slot_cfg,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
        )
        self.usage.record(
            CallUsageRecord(
                slot=slot,
                provider=slot_cfg.provider,
                model=slot_cfg.model,
                ttft_ms=round(ttft_ms, 2),
                total_latency_ms=round(total_ms, 2),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                estimated_cost_usd=cost,
                is_background=is_bg,
            )
        )
        yield LLMStreamEvent(
            event_type="usage",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
        )
        yield LLMStreamEvent(event_type="done", finish_reason=finish_reason or "stop")

    async def _stream_ollama(
        self,
        slot: Literal["chat", "memory", "writing"],
        slot_cfg: ModelSlotConfig,
        bundle: ContextBundle,
        tools: list[ToolSchema] | None,
        is_bg: bool,
    ) -> AsyncIterator[LLMStreamEvent]:
        base = slot_cfg.base_url or "http://127.0.0.1:11434"
        url = self._join_url(base, "api/chat")
        overrides = bundle.sampling_overrides or {}
        effective_temp = (
            float(overrides["temperature"])
            if "temperature" in overrides and overrides["temperature"] is not None
            else slot_cfg.temperature
        )
        effective_max_tokens = (
            int(overrides["max_tokens"])
            if "max_tokens" in overrides and overrides["max_tokens"] is not None
            else slot_cfg.max_tokens
        )
        options: dict[str, Any] = {"temperature": effective_temp}
        if effective_max_tokens is not None:
            options["num_predict"] = effective_max_tokens
        if overrides.get("top_p") is not None:
            options["top_p"] = float(overrides["top_p"])
        if overrides.get("top_k") is not None:
            options["top_k"] = int(overrides["top_k"])
        if overrides.get("repetition_penalty") is not None:
            options["repeat_penalty"] = float(overrides["repetition_penalty"])
        payload: dict[str, Any] = {
            "model": slot_cfg.model,
            "messages": bundle_to_chat_messages(bundle),
            "stream": True,
            "options": options,
        }
        if slot_cfg.disable_thinking:
            payload["think"] = False
        if tool_defs := _tools_to_openai_schema(tools):
            payload["tools"] = tool_defs

        t0 = time.perf_counter()
        ttft_ms = 0.0
        prompt_tokens = bundle.token_report.total_tokens
        completion_tokens = 0
        output_parts: list[str] = []
        saw_tool_call = False

        async for raw_line in self.transport.stream_lines(
            url, headers={}, payload=payload, timeout=slot_cfg.timeout_sec
        ):
            if not raw_line:
                continue
            try:
                chunk = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            msg = chunk.get("message") or {}
            content = msg.get("content") or ""
            if content:
                if ttft_ms == 0.0:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                output_parts.append(content)
                yield LLMStreamEvent(event_type="delta", delta=content)

            for idx, tc in enumerate(msg.get("tool_calls") or []):
                saw_tool_call = True
                fn = tc.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    args = json.loads(args)
                yield LLMStreamEvent(
                    event_type="tool_call",
                    tool_call=ToolCallRequest(
                        call_id=f"ollama_call_{idx}",
                        tool_name=str(fn.get("name") or ""),
                        arguments=args if isinstance(args, dict) else {"value": args},
                    ),
                )

            if chunk.get("done"):
                prompt_tokens = int(chunk.get("prompt_eval_count") or prompt_tokens)
                completion_tokens = int(
                    chunk.get("eval_count") or estimate_tokens("".join(output_parts))
                )
                break

        if not output_parts and not saw_tool_call:
            fallback_msg = (
                "（本地 Ollama 模型本次返回了空白正文，请检查模型状态，"
                "或在「设置 → 模型与 API」中调大输出额度 / 关闭深度思考后重试。）"
            )
            if ttft_ms == 0.0:
                ttft_ms = (time.perf_counter() - t0) * 1000.0
            output_parts.append(fallback_msg)
            yield LLMStreamEvent(event_type="delta", delta=fallback_msg)

        total_ms = (time.perf_counter() - t0) * 1000.0
        self.usage.record(
            CallUsageRecord(
                slot=slot,
                provider="ollama",
                model=slot_cfg.model,
                ttft_ms=round(ttft_ms, 2),
                total_latency_ms=round(total_ms, 2),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=0,
                estimated_cost_usd=0.0,
                is_background=is_bg,
            )
        )
        yield LLMStreamEvent(
            event_type="usage",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=0,
        )
        yield LLMStreamEvent(event_type="done", finish_reason="stop")

    async def complete_json(
        self,
        slot: Literal["chat", "memory", "writing"],
        messages: list[ChatMessage],
        schema: type[T],
    ) -> T:
        slot_cfg = self.models.get_slot(slot)
        is_bg = slot == "memory"

        if slot_cfg.provider == "mock":
            t0 = time.perf_counter()
            result = await self.mock_router.complete_json(slot, messages, schema)
            total_ms = (time.perf_counter() - t0) * 1000.0
            in_tok = sum(estimate_tokens(m.content) for m in messages)
            out_tok = estimate_tokens(result.model_dump_json())
            self.usage.record(
                CallUsageRecord(
                    slot=slot,
                    provider="mock",
                    model=slot_cfg.model,
                    ttft_ms=round(total_ms, 2),
                    total_latency_ms=round(total_ms, 2),
                    prompt_tokens=in_tok,
                    completion_tokens=out_tok,
                    cached_tokens=0,
                    estimated_cost_usd=0.0,
                    is_background=is_bg,
                )
            )
            return result

        self.usage.check_budget()
        in_est = sum(estimate_tokens(m.content) for m in messages)
        await self._reserve_upper_bound(slot_cfg, in_est)
        t0 = time.perf_counter()
        raw_messages = [{"role": m.role, "content": m.content} for m in messages]

        if slot_cfg.provider == "openai_compatible":
            url = self._join_url(slot_cfg.base_url, "chat/completions")
            headers = self._build_openai_headers(slot_cfg)
            payload: dict[str, Any] = {
                "model": slot_cfg.model,
                "messages": raw_messages,
                "temperature": slot_cfg.temperature,
                "stream": False,
                "response_format": {"type": "json_object"},
            }
            if slot_cfg.max_tokens is not None:
                payload["max_tokens"] = slot_cfg.max_tokens
            if slot_cfg.disable_thinking:
                payload["enable_thinking"] = False
                payload["thinking"] = {"type": "disabled"}
            resp = await self.transport.post_json(
                url, headers=headers, payload=payload, timeout=slot_cfg.timeout_sec
            )
            content = (
                resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            )
            u = resp.get("usage") or {}
            prompt_tokens = int(u.get("prompt_tokens") or 0)
            completion_tokens = int(u.get("completion_tokens") or 0)
            cached_tokens = _extract_cached_tokens(u)
        elif slot_cfg.provider == "ollama":
            base = slot_cfg.base_url or "http://127.0.0.1:11434"
            url = self._join_url(base, "api/chat")
            ollama_opts: dict[str, Any] = {"temperature": slot_cfg.temperature}
            if slot_cfg.max_tokens is not None:
                ollama_opts["num_predict"] = slot_cfg.max_tokens
            payload = {
                "model": slot_cfg.model,
                "messages": raw_messages,
                "stream": False,
                "format": "json",
                "options": ollama_opts,
            }
            if slot_cfg.disable_thinking:
                payload["think"] = False
            resp = await self.transport.post_json(
                url, headers={}, payload=payload, timeout=slot_cfg.timeout_sec
            )
            content = resp.get("message", {}).get("content", "")
            prompt_tokens = int(resp.get("prompt_eval_count") or 0)
            completion_tokens = int(resp.get("eval_count") or 0)
            cached_tokens = 0
        else:
            raise ModelRouterError(f"Unsupported provider '{slot_cfg.provider}' for complete_json.")

        total_ms = (time.perf_counter() - t0) * 1000.0
        cost = estimate_cost_usd(
            slot_cfg,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
        )
        self.usage.record(
            CallUsageRecord(
                slot=slot,
                provider=slot_cfg.provider,
                model=slot_cfg.model,
                ttft_ms=round(total_ms, 2),
                total_latency_ms=round(total_ms, 2),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                estimated_cost_usd=cost,
                is_background=is_bg,
            )
        )
        parsed = _extract_json_object(str(content))
        return schema.model_validate(parsed)

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        emb_cfg = self.models.embedding
        if not emb_cfg.enabled or not texts:
            return None
        if emb_cfg.provider == "mock":
            return await self.mock_router.embed(texts)
        if not emb_cfg.model.strip():
            return None

        self.usage.check_budget()
        if self.real_budget is not None and emb_cfg.provider == "openai_compatible":
            emb_tokens = max(sum(estimate_tokens(t) for t in texts), 64)
            emb_bound = Decimal(str(max((emb_tokens / 1_000_000.0) * 0.20, 0.0001)))

            async def _noop_emb() -> None:
                return None

            await self.real_budget.dispatch(emb_bound, _noop_emb)
        t0 = time.perf_counter()
        if emb_cfg.provider == "openai_compatible":
            api_key = emb_cfg.resolve_api_key()
            if not api_key:
                return None
            url = self._join_url(emb_cfg.base_url, "embeddings")
            resp = await self.transport.post_json(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                payload={"model": emb_cfg.model, "input": texts},
                timeout=30.0,
            )
            data = sorted(resp.get("data") or [], key=lambda d: int(d.get("index", 0)))
            vectors = [list(map(float, item["embedding"])) for item in data]
            prompt_tokens = int((resp.get("usage") or {}).get("prompt_tokens") or 0)
        elif emb_cfg.provider == "ollama":
            base = emb_cfg.base_url or "http://127.0.0.1:11434"
            url = self._join_url(base, "api/embed")
            resp = await self.transport.post_json(
                url,
                headers={},
                payload={"model": emb_cfg.model, "input": texts},
                timeout=30.0,
            )
            vectors = [list(map(float, v)) for v in (resp.get("embeddings") or [])]
            prompt_tokens = sum(estimate_tokens(t) for t in texts)
        else:
            return None

        total_ms = (time.perf_counter() - t0) * 1000.0
        self.usage.record(
            CallUsageRecord(
                slot="embedding",
                provider=emb_cfg.provider,
                model=emb_cfg.model,
                ttft_ms=round(total_ms, 2),
                total_latency_ms=round(total_ms, 2),
                prompt_tokens=prompt_tokens,
                completion_tokens=0,
                cached_tokens=0,
                estimated_cost_usd=0.0,
                is_background=True,
            )
        )
        return vectors


class CredentialCheckReport(BaseModel):
    """Sanitized status of real model credentials (never stores secret values)."""

    ready_for_real_eval: bool
    chat_slot_ready: bool
    memory_slot_ready: bool
    writing_slot_ready: bool
    missing_env_vars: list[str] = Field(default_factory=list)
    detected_provider_env_vars: list[str] = Field(default_factory=list)
    reason: str = ""


_KNOWN_PROVIDER_KEYS = (
    "COMPANION_CHAT_API_KEY",
    "COMPANION_MEMORY_API_KEY",
    "COMPANION_WRITING_API_KEY",
    "COMPANION_EMBEDDING_API_KEY",
    "DEEPSEEK_API_KEY",
    "MOONSHOT_API_KEY",
    "KIMI_API_KEY",
    "ZHIPUAI_API_KEY",
    "GLM_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
)


def check_real_model_credentials(config: AppConfig) -> CredentialCheckReport:
    """Inspect environment and slot configuration without logging or exposing secrets."""
    detected = [k for k in _KNOWN_PROVIDER_KEYS if bool(os.getenv(k, "").strip())]
    missing: list[str] = []

    def _slot_ready(slot_name: Literal["chat", "memory", "writing"]) -> bool:
        cfg = config.models.get_slot(slot_name)
        if cfg.provider == "ollama":
            return bool(cfg.model.strip())
        if cfg.resolve_api_key() is not None:
            return True
        env_var = cfg.api_key_env or f"COMPANION_{slot_name.upper()}_API_KEY"
        if env_var not in missing:
            missing.append(env_var)
        return False

    chat_ready = _slot_ready("chat")
    memory_ready = _slot_ready("memory")
    writing_ready = _slot_ready("writing")

    ready = chat_ready and memory_ready
    reason = (
        "Real model credentials available for chat and memory slots."
        if ready
        else f"missing_api_keys_for_phase1_eval: missing {', '.join(missing)}"
    )
    return CredentialCheckReport(
        ready_for_real_eval=ready,
        chat_slot_ready=chat_ready,
        memory_slot_ready=memory_ready,
        writing_slot_ready=writing_ready,
        missing_env_vars=missing,
        detected_provider_env_vars=detected,
        reason=reason,
    )
