"""TurnCoalescer: debounces burst short user messages into a single CoalescedTurn."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from companion_core.core.clock import VirtualClock
from companion_core.core.types import CoalescedTurn, IncomingMessage, InteractionMode


def conversation_scope(workspace_id: str | None, mode: InteractionMode | None = None) -> str:
    if workspace_id:
        return f"workspace:{workspace_id}"
    if mode in (InteractionMode.RP, InteractionMode.WRITING):
        return "workspace:default"
    return "character"


@dataclass
class _PendingBatch:
    messages: list[IncomingMessage] = field(default_factory=list)
    futures: list[asyncio.Future[CoalescedTurn | None]] = field(default_factory=list)
    timer_handle: asyncio.TimerHandle | None = None


class TurnCoalescer:
    """Aggregates consecutive short messages arriving within `debounce_ms`."""

    def __init__(
        self,
        *,
        debounce_ms: int = 1200,
        clock: VirtualClock | None = None,
    ) -> None:
        self.debounce_ms = debounce_ms
        self.clock = clock or VirtualClock()
        self._batches: dict[tuple[str, str, str, InteractionMode], _PendingBatch] = {}
        self._last_turn_time: dict[tuple[str, str, str, InteractionMode], str] = {}

    def _build_turn(
        self, key: tuple[str, str, str, InteractionMode], messages: list[IncomingMessage]
    ) -> CoalescedTurn:
        first = messages[0]
        last = messages[-1]
        now = last.received_at or self.clock.now(first.companion_id)
        prev_iso = self._last_turn_time.get(key)
        elapsed = self.clock.elapsed_seconds(prev_iso, now)
        self._last_turn_time[key] = now.isoformat(timespec="seconds")

        merged = "\n".join(m.content.strip() for m in messages if m.content.strip())
        return CoalescedTurn(
            turn_id=f"turn_{uuid.uuid4().hex[:12]}",
            companion_id=first.companion_id,
            session_id=first.session_id,
            scope=conversation_scope(last.workspace_id, last.mode),
            mode=last.mode,
            merged_content=merged,
            raw_msg_ids=[m.msg_id for m in messages],
            current_time=now,
            elapsed_since_last_sec=elapsed,
        )

    def _flush_key(self, key: tuple[str, str, str, InteractionMode]) -> None:
        batch = self._batches.pop(key, None)
        if batch is None or not batch.messages:
            return
        if batch.timer_handle is not None:
            batch.timer_handle.cancel()
        pending = [
            (message, future)
            for message, future in zip(batch.messages, batch.futures, strict=True)
            if not future.done()
        ]
        if not pending:
            return
        turn = self._build_turn(key, [message for message, _ in pending])
        # Resolve the last waiter with the CoalescedTurn, and earlier absorbed waiters with None.
        for _, future in pending[:-1]:
            future.set_result(None)
        pending[-1][1].set_result(turn)

    async def submit(self, message: IncomingMessage) -> CoalescedTurn | None:
        """Submit an incoming message.

        Returns the CoalescedTurn once the debounce window settles for the winning waiter,
        or `None` for earlier burst messages absorbed into the same CoalescedTurn.
        When `debounce_ms <= 0`, returns immediately without coalescing delay.
        """
        key = (
            message.companion_id,
            message.session_id,
            conversation_scope(message.workspace_id, message.mode),
            message.mode,
        )
        if self.debounce_ms <= 0:
            return self._build_turn(key, [message])

        loop = asyncio.get_running_loop()
        batch = self._batches.get(key)
        if batch is None:
            batch = _PendingBatch()
            self._batches[key] = batch

        if batch.timer_handle is not None:
            batch.timer_handle.cancel()

        fut: asyncio.Future[CoalescedTurn | None] = loop.create_future()
        batch.messages.append(message)
        batch.futures.append(fut)
        batch.timer_handle = loop.call_later(
            self.debounce_ms / 1000.0,
            self._flush_key,
            key,
        )
        return await fut

    def flush_now(self, companion_id: str, session_id: str) -> None:
        """Immediately flush any buffered messages for the given session."""
        for key in list(self._batches):
            if key[:2] == (companion_id, session_id):
                self._flush_key(key)
