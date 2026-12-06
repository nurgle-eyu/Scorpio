"""Streaming TTS sentence chunker & Live2D / Open-LLM-VTuber emotion bridge protocol."""

from __future__ import annotations

import inspect
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from companion_core.core.protocols import BaseMiddleware
from companion_core.core.types import CompanionState, TurnContext
from companion_core.extensions.config import MultimodalConfig

_URL_PROTECT_RE = re.compile(r"https?://\S+")
_SENTENCE_DELIM_CHARS = frozenset("。！？!?；;\n")
_CLAUSE_DELIM_CHARS = frozenset("，,、~～")

_MOOD_TO_LIVE2D: dict[str, tuple[str, str]] = {
    "calm": ("neutral", "idle"),
    "happy": ("joy", "tap_body"),
    "warm": ("smile", "nod"),
    "affectionate": ("blush", "tilt_head"),
    "playful": ("wink", "bounce"),
    "sad": ("sad", "look_down"),
    "worried": ("concerned", "idle"),
    "tired": ("sleepy", "sigh"),
    "upset": ("pout", "turn_away"),
    "surprised": ("surprised", "shake"),
    "gentle": ("gentle", "idle"),
    "concerned": ("concerned", "idle"),
}


class TTSSentenceEvent(BaseModel):
    """Streaming sentence chunk ready for low-latency TTS synthesis."""

    event_type: Literal["tts_sentence", "tts_flush", "tts_interrupt"] = "tts_sentence"
    turn_id: str
    bubble_index: int = 0
    sentence_index: int = 0
    text: str = ""
    emotion: str = "neutral"
    intensity: float = Field(default=0.3, ge=0.0, le=1.0)
    is_final: bool = False
    estimated_duration_ms: int = 0


class Live2DEmotionEvent(BaseModel):
    """Standard Live2D facial expression & motion cue event."""

    event_type: Literal["live2d_expression"] = "live2d_expression"
    companion_id: str
    turn_id: str
    expression: str
    motion_group: str = "idle"
    intensity: float = Field(default=0.3, ge=0.0, le=1.0)
    crisis_safe_mode: bool = False
    lip_sync_text: str = ""


class OpenLLMVTuberEvent(BaseModel):
    """Bridge payload compatible with Open-LLM-VTuber WebSocket shell consumers."""

    type: Literal["display-text", "control", "audio-text-sync"] = "audio-text-sync"
    turn_id: str
    bubble_index: int = 0
    text: str = ""
    actions: dict[str, Any] = Field(default_factory=dict)


def _estimate_speech_ms(text: str) -> int:
    cleaned = text.strip()
    if not cleaned:
        return 0
    return min(15000, max(350, len(cleaned) * 165))


def _is_boundary_safe(buffer: str, idx: int) -> bool:
    """Ensure we do not split inside ellipsis, decimal numbers, or http(s) URLs."""
    ch = buffer[idx]
    if ch == "." and idx + 1 < len(buffer) and buffer[idx + 1] == ".":
        return False
    if (
        ch == "."
        and 0 < idx < len(buffer) - 1
        and buffer[idx - 1].isdigit()
        and buffer[idx + 1].isdigit()
    ):
        return False
    return all(not match.start() <= idx < match.end() for match in _URL_PROTECT_RE.finditer(buffer))


