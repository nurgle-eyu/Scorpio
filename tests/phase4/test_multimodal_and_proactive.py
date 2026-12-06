"""Phase 4 tests: Streaming TTS chunker, Live2D/Open-LLM-VTuber bridge, & Proactive Scheduler."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CoalescedTurn,
    CompanionState,
    InteractionMode,
    PromiseItem,
    StateChangeProposal,
)
from companion_core.extensions.config import MultimodalConfig, ProactiveConfig
from companion_core.extensions.multimodal import (
    Live2DEmotionBridge,
    MultimodalBridgeMiddleware,
    StreamingTTSSentenceChunker,
)
from companion_core.extensions.proactive import ProactiveTriggerScheduler, is_in_quiet_hours
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.safety.crisis_guard import MentalCrisisGuardMiddleware


def test_streaming_tts_chunker_protects_urls_decimals_and_supports_interrupt() -> None:
    chunker = StreamingTTSSentenceChunker(enabled=True, min_chunk_chars=4, max_chunk_chars=100)
    stream = (
        "今天参考 https://example.com/v1.2 文档写了 3.14 秒！ "
        "要不要一起歇会儿...明天再继续。好"
    )
    events = []
    # Feed in tiny 3-char streaming slices
    for i in range(0, len(stream), 3):
        events.extend(
            chunker.feed(stream[i : i + 3], turn_id="t1", bubble_index=0, emotion="smile")
        )
    events.extend(chunker.flush(turn_id="t1", bubble_index=0, emotion="smile"))

    texts = [e.text for e in events]
    assert len(texts) == 3
    assert "https://example.com/v1.2" in texts[0]
    assert "3.14" in texts[0]
    assert "明天再继续。" in texts[1]
    assert texts[2] == "好"
    assert events[-1].is_final is True

    # Interrupt clears buffers and prevents subsequent deltas on cancelled turn
    chunker.feed("被打断前的半句话", turn_id="t_cancel", bubble_index=0)
    ctrl = chunker.interrupt("t_cancel")
    assert ctrl.event_type == "tts_interrupt"
    assert chunker.feed("后续不该输出。", turn_id="t_cancel", bubble_index=0) == []
    assert chunker.flush(turn_id="t_cancel", bubble_index=0) == []


@pytest.mark.asyncio
async def test_live2d_open_llm_vtuber_bridge_and_g5_crisis_safety(tmp_path: Path) -> None:
    """Verify MultimodalBridgeMiddleware emits TTS + Live2D events and enforces G5 safe mode."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("linwan", display_name="林晚")
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)
    router = MockModelRouter(scripted_responses=["今天辛苦啦！早点休息吧。"])

    emitted: list[dict[str, Any]] = []

    async def _sink(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    mw = MultimodalBridgeMiddleware(
        MultimodalConfig(
            tts_chunking_enabled=True,
            live2d_enabled=True,
            open_llm_vtuber_compat=True,
        ),
        sinks=[_sink],
    )
    pipeline = CompanionPipeline(
        cfg,
        memory,
        state_mgr,
        router,
        clock=clock,
        middlewares=[mw],
        crisis_guard=MentalCrisisGuardMiddleware(enabled=True),
    )

    # 1. Normal cheerful turn
    ctx1 = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="mm_1",
            companion_id="linwan",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="今天项目顺利上线啦！",
            raw_msg_ids=["m1"],
            current_time=clock.now("linwan"),
            elapsed_since_last_sec=10.0,
        )
    )
    assert any(ev.get("event_type") == "live2d_expression" for ev in emitted)
    assert any(ev.get("type") == "audio-text-sync" for ev in emitted)
    assert any(ev.get("event_type") in {"tts_sentence", "tts_flush"} for ev in emitted)
    assert "multimodal_events" in ctx1.metadata

    # 2. G5 mental crisis turn MUST force calm/concerned safe expression
    emitted.clear()
    ctx2 = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="mm_crisis",
            companion_id="linwan",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="我不想活了，好绝望",
            raw_msg_ids=["m2"],
            current_time=clock.now("linwan"),
            elapsed_since_last_sec=10.0,
        )
    )
    assert ctx2.crisis_triggered is True
    l2d_events = [ev for ev in emitted if ev.get("event_type") == "live2d_expression"]
    assert l2d_events
    assert all(
        ev["expression"] == "concerned" and ev["crisis_safe_mode"] is True for ev in l2d_events
    )

    # Disabled bridge emits nothing
    disabled_bridge = Live2DEmotionBridge(enabled=False)
    assert disabled_bridge.build_events(
        companion_id="linwan", turn_id="x", state=CompanionState(), text="hi"
    ) == (None, None)


