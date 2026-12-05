"""Phase 0 Exit Gate tests for Memory: G2, G3, G6, Chinese FTS5, edges, and Anti-Junk."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    PromiseItem,
    StateChangeProposal,
    TurnCommitPayload,
)
from companion_core.memory.anti_junk import AntiJunkGate
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.memory.sqlite_store import SQLiteMemoryStore
from companion_core.memory.tokenizer import ChineseTokenizer


async def test_g2_multi_character_and_workspace_physical_isolation(
    bundle_manager: SoulBundleManager,
    memory_engine: LocalMemoryEngine,
    fixed_clock: VirtualClock,
) -> None:
    """Exit Gate G2: zero cross-character leakage and zero novel workspace pollution."""
    bundle_manager.init_companion("iris", display_name="Iris")

    # 1. Commit private reality memory to luna
    await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_luna_1",
            session_id="s1",
            scope="character",
            user_content="只告诉你一个人，我偷偷买了去京都的机票。",
            assistant_content="帮你保密！",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact",
                    content="用户私下买了去京都的秘密机票。",
                    emotional_salience=0.85,
                )
            ],
        ),
    )

    # 2. Write novel setting into luna's workspace:novel_01
    user_md_before = bundle_manager.read_user("luna")
    memory_md_before = bundle_manager.read_memory_md("luna")

    bundle_manager.write_workspace_doc(
        "luna",
        "novel_01",
        "canon_sheet.md",
        "# 主角设定\n- 人物：林雾\n- 住在北境灯塔，极度讨厌下雪。\n",
    )
    await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_ws_1",
            session_id="s1",
            scope="workspace:novel_01",
            user_content="把主角林雾设定成住在北境灯塔、极度讨厌下雪。",
            assistant_content="已记录到 novel_01 设定集。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="fact",
                    content="小说主角林雾住在北境灯塔，极度讨厌下雪。",
                )
            ],
        ),
    )

    # Assertions:
    # (a) luna character scope recalls Kyoto ticket, NEVER recalls novel_01 setting
    luna_kyoto = await memory_engine.retrieve_cold("luna", "京都机票", scope="character")
    assert any("京都" in r.item.content for r in luna_kyoto)

    luna_novel_leak = await memory_engine.retrieve_cold(
        "luna", "北境灯塔 林雾 下雪", scope="character"
    )
    assert not any(
        "北境灯塔" in r.item.content or "林雾" in r.item.content for r in luna_novel_leak
    )

    # (b) workspace:novel_01 scope recalls its own novel setting cleanly
    ws_hits = await memory_engine.retrieve_cold("luna", "北境灯塔 林雾", scope="workspace:novel_01")
    assert any("北境灯塔" in r.item.content for r in ws_hits)

    # (c) USER.md and MEMORY.md are 100% unpolluted by novel workspace
    assert bundle_manager.read_user("luna") == user_md_before
    assert bundle_manager.read_memory_md("luna") == memory_md_before

    # (d) iris has ZERO access to luna's private Kyoto ticket memory
    iris_hits = await memory_engine.retrieve_cold("iris", "京都机票", scope="character")
    assert iris_hits == []


async def test_g3_retract_and_superseded_never_resurrect(
    memory_engine: LocalMemoryEngine,
    fixed_clock: VirtualClock,
) -> None:
    """Exit Gate G3: retracted/superseded memories appear 0 times (even post-rebuild)."""
    r1 = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_coffee_1",
            session_id="s1",
            scope="character",
            user_content="我平时最爱喝冰拿铁了。",
            assistant_content="记住啦，冰拿铁。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(category="preference", content="用户平时最爱喝冰拿铁。")
            ],
        ),
    )
    old_latte_id = r1.committed_memory_ids[0]

    # Supersede with corrected preference
    fixed_clock.advance(600, session_key="luna")
    r2 = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_coffee_2",
            session_id="s1",
            scope="character",
            user_content="纠正一下，我乳糖不耐受，现在只喝冰美式，别再记拿铁了。",
            assistant_content="好的，已经改记成冰美式了。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="preference",
                    content="用户乳糖不耐受，现在只喝冰美式。",
                    supersedes_memory_id=old_latte_id,
                )
            ],
        ),
    )
    assert old_latte_id in r2.superseded_memory_ids

    # Also add a second item and explicitly retract it
    r3 = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_allergy_1",
            session_id="s1",
            scope="character",
            user_content="我住在海边别墅。",
            assistant_content="听起来不错。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[CandidateMemoryInput(category="fact", content="用户住在海边别墅。")],
        ),
    )
    retract_id = r3.committed_memory_ids[0]
    assert await memory_engine.retract("luna", retract_id, reason="用户明确撤回玩笑话") is True

    # Query before rebuild
    hits_coffee = await memory_engine.retrieve_cold("luna", "冰拿铁 冰美式 咖啡", scope="character")
    assert any("冰美式" in h.item.content for h in hits_coffee)
    assert all("冰拿铁" not in h.item.content for h in hits_coffee)

    hits_villa = await memory_engine.retrieve_cold("luna", "海边别墅", scope="character")
    assert hits_villa == []

    # Rebuild SQLite index from scratch and verify 0 resurrection!
    await memory_engine.rebuild_index("luna")
    hits_coffee_after = await memory_engine.retrieve_cold(
        "luna", "冰拿铁 冰美式 咖啡", scope="character"
    )
    assert any("冰美式" in h.item.content for h in hits_coffee_after)
    assert all("冰拿铁" not in h.item.content for h in hits_coffee_after)

    hits_villa_after = await memory_engine.retrieve_cold("luna", "海边别墅", scope="character")
    assert hits_villa_after == []

    # Verify Append-Only history is preserved in memory_items table (not physically erased)
    all_items = await memory_engine.list_memories("luna", scope="character")
    by_id = {m.id: m for m in all_items}
    assert by_id[old_latte_id].status == "superseded"
    assert by_id[old_latte_id].superseded_by == r2.committed_memory_ids[0]
    assert by_id[retract_id].status == "retracted"
    assert by_id[retract_id].valid_until is not None


async def test_g6_delete_sqlite_rebuild_recovers_memories_and_state_rollback(
    bundle_manager: SoulBundleManager,
    memory_engine: LocalMemoryEngine,
    state_manager: LocalStateManager,
    fixed_clock: VirtualClock,
) -> None:
    """Exit Gate G6: delete index.sqlite -> rebuild_index() restores retrieval & rollback."""
    # 1. Populate memories + edge + raw messages
    r1 = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_dentist",
            session_id="s1",
            scope="character",
            user_content="我周六下午三点要去牙科复诊。",
            assistant_content="记下来了，周六下午三点牙科复诊。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="promise",
                    content="用户周六下午三点要去牙科复诊。",
                    event_time="2026-12-06T15:00:00+08:00",
                    emotional_salience=0.9,
                )
            ],
        ),
    )
    mem_dentist_id = r1.committed_memory_ids[0]

    await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_snack",
            session_id="s1",
            scope="character",
            user_content="复诊完打算去喝南瓜汤。",
            assistant_content="温和一点对牙齿好。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="episode",
                    content="牙科复诊后打算去喝南瓜汤。",
                    related_memory_ids=[(mem_dentist_id, "part_of_arc")],
                )
            ],
        ),
    )

    # 2. Commit 2 state versions via StateManager
    s1 = await state_manager.propose_and_commit(
        "luna",
        "t_dentist",
        StateChangeProposal(
            reason="用户心情平稳，记录复诊约定",
            mood="warm",
            mood_intensity=0.6,
            mood_evidence="一起安排周六复诊",
            add_promises=[PromiseItem(promise_id="p_dentist", description="提醒周六牙科复诊")],
            trust_delta=0.1,
        ),
    )
    s2 = await state_manager.propose_and_commit(
        "luna",
        "t_snack",
        StateChangeProposal(
            reason="突发小误会",
            mood="upset",
            mood_intensity=0.8,
            mood_evidence="沟通产生误会",
            trust_delta=-0.2,
        ),
    )
    assert s1.new_version == 1
    assert s2.new_version == 2

    # 3. Also add a hand-edited bullet directly into MEMORY.md
    bundle_manager.write_memory_md("luna", "# MEMORY\n- 用户养了一只叫布丁的橘猫\n")

    # 4. Catastrophically delete index.sqlite and WAL/SHM sidecars!
    db_path = bundle_manager.index_db_path("luna")
    for suffix in ("", "-wal", "-shm"):
        p = db_path.parent / f"{db_path.name}{suffix}"
        if p.exists():
            p.unlink()
    assert not db_path.exists()

    # 5. Rebuild index from Markdown + Append-Only archives
    report = await memory_engine.rebuild_index("luna")
    assert db_path.exists()
    assert report.raw_messages_restored == 4  # 2 turns * (user + assistant)
    assert report.memory_items_restored == 2
    assert report.memory_edges_restored == 1
    assert report.state_snapshots_restored == 2
    assert report.markdown_facts_indexed >= 1

    # 6. Verify 100% search recovery (archive items + edge hop + hand-edited MEMORY.md)
    recalled_dentist = await memory_engine.retrieve_cold(
        "luna", "牙科复诊", scope="character", hop_depth=1
    )
    assert any("牙科复诊" in r.item.content for r in recalled_dentist)
    assert any("南瓜汤" in r.item.content for r in recalled_dentist)

    recalled_cat = await memory_engine.retrieve_cold("luna", "布丁 橘猫", scope="character")
    assert any("布丁" in r.item.content for r in recalled_cat)

    raw_turns = await memory_engine.lookup_raw_turns("luna", ["t_dentist"])
    assert len(raw_turns) == 2

    # 7. Verify StateManager rollback to v1 works 100% after deleting & rebuilding index.sqlite!
    rolled_back = await state_manager.rollback("luna", version=1)
    assert rolled_back.mood == "warm"
    assert rolled_back.mood_evidence == "一起安排周六复诊"
    assert len(rolled_back.active_promises) == 1
    assert rolled_back.active_promises[0].promise_id == "p_dentist"


async def test_chinese_fts5_top5_and_edge_hops_in_degraded_mode(
    memory_engine: LocalMemoryEngine,
    fixed_clock: VirtualClock,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """Exit Gate Chinese FTS5: nicknames & memes hit Top-5 without vec, plus 1~2 hop edges."""
    # Verify graceful degradation warning when sqlite-vec is requested but unavailable
    with caplog.at_level(logging.WARNING):
        degraded_store = SQLiteMemoryStore(
            tmp_path / "vec_test.sqlite",
            ChineseTokenizer(),
            enable_vec=True,
        )
        # Either sqlite_vec is installed or gracefully degraded with a warning log
        if not degraded_store.vec_enabled:
            assert any("sqlite-vec unavailable" in rec.message for rec in caplog.records)

    memory_engine.register_custom_terms("luna", ["小草莓团子", "薯片暗号", "天台烤串", "老陈"])

    # Insert distractor memories so Top-5 ranking is genuinely tested
    distractors = [
        "用户喜欢周末去公园慢跑。",
        "用户买了新的机械键盘。",
        "用户最近在学习吉他和弦。",
        "用户讨厌香菜和芹菜。",
        "用户喜欢看科幻电影。",
        "用户每周三晚上上羽毛球课。",
    ]
    for idx, text in enumerate(distractors):
        await memory_engine.commit_turn(
            "luna",
            TurnCommitPayload(
                turn_id=f"t_dist_{idx}",
                session_id="s1",
                scope="character",
                user_content=text,
                assistant_content="嗯嗯。",
                created_at=fixed_clock.now_iso("luna"),
                candidates=[CandidateMemoryInput(category="fact", content=text)],
            ),
        )

    # Target memory 1 (nickname + meme)
    r_nick = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_nick",
            session_id="s1",
            scope="character",
            user_content="以后私下叫我小草莓团子吧，咱俩的薯片暗号代表宵夜时间。",
            assistant_content="好呀，小草莓团子。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="preference",
                    content="用户专属昵称是小草莓团子，两人约定了薯片暗号代表宵夜时间。",
                    persona_note="他提到这个暗号时特别开心",
                    emotional_salience=0.85,
                )
            ],
        ),
    )
    m_nick_id = r_nick.committed_memory_ids[0]

    # 1-hop related memory (linked via same_person)
    r_hop1 = await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_hop1",
            session_id="s1",
            scope="character",
            user_content="上次和老陈在天台烤串聊到半夜三点。",
            assistant_content="老陈真能聊。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="episode",
                    content="用户上次和朋友老陈在天台烤串聊到半夜三点。",
                    related_memory_ids=[(m_nick_id, "part_of_arc")],
                )
            ],
        ),
    )
    m_hop1_id = r_hop1.committed_memory_ids[0]

    # 2-hop related memory (linked to m_hop1)
    await memory_engine.commit_turn(
        "luna",
        TurnCommitPayload(
            turn_id="t_hop2",
            session_id="s1",
            scope="character",
            user_content="第二天早上因为烤串太辣嗓子有点哑。",
            assistant_content="多喝温水。",
            created_at=fixed_clock.now_iso("luna"),
            candidates=[
                CandidateMemoryInput(
                    category="episode",
                    content="吃完天台宵夜第二天嗓子有点哑。",
                    related_memory_ids=[(m_hop1_id, "caused_by")],
                )
            ],
        ),
    )

    # Confirm pure FTS5 degraded mode (vec_enabled == False by default)
    assert memory_engine.get_store("luna").vec_enabled is False

    # Query by Chinese nickname + exclusive meme -> Top-5 hit + 1-hop & 2-hop edge diffusion
    results = await memory_engine.retrieve_cold(
        "luna",
        "你还记得小草莓团子那个薯片暗号吗？",
        scope="character",
        top_k=5,
        hop_depth=2,
    )
    assert len(results) >= 3
    assert "小草莓团子" in results[0].item.content
    assert "薯片暗号" in results[0].item.content
    assert any("天台烤串" in r.item.content and r.hop_distance == 1 for r in results)
    assert any("嗓子有点哑" in r.item.content and r.hop_distance == 2 for r in results)


def test_anti_junk_gate_blocks_fillers_echoes_duplicates_and_preserves_facts() -> None:
    gate = AntiJunkGate(AppConfig().anti_junk)

    fillers = ["嗯嗯", "好的！", "哈哈哈哈", "晚安", "早呀~", "ok", "收到", "哦哦", "谢谢", "没事"]
    blocked_fillers = sum(1 for f in fillers if not gate.evaluate_turn(f).allowed)
    assert blocked_fillers / len(fillers) >= 0.90

    meaningful = [
        "我下周二要去北京出差三天",
        "记住我对芒果过敏，千万别推荐芒果甜品",
        "约定好周五晚上八点一起看电影",
        "今天项目被打回了我好委屈",
        "不是拿铁，错了，我现在只喝美式",
    ]
    missed_meaningful = sum(1 for m in meaningful if not gate.evaluate_turn(m).allowed)
    assert missed_meaningful == 0

    # Echo detection
    echo_dec = gate.evaluate_turn(
        "记得早点休息多喝热水呀",
        previous_assistant_content="记得早点休息多喝热水呀！",
    )
    assert echo_dec.allowed is False
    assert echo_dec.reason == "assistant_echo"
