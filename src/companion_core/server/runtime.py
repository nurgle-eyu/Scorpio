"""Server runtime container coordinating Memory, State, Character, MCP, Pipeline, and Traces."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from companion_core.character.creator import ConversationalCharacterCreator
from companion_core.character.engine import Phase2CharacterEngine
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.coalescer import TurnCoalescer
from companion_core.core.pipeline import CompanionPipeline, ToolEventCallback
from companion_core.core.protocols import MCPBridge, ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CoalescedTurn,
    InteractionMode,
    ToolCallRequest,
    TurnContext,
)
from companion_core.llm.router import HeterogeneousModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.safety.crisis_guard import MentalCrisisGuardMiddleware


class CompanionServerRuntime:
    """Shared cognitive core runtime mounted inside FastAPI app.state."""

    def __init__(
        self,
        config: AppConfig,
        *,
        model_router: ModelRouter | None = None,
        mcp_bridge: MCPBridge | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self.config = config
        self.clock = clock or VirtualClock(config.timezone)
        self.bundle = SoulBundleManager(
            config.data_dir,
            config.global_dir,
            memory_md_max_lines=config.memory.memory_md_max_lines,
            global_memory_shared=config.features.global_memory_shared,
        )
        self.router: ModelRouter = model_router or HeterogeneousModelRouter(
            config.models,
            max_cost_usd=config.eval.max_cost_usd,
        )
        self.memory = LocalMemoryEngine(
            config,
            bundle_manager=self.bundle,
            clock=self.clock,
            model_router=self.router,
        )
        self.state_manager = LocalStateManager(
            config,
            self.memory,
            bundle_manager=self.bundle,
            clock=self.clock,
        )
        self.character = Phase2CharacterEngine(config, self.bundle)
        self.creator = ConversationalCharacterCreator()
        self.mcp_bridge: MCPBridge = mcp_bridge or StandardMCPBridge(config.mcp)
        self.crisis_guard = MentalCrisisGuardMiddleware(
            enabled=config.features.mental_crisis_guard,
        )
        self.coalescer = TurnCoalescer(
            debounce_ms=config.features.input_debounce_ms,
            clock=self.clock,
        )
        self.pipeline = CompanionPipeline(
            config,
            self.memory,
            self.state_manager,
            self.router,
            clock=self.clock,
            character_engine=self.character,
            mcp_bridge=self.mcp_bridge,
            crisis_guard=self.crisis_guard,
        )
        # Per-session turn locks and last interaction timestamps
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._last_turn_time: dict[str, str] = {}
        # In-memory trace cache backed by companion-local traces.jsonl (stripped on export)
        self._traces: dict[tuple[str, str], dict[str, Any]] = {}

    def resolve_examples_root(self) -> Path | None:
        """Locate the sanitized example companion templates directory."""
        candidates = [
            self.bundle.data_dir / "examples",
            Path(__file__).resolve().parents[3] / "companions" / "examples",
            Path.cwd() / "companions" / "examples",
        ]
        for candidate in candidates:
            if candidate.is_dir():
                return candidate.resolve()
        return None

    def list_example_templates(self) -> list[dict[str, str]]:
        root = self.resolve_examples_root()
        if root is None:
            return []
        templates: list[dict[str, str]] = []
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and (entry / "SOUL.md").is_file():
                first_line = ""
                for line in (entry / "SOUL.md").read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        first_line = line.strip().lstrip("# ").strip()
                        break
                templates.append({"template_id": entry.name, "title": first_line or entry.name})
        return templates

    def _get_session_lock(self, key: str) -> asyncio.Lock:
        lock = self._session_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[key] = lock
        return lock

    def companion_exists(self, companion_id: str) -> bool:
        root = self.bundle.companion_root(companion_id)
        return root.is_dir() and (root / "SOUL.md").is_file()

    def sync_feature_config(self) -> None:
        """Propagate runtime config toggles to child engines."""
        self.character.sync_config(self.config)
        self.crisis_guard.enabled = self.config.features.mental_crisis_guard
        self.coalescer.debounce_ms = self.config.features.input_debounce_ms
        self.bundle.global_memory_shared = self.config.features.global_memory_shared

    async def run_turn(
        self,
        *,
        companion_id: str,
        session_id: str,
        content: str,
        mode: InteractionMode = InteractionMode.CHAT,
        workspace_id: str | None = None,
        raw_msg_ids: list[str] | None = None,
        turn_id: str | None = None,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        on_tool_event: ToolEventCallback | None = None,
    ) -> tuple[TurnContext, dict[str, Any]]:
        """Execute a serialized companion turn and persist its X-Ray trace locally."""
        lock_key = f"{companion_id}:{session_id}"
        async with self._get_session_lock(lock_key):
            t0 = time.perf_counter()
            now = self.clock.now(companion_id)
            prev_iso = self._last_turn_time.get(lock_key)
            if prev_iso is None:
                cur_state = await self.state_manager.get_current(companion_id)
                prev_iso = cur_state.last_interaction_at
            elapsed = self.clock.elapsed_seconds(prev_iso, now)

            scope = f"workspace:{workspace_id}" if workspace_id else "character"
            tid = turn_id or f"turn_{uuid.uuid4().hex[:12]}"
            turn = CoalescedTurn(
                turn_id=tid,
                companion_id=companion_id,
                session_id=session_id,
                scope=scope,
                mode=mode,
                merged_content=content,
                raw_msg_ids=list(raw_msg_ids or [tid]),
                current_time=now,
                elapsed_since_last_sec=elapsed,
            )

            ctx = await self.pipeline.process_turn(
                turn,
                confirm_cb=confirm_cb,
                on_tool_event=on_tool_event,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._last_turn_time[lock_key] = now.isoformat(timespec="seconds")

            trace = self._build_trace(ctx, latency_ms=latency_ms)
            self._save_trace(companion_id, tid, trace)
            return ctx, trace

    def _build_trace(self, ctx: TurnContext, *, latency_ms: float) -> dict[str, Any]:
        bundle = ctx.context_bundle
        return {
            "turn_id": ctx.turn.turn_id,
            "companion_id": ctx.turn.companion_id,
            "session_id": ctx.turn.session_id,
            "scope": ctx.turn.scope,
            "mode": ctx.turn.mode.value,
            "timestamp": ctx.turn.current_time.isoformat(timespec="seconds"),
            "elapsed_since_last_sec": ctx.turn.elapsed_since_last_sec,
            "latency_ms": latency_ms,
            "crisis_triggered": ctx.crisis_triggered,
            "llm_usage": ctx.llm_usage,
            "token_report": bundle.token_report.model_dump() if bundle else None,
            "segments": (
                {
                    "static_prefix_len": len(bundle.static_prefix),
                    "semi_static_hot_len": len(bundle.semi_static_hot),
                    "dynamic_inject_len": len(bundle.dynamic_inject),
                    "recent_window_count": len(bundle.recent_window),
                    "static_prefix": bundle.static_prefix,
                    "semi_static_hot": bundle.semi_static_hot,
                    "dynamic_inject": bundle.dynamic_inject,
                }
                if bundle
                else None
            ),
            "recalled_memories": [r.model_dump() for r in ctx.recalled_memories],
            "triggered_lore": [e.model_dump() for e in ctx.triggered_lore],
            "tool_results": [t.model_dump() for t in ctx.tool_results],
            "bubbles": [b.model_dump() for b in ctx.output_bubbles],
            "commit_receipt": ctx.commit_receipt.model_dump() if ctx.commit_receipt else None,
            "state_commit": (
                ctx.state_commit_result.model_dump() if ctx.state_commit_result else None
            ),
            "hook_trace": list(ctx.hook_trace),
            "metadata": dict(ctx.metadata),
        }

    def _save_trace(self, companion_id: str, turn_id: str, trace: dict[str, Any]) -> None:
        self._traces[(companion_id, turn_id)] = trace
        # Persist locally under companion's memory/traces.jsonl (stripped on export!)
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(trace, ensure_ascii=False) + "\n")

    def get_trace(self, companion_id: str, turn_id: str) -> dict[str, Any] | None:
        cached = self._traces.get((companion_id, turn_id))
        if cached is not None:
            return cached
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        if not trace_path.exists():
            return None
        for raw in reversed(trace_path.read_text(encoding="utf-8").splitlines()):
            line = raw.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("turn_id") == turn_id:
                self._traces[(companion_id, turn_id)] = parsed
                return parsed
        return None

    def list_traces(self, companion_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return newest-first lightweight trace summaries for the Context X-Ray sidebar."""
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        summaries: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        if trace_path.exists():
            lines = trace_path.read_text(encoding="utf-8").splitlines()
            for raw in reversed(lines):
                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                tid = str(parsed.get("turn_id") or "")
                if not tid or tid in seen_ids:
                    continue
                seen_ids.add(tid)
                receipt = parsed.get("commit_receipt") or {}
                summaries.append(
                    {
                        "turn_id": tid,
                        "timestamp": parsed.get("timestamp"),
                        "mode": parsed.get("mode"),
                        "scope": parsed.get("scope"),
                        "latency_ms": parsed.get("latency_ms"),
                        "crisis_triggered": bool(parsed.get("crisis_triggered", False)),
                        "llm_usage": parsed.get("llm_usage") or {},
                        "recalled_count": len(parsed.get("recalled_memories") or []),
                        "committed_count": len(receipt.get("committed_memory_ids") or []),
                        "conflict_count": len(receipt.get("conflict_memory_ids") or []),
                        "anti_junk_blocked": bool(receipt.get("anti_junk_blocked", False)),
                    }
                )
                if len(summaries) >= limit:
                    break
        return summaries

    def set_time_travel(
        self,
        companion_id: str,
        *,
        offset_seconds: float | None = None,
        fixed_time: datetime | None = None,
        reset: bool = False,
    ) -> str:
        if reset:
            self.clock.reset(session_key=companion_id)
        elif fixed_time is not None:
            self.clock.set_time(fixed_time, session_key=companion_id)
        elif offset_seconds is not None:
            self.clock.advance(offset_seconds, session_key=companion_id)
        return self.clock.now_iso(companion_id)

    async def shutdown(self) -> None:
        if isinstance(self.mcp_bridge, StandardMCPBridge):
            await self.mcp_bridge.close()