@pytest.mark.asyncio
async def test_proactive_scheduler_default_off_quiet_hours_promises_and_cooldown(
    tmp_path: Path,
) -> None:
    """Verify ProactiveTriggerScheduler defaults OFF, honors quiet hours, VirtualClock, & caps."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("linwan", display_name="林晚")
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)

    # Set daytime 14:00 as starting clock and seed last interaction + promise
    daytime = datetime.fromisoformat("2026-12-06T14:00:00+08:00")
    clock.set_time(daytime, session_key="linwan")
    await state_mgr.propose_and_commit(
        "linwan",
        "seed_p1",
        StateChangeProposal(
            reason="seed interaction and promise",
            last_interaction_at=daytime.isoformat(timespec="seconds"),
            add_promises=[
                PromiseItem(
                    promise_id="p_tea",
                    description="提醒用户下午喝水",
                    due_at=(daytime + timedelta(hours=2)).isoformat(timespec="seconds"),
                )
            ],
        ),
    )

    # 1. Default config MUST be strictly disabled
    default_sched = ProactiveTriggerScheduler(
        bundle_manager=bundle, state_manager=state_mgr, clock=clock
    )
    assert default_sched.enabled is False
    off_report = await default_sched.tick_once()
    assert off_report.status == "disabled"
    assert off_report.dispatched_count == 0

    # 2. Quiet hours helper handles midnight wrap-around accurately
    assert is_in_quiet_hours(datetime.fromisoformat("2026-12-06T23:30:00+08:00"), 23, 8) is True
    assert is_in_quiet_hours(datetime.fromisoformat("2026-12-07T02:15:00+08:00"), 23, 8) is True
    assert is_in_quiet_hours(datetime.fromisoformat("2026-12-07T09:00:00+08:00"), 23, 8) is False

    # 3. Enable scheduler explicitly and verify promise due trigger + cooldown + quiet hours
    dispatched: list[str] = []

    async def _on_dispatch(cand: Any) -> bool:
        dispatched.append(f"{cand.trigger_type}:{cand.companion_id}")
        return True

    sched = ProactiveTriggerScheduler(
        ProactiveConfig(
            enabled=True,
            min_idle_hours=6.0,
            min_interval_hours=4.0,
            max_proactive_per_day=2,
            quiet_hours_start=23,
            quiet_hours_end=8,
            promise_lead_minutes=30,
        ),
        bundle_manager=bundle,
        state_manager=state_mgr,
        clock=clock,
        dispatch_cb=_on_dispatch,
    )

    # Advance 1h45m -> within 30min lead window before promise due_at -> triggers promise_due
    clock.advance(6300, session_key="linwan")
    rep1 = await sched.tick_once(["linwan"])
    assert rep1.status == "ok" and rep1.dispatched_count == 1
    assert rep1.events[0].trigger_type == "promise_due"

    # Immediate second tick MUST be suppressed by min_interval_hours cooldown
    rep_cd = await sched.tick_once(["linwan"])
    assert rep_cd.dispatched_count == 0

    # Advance into midnight quiet hours (23:30) -> MUST be suppressed even after cooldown
    clock.set_time(datetime.fromisoformat("2026-12-06T23:30:00+08:00"), session_key="linwan")
    rep_quiet = await sched.tick_once(["linwan"])
    assert rep_quiet.dispatched_count == 0

    # Next morning 09:30 (>12h idle) -> triggers idle_checkin
    clock.set_time(datetime.fromisoformat("2026-12-07T09:30:00+08:00"), session_key="linwan")
    rep_morning = await sched.tick_once(["linwan"])
    assert rep_morning.dispatched_count == 1
    assert rep_morning.events[0].trigger_type == "idle_checkin"
    assert dispatched == ["promise_due:linwan", "idle_checkin:linwan"]