class StreamingTTSSentenceChunker:
    """Incrementally splits LLM / bubble text deltas into natural TTS synthesis sentences."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        min_chunk_chars: int = 4,
        max_chunk_chars: int = 120,
    ) -> None:
        self.enabled = enabled
        self.min_chunk_chars = min_chunk_chars
        self.max_chunk_chars = max_chunk_chars
        self._buffers: dict[tuple[str, int], str] = {}
        self._counters: dict[tuple[str, int], int] = {}
        self._cancelled_turns: set[str] = set()

    def feed(
        self,
        delta: str,
        *,
        turn_id: str,
        bubble_index: int = 0,
        emotion: str = "neutral",
        intensity: float = 0.3,
    ) -> list[TTSSentenceEvent]:
        """Feed one streaming text delta and return any complete sentence chunks."""
        if not self.enabled or not delta or turn_id in self._cancelled_turns:
            return []

        key = (turn_id, bubble_index)
        buf = self._buffers.get(key, "") + delta
        emitted: list[TTSSentenceEvent] = []

        while buf:
            split_idx = -1
            # Prefer strong sentence boundary first
            for i, ch in enumerate(buf):
                if ch in _SENTENCE_DELIM_CHARS and _is_boundary_safe(buf, i):
                    candidate = buf[: i + 1].strip()
                    if len(candidate) >= self.min_chunk_chars:
                        split_idx = i + 1
                        break
            # Fall back to clause boundary or hard wrap if exceeding max_chunk_chars
            if split_idx == -1 and len(buf) >= self.max_chunk_chars:
                upper = min(len(buf) - 1, self.max_chunk_chars)
                for i in range(upper, self.min_chunk_chars - 1, -1):
                    if buf[i] in _CLAUSE_DELIM_CHARS and _is_boundary_safe(buf, i):
                        split_idx = i + 1
                        break
                if split_idx == -1:
                    split_idx = self.max_chunk_chars

            if split_idx == -1:
                break

            sentence = buf[:split_idx].strip()
            buf = buf[split_idx:].lstrip()
            if sentence:
                idx = self._counters.get(key, 0)
                self._counters[key] = idx + 1
                emitted.append(
                    TTSSentenceEvent(
                        event_type="tts_sentence",
                        turn_id=turn_id,
                        bubble_index=bubble_index,
                        sentence_index=idx,
                        text=sentence,
                        emotion=emotion,
                        intensity=intensity,
                        is_final=False,
                        estimated_duration_ms=_estimate_speech_ms(sentence),
                    )
                )

        self._buffers[key] = buf
        return emitted

    def flush(
        self,
        *,
        turn_id: str,
        bubble_index: int = 0,
        emotion: str = "neutral",
        intensity: float = 0.3,
    ) -> list[TTSSentenceEvent]:
        """Flush any trailing partial sentence at bubble/turn completion."""
        if not self.enabled or turn_id in self._cancelled_turns:
            self._buffers.pop((turn_id, bubble_index), None)
            return []

        key = (turn_id, bubble_index)
        trailing = self._buffers.pop(key, "").strip()
        if not trailing:
            return []
        idx = self._counters.get(key, 0)
        self._counters[key] = idx + 1
        return [
            TTSSentenceEvent(
                event_type="tts_flush",
                turn_id=turn_id,
                bubble_index=bubble_index,
                sentence_index=idx,
                text=trailing,
                emotion=emotion,
                intensity=intensity,
                is_final=True,
                estimated_duration_ms=_estimate_speech_ms(trailing),
            )
        ]

    def interrupt(self, turn_id: str) -> TTSSentenceEvent:
        """Cancel buffered audio chunks on user barge-in/interrupt and emit interrupt cue."""
        self._cancelled_turns.add(turn_id)
        for key in [k for k in self._buffers if k[0] == turn_id]:
            self._buffers.pop(key, None)
        return TTSSentenceEvent(
            event_type="tts_interrupt",
            turn_id=turn_id,
            is_final=True,
        )


class Live2DEmotionBridge:
    """Maps CompanionState & reply cues into Live2D + Open-LLM-VTuber events."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        open_llm_vtuber_compat: bool = True,
    ) -> None:
        self.enabled = enabled
        self.open_llm_vtuber_compat = open_llm_vtuber_compat

    @staticmethod
    def infer_emotion(
        state: CompanionState | None,
        text: str = "",
        *,
        crisis_triggered: bool = False,
    ) -> tuple[str, str, float, bool]:
        """Return `(expression, motion_group, intensity, crisis_safe_mode)`."""
        if crisis_triggered:
            return "concerned", "idle", 0.65, True

        mood_raw = (state.mood if state else "calm").strip().lower()
        intensity = state.mood_intensity if state else 0.35

        # Lightweight textual cue refinement when state mood is neutral/calm
        if mood_raw in {"calm", "neutral"} and text:
            if "！" in text or "哈哈" in text or "开心" in text:
                mood_raw = "happy"
                intensity = max(intensity, 0.6)
            elif "抱歉" in text or "难受" in text or "抱抱" in text:
                mood_raw = "concerned"
                intensity = max(intensity, 0.55)
            elif "？" in text or "?" in text:
                mood_raw = "surprised"
                intensity = max(intensity, 0.45)

        expression, motion = _MOOD_TO_LIVE2D.get(mood_raw, ("neutral", "idle"))
        return expression, motion, round(max(0.0, min(1.0, intensity)), 3), False

    def build_events(
        self,
        *,
        companion_id: str,
        turn_id: str,
        state: CompanionState | None,
        text: str,
        bubble_index: int = 0,
        crisis_triggered: bool = False,
    ) -> tuple[Live2DEmotionEvent | None, OpenLLMVTuberEvent | None]:
        if not self.enabled:
            return None, None
        expression, motion, intensity, safe_mode = self.infer_emotion(
            state, text, crisis_triggered=crisis_triggered
        )
        l2d = Live2DEmotionEvent(
            companion_id=companion_id,
            turn_id=turn_id,
            expression=expression,
            motion_group=motion,
            intensity=intensity,
            crisis_safe_mode=safe_mode,
            lip_sync_text=text,
        )
        vtuber: OpenLLMVTuberEvent | None = None
        if self.open_llm_vtuber_compat:
            vtuber = OpenLLMVTuberEvent(
                type="audio-text-sync",
                turn_id=turn_id,
                bubble_index=bubble_index,
                text=text,
                actions={
                    "expressions": [expression],
                    "motions": [motion],
                    "intensity": intensity,
                    "crisis_safe_mode": safe_mode,
                },
            )
        return l2d, vtuber


