"""Offline Proactive Trigger Scheduler (strictly disabled by default)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.core.clock import VirtualClock
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import CompanionState
from companion_core.extensions.config import ProactiveConfig
from companion_core.memory.bundle import SoulBundleManager


class ProactiveCandidate(BaseModel):
    """Evaluated proactive check-in candidate for a companion."""

    companion_id: str
    trigger_type: Literal["promise_due", "idle_checkin"]
    reason: str
    scheduled_at: str
    suggested_prompt: str
    promise_id: str | None = None


class ProactiveDispatchEvent(BaseModel):
    """Executed (or queued) proactive trigger record."""

    companion_id: str
    trigger_type: Literal["promise_due", "idle_checkin"]
    reason: str
    dispatched_at: str
    delivered: bool
    detail: str = ""


class ProactiveTickReport(BaseModel):
    """Summary returned by one scheduler tick."""

    status: Literal["disabled", "ok"]
    evaluated_count: int = 0
    dispatched_count: int = 0
    events: list[ProactiveDispatchEvent] = Field(default_factory=list)


ProactiveDispatchCallback = Callable[[ProactiveCandidate], Awaitable[bool] | bool]


def is_in_quiet_hours(now_dt: datetime, start_hour: int, end_hour: int) -> bool:
    """Check whether `now_dt.hour` falls inside `[start_hour, end_hour)` with midnight wrap."""
    if start_hour == end_hour:
        return False
    hour = now_dt.hour
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


class ProactiveTriggerScheduler:
    """Offline VirtualClock-aware proactive check-in scheduler (default `enabled=False`).

    Never writes to `state.json` directly; all turn state updates go through the
    caller's pipeline / `StateManager.propose_and_commit()`.
    """

    def __init__(
        self,
        config: ProactiveConfig | None = None,
        *,
        bundle_manager: SoulBundleManager,
        state_manager: LocalStateManager,
        clock: VirtualClock | None = None,
        dispatch_cb: ProactiveDispatchCallback | None = None,
    ) -> None:
        self.config = config or ProactiveConfig()
        self.bundle = bundle_manager
        self.state_manager = state_manager
        self.clock = clock or VirtualClock()
        self.dispatch_cb = dispatch_cb
        self._last_dispatched_at: dict[str, datetime] = {}
        self._daily_counts: dict[tuple[str, str], int] = {}
        self._notified_promises: set[tuple[str, str]] = set()
        self._task: asyncio.Task[None] | None = None

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def set_enabled(self, enabled: bool) -> None:
        if enabled == self.config.enabled:
            return
        self.config.enabled = enabled
        if not enabled and self._task is not None and not self._task.done():
            self._task.cancel()

    def _can_dispatch_now(self, companion_id: str, now_dt: datetime) -> bool:
        if is_in_quiet_hours(
            now_dt, self.config.quiet_hours_start, self.config.quiet_hours_end
        ):
            return False

        day_key = (companion_id, now_dt.date().isoformat())
        if self._daily_counts.get(day_key, 0) >= self.config.max_proactive_per_day:
            return False

        last_sent = self._last_dispatched_at.get(companion_id)
        if last_sent is not None:
            elapsed_hours = (now_dt - last_sent).total_seconds() / 3600.0
            if elapsed_hours < self.config.min_interval_hours:
                return False
        return True

    def _check_due_promise(
        self, companion_id: str, state: CompanionState, now_dt: datetime
    ) -> ProactiveCandidate | None:
        if not self.config.check_promises:
            return None
        lead = timedelta(minutes=self.config.promise_lead_minutes)
        for promise in state.active_promises:
            if promise.status != "active" or not promise.due_at:
                continue
            if (companion_id, promise.promise_id) in self._notified_promises:
                continue
            try:
                due_dt = datetime.fromisoformat(promise.due_at)
                if due_dt.tzinfo is None and now_dt.tzinfo is not None:
                    due_dt = due_dt.replace(tzinfo=now_dt.tzinfo)
            except ValueError:
                continue
            if now_dt + lead >= due_dt:
                return ProactiveCandidate(
                    companion_id=companion_id,
                    trigger_type="promise_due",
                    reason=f"Promise '{promise.description}' due at {promise.due_at}",
                    scheduled_at=now_dt.isoformat(timespec="seconds"),
                    suggested_prompt=(
                        "[System Proactive Context] 约定即将或已到时间："
                        f"「{promise.description}」。请用自然朋友口吻轻声关心或提醒用户，"
                        "避免压迫感。"
                    ),
                    promise_id=promise.promise_id,
                )
        return None

    async def evaluate_companion(self, companion_id: str) -> ProactiveCandidate | None:
        """Evaluate whether one companion should emit a proactive check-in right now."""
        if not self.config.enabled:
            return None

        now_dt = self.clock.now(companion_id)
        if not self._can_dispatch_now(companion_id, now_dt):
            return None

        state = await self.state_manager.get_current(companion_id)
        if promise_cand := self._check_due_promise(companion_id, state, now_dt):
            return promise_cand

        if not state.last_interaction_at:
            return None
        elapsed_sec = self.clock.elapsed_seconds(state.last_interaction_at, now_dt)
        if elapsed_sec >= self.config.min_idle_hours * 3600.0:
            elapsed_label = VirtualClock.format_elapsed_zh(elapsed_sec)
            return ProactiveCandidate(
                companion_id=companion_id,
                trigger_type="idle_checkin",
                reason=f"Idle for {elapsed_label} since last interaction",
                scheduled_at=now_dt.isoformat(timespec="seconds"),
                suggested_prompt=(
                    f"[System Proactive Context] 距上次互动已过 {elapsed_label}。"
                    "请结合热层记忆自然发一句简短的日常问候，不强求回复。"
                ),
            )
        return None

    async def tick_once(
        self, companion_ids: Sequence[str] | None = None
    ) -> ProactiveTickReport:
        """Run one evaluation & dispatch sweep across configured companions."""
        if not self.config.enabled:
            return ProactiveTickReport(status="disabled", evaluated_count=0, dispatched_count=0)

        targets = (
            list(companion_ids)
            if companion_ids is not None
            else (
                list(self.config.target_companions)
                if self.config.target_companions
                else self.bundle.list_companions()
            )
        )
        events: list[ProactiveDispatchEvent] = []
        dispatched = 0

        for cid in targets:
            candidate = await self.evaluate_companion(cid)
            if not self.config.enabled:
                break
            if candidate is None:
                continue
            delivered = True
            detail = "recorded"
            if self.dispatch_cb is not None:
                try:
                    res = self.dispatch_cb(candidate)
                    if inspect.isawaitable(res):
                        res = await res
                    delivered = bool(res)
                    detail = "callback_ok" if delivered else "callback_declined"
                except Exception as exc:
                    delivered = False
                    detail = str(exc)

            now_dt = self.clock.now(cid)
            if delivered:
                dispatched += 1
                self._last_dispatched_at[cid] = now_dt
                day_key = (cid, now_dt.date().isoformat())
                self._daily_counts[day_key] = self._daily_counts.get(day_key, 0) + 1
                if candidate.promise_id:
                    self._notified_promises.add((cid, candidate.promise_id))

            events.append(
                ProactiveDispatchEvent(
                    companion_id=cid,
                    trigger_type=candidate.trigger_type,
                    reason=candidate.reason,
                    dispatched_at=now_dt.isoformat(timespec="seconds"),
                    delivered=delivered,
                    detail=detail,
                )
            )

        return ProactiveTickReport(
            status="ok",
            evaluated_count=len(targets),
            dispatched_count=dispatched,
            events=events,
        )

    async def start(self, interval_sec: float = 60.0) -> None:
        """Start optional background polling loop (no-op when disabled)."""
        if self._task is not None and self._task.cancelling():
            await self.stop()
        if not self.config.enabled or (self._task is not None and not self._task.done()):
            return

        async def _loop() -> None:
            while self.config.enabled:
                await self.tick_once()
                await asyncio.sleep(interval_sec)

        self._task = asyncio.create_task(_loop())

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None
