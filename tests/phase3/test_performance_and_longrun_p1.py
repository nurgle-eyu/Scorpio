"""Phase 3 tests: Local sync path latency benchmark (P95 <= 80ms) and 100-turn P1 regression."""

from __future__ import annotations

import math
import time
from pathlib import Path

import pytest

from companion_core.character.engine import Phase2CharacterEngine
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    ChatMessage,
    CoalescedTurn,
    InteractionMode,
    TurnCommitPayload,
    TurnContext,
)
from companion_core.eval.user_simulator import run_longrun_suite
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.safety.crisis_guard import MentalCrisisGuardMiddleware
from companion_core.safety.memory_guard import PromptInjectionGuard


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * pct / 100.0) - 1))
    return ordered[idx]


@pytest.mark.asyncio
async def test_local_sync_path_p95_under_80ms(tmp_path: Path) -> None:
    """Benchmark local synchronous path (route + guard + hot + SQLite FTS5/edge + assemble).

    Exit Gate requirement (docs/02 & docs/03): excluding external LLM/Embedding network calls,
    local sync path P95 MUST be <= 80ms.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.models.embedding.enabled = False
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("bench_luna", display_name="林晚")
    bundle.write_user(
        "bench_luna",
        "# USER\n- 称呼：阿宁 / 小橘子\n- 偏好：喜欢喝桂花乌龙，对海鲜轻微过敏。\n",
    )
    router = MockModelRouter()
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock, model_router=router)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)
    char_eng = Phase2CharacterEngine(cfg, bundle)
    crisis = MentalCrisisGuardMiddleware(enabled=True)
    pipeline = CompanionPipeline(
        cfg,
        memory,
        state_mgr,
        router,
        clock=clock,
        character_engine=char_eng,
        crisis_guard=crisis,
    )

    # Populate 60 realistic memories + relation edges + recent turns to simulate steady-state DB
    prev_mem_id: str | None = None
    for i in range(60):
        now_iso = clock.now_iso("bench_luna")
        receipt = await memory.commit_turn(
            "bench_luna",
            TurnCommitPayload(
                turn_id=f"seed_t{i}",
                session_id="bench_sess",
                scope="character",
                user_content=f"第{i}次记录：我和小李去了城南咖啡馆聊项目进度，喝了桂花乌龙。",
                assistant_content="听起来聊得挺顺。",
                created_at=now_iso,
                candidates=[
                    CandidateMemoryInput(
                        category="episode" if i % 2 == 0 else "fact",
                        content=f"第{i}天用户与朋友小李在城南老书店旁咖啡馆讨论项目并喝桂花乌龙",
                        persona_note="提到小李时语气很放松",
                        emotional_salience=0.65,
                        related_memory_ids=[(prev_mem_id, "same_person")] if prev_mem_id else [],
                    )
                ],
                skip_anti_junk=True,
            ),
        )
        if receipt.committed_memory_ids:
            prev_mem_id = receipt.committed_memory_ids[0]
        clock.advance(120, session_key="bench_luna")

    queries = [
        "刚刚在路上又碰到小李了，顺便想喝杯桂花乌龙",
        "你还记得我之前说对什么过敏吗？",
        "今天加班到九点才下楼，感觉脑子转不动了",
        "周末打算再去城南老书店逛逛，顺便买点咖啡豆",
        "昨晚睡得不太好，今天有点提不起劲",
    ]

    async def _run_sync_stages(idx: int, text: str) -> None:
        turn = CoalescedTurn(
            turn_id=f"bench_run_{idx}",
            companion_id="bench_luna",
            session_id="bench_sess",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content=text,
            raw_msg_ids=[f"m_{idx}"],
            current_time=clock.now("bench_luna"),
            elapsed_since_last_sec=600.0,
        )
        ctx = TurnContext(turn=turn)
        await crisis.on_route_and_guard(ctx)
        ctx.hot_snapshot = await memory.load_hot(turn.companion_id, turn.scope)
        ctx.state = await state_mgr.get_current(turn.companion_id)
        ctx.recalled_memories = await memory.retrieve_cold(
            turn.companion_id,
            turn.merged_content,
            scope=turn.scope,
            top_k=cfg.memory.cold_top_k,
            hop_depth=cfg.memory.edge_hop_depth,
        )
        recent_raw = await memory.get_recent_messages(
            turn.companion_id,
            scope=turn.scope,
            session_id=turn.session_id,
            limit=cfg.memory.recent_window_turns * 2,
        )
        constant_lore = char_eng.get_constant_lore(
            turn.companion_id, token_budget=cfg.character.lorebook_token_budget
        )
        matched_lore = char_eng.match_lorebook(
            turn.companion_id,
            turn.merged_content,
            token_budget=cfg.character.lorebook_token_budget,
            recent_texts=[m.content for m in recent_raw],
        )
        recent_msgs = [
            ChatMessage(role=m.role, content=m.content, turn_id=m.turn_id) for m in recent_raw
        ]
        rep = char_eng.anti_repetition.assess(turn.companion_id, turn.session_id)
        PromptInjectionGuard.detect_suspicious_memories(ctx.recalled_memories)
        ctx.context_bundle = pipeline.assembler.assemble(
            turn=turn,
            hot=ctx.hot_snapshot,
            state=ctx.state,
            recalled_memories=ctx.recalled_memories,
            recent_messages=recent_msgs,
            constant_lore=constant_lore,
            triggered_lore=matched_lore,
            dynamic_hints=rep.diversity_hint or "",
        )
        assert ctx.context_bundle.static_prefix
        assert ctx.context_bundle.semi_static_hot

    # Warm up Jieba & SQLite page cache once (not counted in steady-state latency)
    await _run_sync_stages(0, queries[0])

    samples_ms: list[float] = []
    for i in range(40):
        q = queries[i % len(queries)]
        t0 = time.perf_counter()
        await _run_sync_stages(i + 1, q)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)

    p50 = _percentile(samples_ms, 50)
    p95 = _percentile(samples_ms, 95)
    p99 = _percentile(samples_ms, 99)
    assert p95 <= 80.0, (
        f"Local sync path P95={p95:.2f}ms exceeded 80ms budget "
        f"(P50={p50:.2f}ms, P99={p99:.2f}ms)."
    )


@pytest.mark.asyncio
async def test_100_turn_closed_loop_regression_satisfies_p1(tmp_path: Path) -> None:
    """Run a 100-turn closed-loop evaluation (with Flushes & Auto Dreams) and verify P1 gates."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.models.embedding.enabled = False

    report = await run_longrun_suite(
        cfg,
        turns_per_persona=100,
        personas=["daily_confidant", "creative_switcher"],
    )

    assert len(report.personas) == 2
    for persona in report.personas:
        assert persona.turns_executed == 100
        assert persona.flush_runs >= 2
        assert persona.dream_runs >= 2
        assert persona.memory_md_lines <= 180
        assert persona.expired_relative_date_ratio <= 0.02
        assert persona.anti_junk_filter_rate >= 0.85
        assert persona.ai_tone.flagged_rate <= 0.05
        assert persona.ai_tone.repetition_rate <= 0.10
        assert persona.workspace_pollution_count == 0
        assert persona.retracted_resurrection_count == 0
        assert persona.cache_prefix_stable_ratio == 1.0
    assert report.max_memory_md_lines <= 180
    assert report.total_workspace_pollution == 0
    assert report.total_retracted_resurrections == 0