MultimodalSink = Callable[[dict[str, Any]], Awaitable[None] | None]


class MultimodalBridgeMiddleware(BaseMiddleware):
    """Optional MiddlewareHook emitting TTS sentence & Live2D events on `on_output_pace`."""

    def __init__(
        self,
        config: MultimodalConfig | None = None,
        *,
        sinks: Sequence[MultimodalSink] = (),
    ) -> None:
        self.config = config or MultimodalConfig()
        self.chunker = StreamingTTSSentenceChunker(
            enabled=self.config.tts_chunking_enabled,
            min_chunk_chars=self.config.tts_min_chunk_chars,
            max_chunk_chars=self.config.tts_max_chunk_chars,
        )
        self.live2d = Live2DEmotionBridge(
            enabled=self.config.live2d_enabled,
            open_llm_vtuber_compat=self.config.open_llm_vtuber_compat,
        )
        self._sinks: list[MultimodalSink] = list(sinks)

    def sync_config(self, config: MultimodalConfig) -> None:
        self.config = config
        self.chunker.enabled = config.tts_chunking_enabled
        self.chunker.min_chunk_chars = config.tts_min_chunk_chars
        self.chunker.max_chunk_chars = config.tts_max_chunk_chars
        self.live2d.enabled = config.live2d_enabled
        self.live2d.open_llm_vtuber_compat = config.open_llm_vtuber_compat

    def add_sink(self, sink: MultimodalSink) -> None:
        self._sinks.append(sink)

    async def _emit(self, payload: dict[str, Any], emitted_log: list[dict[str, Any]]) -> None:
        emitted_log.append(payload)
        for sink in self._sinks:
            maybe_coro = sink(payload)
            if inspect.isawaitable(maybe_coro):
                await maybe_coro

    async def on_output_pace(self, ctx: TurnContext) -> None:
        if not (self.config.tts_chunking_enabled or self.config.live2d_enabled):
            return

        emitted: list[dict[str, Any]] = []
        expr, _motion, intensity, _safe = self.live2d.infer_emotion(
            ctx.state,
            ctx.raw_assistant_text,
            crisis_triggered=ctx.crisis_triggered,
        )
        for bubble in ctx.output_bubbles:
            l2d, vtuber = self.live2d.build_events(
                companion_id=ctx.turn.companion_id,
                turn_id=ctx.turn.turn_id,
                state=ctx.state,
                text=bubble.content,
                bubble_index=bubble.bubble_index,
                crisis_triggered=ctx.crisis_triggered,
            )
            if l2d is not None:
                await self._emit(l2d.model_dump(), emitted)
            if vtuber is not None:
                await self._emit(vtuber.model_dump(), emitted)

            if self.config.tts_chunking_enabled and bubble.content.strip():
                chunks = self.chunker.feed(
                    bubble.content,
                    turn_id=ctx.turn.turn_id,
                    bubble_index=bubble.bubble_index,
                    emotion=expr,
                    intensity=intensity,
                )
                chunks.extend(
                    self.chunker.flush(
                        turn_id=ctx.turn.turn_id,
                        bubble_index=bubble.bubble_index,
                        emotion=expr,
                        intensity=intensity,
                    )
                )
                for chunk in chunks:
                    await self._emit(chunk.model_dump(), emitted)

        ctx.metadata["multimodal_events"] = emitted
