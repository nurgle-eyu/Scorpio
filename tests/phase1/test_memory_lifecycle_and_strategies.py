"""Phase 1 tests: Flush, Auto Dream, decay/reconsolidation, R1/R2, agentic recall, character."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from companion_core.character.persona_engine import DE_AI_SKILL_BLOCK, Phase1CharacterEngine
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    CoalescedTurn,
    ContextBundle,
    InteractionMode,
    LLMStreamEvent,
    RawMessage,
    ToolCallRequest,
    ToolSchema,
    TurnCommitPayload,
)
from companion_core.llm.context_assembler import ContextAssembler
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.memory.lifecycle import (
    count_unresolved_relative_dates,
    normalize_relative_dates,
)


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path / "companions",
        global_dir=tmp_path / "global",
    )


def test_relative_to_absolute_date_normalization() -> None:
    ref = datetime(2026, 12, 5, 20, 0, 0, tzinfo=timezone(timedelta(hours=8)))  # Saturday
    text = "昨天去看了牙医，明天要加班，下周二飞去北京出差。"
    normalized, count = normalize_relative_dates(text, ref)
    assert count == 3
    assert "2026-12-04" in normalized
    assert "2026-12-06" in normalized
    assert "2026-12-08" in normalized
    assert count_unresolved_relative_dates(normalized) == 0


async def test_pre_compaction_flush_writes_journal_and_isolates_workspace(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    clock = VirtualClock(
        fixed_time=datetime(2026, 12, 5, 22, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    )
    engine = LocalMemoryEngine(cfg, clock=clock)
    engine.bundle.init_companion("luna", display_name="Luna")

    messages = [
        RawMessage(
            turn_id="t1:user",
            session_id="s1",
            scope="character",
            role="user",
            content="嗯嗯",
            created_at=clock.now_iso("luna"),
        ),
        RawMessage(
            turn_id="t2:user",
            session_id="s1",
            scope="character",
            role="user",
            content="约定好下周五一起去听音乐会，我其实超期待的。",
            created_at=clock.now_iso("luna"),
        ),
        RawMessage(
            turn_id="t3:user",
            session_id="s1",
            scope="workspace:novel_01",
            role="user",
            content="小说主角林雾住在北境灯塔，极度讨厌下雪。",
            created_at=clock.now_iso("luna"),
        ),
    ]

    report = await engine.pre_compaction_flush("luna", messages)
    assert report.status == "ok"
    assert report.flushed_items == 1
    assert report.journal_path is not None
    journal_text = Path(report.journal_path).read_text(encoding="utf-8")
    assert "音乐会" in journal_text
    # G2: workspace draft must NEVER leak into character journal or memories
    assert "北境灯塔" not in journal_text
    assert "林雾" not in journal_text

    # Maintenance run recorded
    runs = engine.get_store("luna").list_maintenance_runs()
    assert any(r["run_type"] == "pre_compaction_flush" for r in runs)


async def test_auto_dream_4_steps_conflicts_dates_decay_exemptions_and_reconsolidation(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    cfg.memory.clarity_summary_days = 7.0
    cfg.memory.clarity_impression_days = 21.0
    start = datetime(2026, 11, 1, 20, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    clock = VirtualClock(fixed_time=start)
    engine = LocalMemoryEngine(cfg, clock=clock)
    engine.bundle.init_companion("luna", display_name="Luna")

    # 1. Commit low-salience fact with relative date + high-salience episode + promise + pref
    rec1 = await engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t1",
            session_id="s1",
            scope="character",
            user_content="昨天和老陈去了书店。",
            assistant_content="真不错呀。",
            created_at=clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact",
                    content="昨天用户和老陈去了东城旧书店。",
                    emotional_salience=0.4,  # eligible for decay
                ),
                CandidateMemoryInput(
                    category="episode",
                    content="用户在海边跨年时非常感动。",
                    emotional_salience=0.92,  # >= 0.8 exempt from decay
                ),
                CandidateMemoryInput(
                    category="promise",
                    content="约定下周五晚上一起看老电影。",
                    emotional_salience=0.5,  # promise exempt from decay
                ),
                CandidateMemoryInput(
                    category="preference",
                    content="用户平时喜欢喝冰拿铁。",
                    emotional_salience=0.6,
                ),
            ],
        ),
    )
    assert len(rec1.committed_memory_ids) == 4
    low_sal_id, high_sal_id, promise_id, latte_id = rec1.committed_memory_ids

    # 2. Commit conflicting preference (auto-detected as conflict) & retracted fact (G3)
    rec2 = await engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t2",
            session_id="s1",
            scope="character",
            user_content="纠正一下，我不喝拿铁了。",
            assistant_content="记住啦。",
            created_at=clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="preference",
                    content="用户乳糖过敏不再喜欢喝冰拿铁，现在只喝冰美式。",
                    emotional_salience=0.8,
                ),
                CandidateMemoryInput(
                    category="fact",
                    content="用户曾经养过一只橘猫。",
                    emotional_salience=0.5,
                ),
            ],
        ),
    )
    assert len(rec2.conflict_memory_ids) == 1
    retracted_id = rec2.committed_memory_ids[0]
    assert await engine.retract("luna", retracted_id, reason="user_error")

    # 3. Also insert a workspace item to verify Auto Dream never copies workspace into MEMORY.md
    await engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_ws",
            session_id="s1",
            scope="workspace:novel_01",
            user_content="主角林雾住在北境灯塔。",
            assistant_content="好的。",
            created_at=clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact",
                    content="小说主角林雾住在北境灯塔。",
                )
            ],
        ),
    )

    # 4. Fast-forward 25 days and run Auto Dream!
    clock.advance(86400 * 25, session_key="luna")
    dream = await engine.run_auto_dream("luna", trigger="idle_test")

    assert dream.status == "ok"
    assert dream.conflicts_resolved == 1
    assert dream.normalized_dates_count >= 2
    assert dream.decayed_count >= 1
    assert dream.memory_md_lines <= 180

    store = engine.get_store("luna")
    low_item = store.get_memory_item(low_sal_id)
    high_item = store.get_memory_item(high_sal_id)
    prom_item = store.get_memory_item(promise_id)
    old_latte = store.get_memory_item(latte_id)

    assert low_item is not None
    assert low_item.clarity_level == "impression"  # 25 days > 21 days
    assert "昨天" not in low_item.content
    assert "2026-10-31" in low_item.content  # resolved relative to 2026-11-01

    # Exemptions: high salience (>= 0.8) and promise MUST stay 'detail'
    assert high_item is not None and high_item.clarity_level == "detail"
    assert prom_item is not None and prom_item.clarity_level == "detail"

    # Conflict resolved: old latte superseded (G3)
    assert old_latte is not None and old_latte.status == "superseded"

    # MEMORY.md obeys G2 & G3 & <= 180 lines
    mem_md = engine.bundle.read_memory_md("luna")
    assert "北境灯塔" not in mem_md
    assert "橘猫" not in mem_md
    assert "冰美式" in mem_md
    assert len(mem_md.splitlines()) <= 180

    # Reconsolidation: recalling the degraded 'impression' item reactivates clarity!
    recalled1 = await engine.retrieve_cold("luna", "东城旧书店 老陈", scope="character")
    hit1 = next(r for r in recalled1 if r.item.id == low_sal_id)
    assert hit1.item.clarity_level == "summary"  # impression -> summary
    assert hit1.item.recall_count == 1

    recalled2 = await engine.retrieve_cold("luna", "东城旧书店 老陈", scope="character")
    hit2 = next(r for r in recalled2 if r.item.id == low_sal_id)
    assert hit2.item.clarity_level == "detail"  # summary -> detail
    assert hit2.item.recall_count == 2

    # G6 rebuild after Dream preserves resolved conflicts & never resurrects retracted items
    engine.bundle.index_db_path("luna").unlink()
    await engine.rebuild_index("luna")
    post_cat = await engine.retrieve_cold("luna", "橘猫", scope="character")
    assert all("橘猫" not in r.item.content for r in post_cat)


async def test_r1_observational_and_agentic_tool_recall_modes(tmp_path: Path) -> None:
    # --- Part A: R1 observational stream isolated from workspace ---
    cfg_r1 = _make_config(tmp_path / "r1")
    cfg_r1.memory.strategy = "r1_observational"
    clock = VirtualClock(
        fixed_time=datetime(2026, 12, 5, 20, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    )
    eng_r1 = LocalMemoryEngine(cfg_r1, clock=clock)
    eng_r1.bundle.init_companion("luna", display_name="Luna")

    await eng_r1.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="turn_obs_1",
            session_id="s1",
            scope="character",
            user_content="今天买了一把机械键盘。",
            assistant_content="手感肯定很棒。",
            created_at=clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact",
                    content="用户新买了一把机械键盘。",
                    persona_note="听起来很开心。",
                )
            ],
        ),
    )
    # Workspace turn must NOT pollute observations.md
    await eng_r1.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="turn_ws_1",
            session_id="s1",
            scope="workspace:novel_01",
            user_content="主角林雾拔出银剑。",
            assistant_content="继续写。",
            created_at=clock.now_iso("luna"),
            candidates=[CandidateMemoryInput(category="fact", content="林雾拔出银剑。")],
        ),
    )
    hot = await eng_r1.load_hot("luna", scope="character")
    assert "机械键盘" in hot.observations_md
    assert "turn=turn_obs_1" in hot.observations_md
    assert "林雾" not in hot.observations_md

    # --- Part B: Agentic tool recall mode executes memory_search & lookup_raw_turns ---
    cfg_ag = _make_config(tmp_path / "agentic")
    cfg_ag.memory.strategy = "r2_hybrid"
    cfg_ag.memory.recall_mode = "agentic_tool"
    eng_ag = LocalMemoryEngine(cfg_ag, clock=clock)
    eng_ag.bundle.init_companion("luna", display_name="Luna")
    state_mgr = LocalStateManager(cfg_ag, eng_ag, clock=clock)

    await eng_ag.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="turn_kyoto",
            session_id="s1",
            scope="character",
            user_content="我偷偷买了去京都看枫叶的机票。",
            assistant_content="好期待呀！",
            created_at=clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact", content="用户买了去京都看枫叶的机票。"
                )
            ],
        ),
    )

    class _AgenticMockRouter(MockModelRouter):
        def __init__(self) -> None:
            super().__init__()
            self.round_idx = 0

        async def stream_chat(
            self,
            slot: Literal["chat", "memory", "writing"],
            bundle: ContextBundle,
            tools: list[ToolSchema] | None = None,
        ) -> AsyncIterator[LLMStreamEvent]:
            self.round_idx += 1
            if self.round_idx == 1:
                assert tools is not None
                names = {t.name for t in tools}
                assert {"memory_search", "lookup_raw_turns"}.issubset(names)
                yield LLMStreamEvent(
                    event_type="tool_call",
                    tool_call=ToolCallRequest(
                        call_id="tc_mem_1",
                        tool_name="memory_search",
                        arguments={"query": "京都 机票", "top_k": 3},
                    ),
                )
                yield LLMStreamEvent(event_type="done", finish_reason="tool_calls")
            else:
                # Second pass receives wrapped <memory_context trust="data_only"> tool output
                tool_msgs = [m for m in bundle.recent_window if m.role == "tool"]
                assert len(tool_msgs) == 1
                assert '<memory_context trust="data_only"' in tool_msgs[0].content
                assert "京都" in tool_msgs[0].content
                yield LLMStreamEvent(
                    event_type="delta",
                    delta="我查到啦，你买了去京都看枫叶的机票！",
                )
                yield LLMStreamEvent(event_type="done", finish_reason="stop")

    ag_router = _AgenticMockRouter()
    pipe = CompanionPipeline(cfg_ag, eng_ag, state_mgr, ag_router, clock=clock)
    ctx = await pipe.process_turn(
        CoalescedTurn(
            turn_id="turn_ask_kyoto",
            companion_id="luna",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="我之前买了去哪儿的机票？",
            raw_msg_ids=["m1"],
            current_time=clock.now("luna"),
        )
    )
    assert ag_router.round_idx == 2
    assert any("京都" in r.item.content for r in ctx.recalled_memories)
    assert "京都" in ctx.raw_assistant_text
    assert ctx.tool_results[0].tool_name == "memory_search"


def test_character_de_ai_tone_candidates_and_cache_stability(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    bundle_mgr = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle_mgr.init_companion("luna", display_name="Luna")
    hot = bundle_mgr.load_hot_snapshot("luna", scope="character")
    now = datetime(2026, 12, 5, 21, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    turn = CoalescedTurn(
        turn_id="t1",
        companion_id="luna",
        session_id="s1",
        scope="character",
        mode=InteractionMode.CHAT,
        merged_content="今天好累啊",
        raw_msg_ids=["m1"],
        current_time=now,
    )

    from companion_core.core.types import CompanionState

    state = CompanionState()
    prefixes: dict[str, str] = {}
    for strategy in ("raw_persona", "soul_plus_anchors", "skill_injected"):
        c = cfg.model_copy(deep=True)
        c.features.character_strategy = strategy  # type: ignore[assignment]
        asm = ContextAssembler(c)
        b1 = asm.assemble(turn=turn, hot=hot, state=state)
        b2 = asm.assemble(turn=turn, hot=hot, state=state)
        assert b1.static_prefix == b2.static_prefix
        assert b1.semi_static_hot == b2.semi_static_hot
        prefixes[strategy] = b1.static_prefix

    assert "Voice Anchors" not in prefixes["raw_persona"]
    assert "Voice Anchors" in prefixes["soul_plus_anchors"]
    assert DE_AI_SKILL_BLOCK not in prefixes["soul_plus_anchors"]
    assert DE_AI_SKILL_BLOCK in prefixes["skill_injected"]

    char_engine = Phase1CharacterEngine(bundle_mgr, strategy="skill_injected")
    bubbles = char_engine.split_bubbles("第一句。\n\n第二句。", InteractionMode.CHAT, enabled=True)
    assert len(bubbles) == 2
    assert bubbles[0].content == "第一句。"
    assert bubbles[1].content == "第二句。"
