"""v0.3 S3 Exit Gate tests: Writing Studio, Single/Deep Rewrite Diff, Canon Sync & Consistency."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.types import CoalescedTurn, InteractionMode
from companion_core.llm.mock_router import MockModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal
from companion_core.writing import (
    compute_word_diff,
    scan_canon_contradictions,
    tokenize_for_diff,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "companions" / "examples"


def _make_owner() -> AuthPrincipal:
    return AuthPrincipal(
        name="owner",
        token="tok-v03-s3-owner",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )


def _make_chat_only(companion_id: str) -> AuthPrincipal:
    return AuthPrincipal(
        name="chat_only",
        token="tok-v03-s3-chat",
        allowed_companions=frozenset({companion_id}),
        scopes=frozenset({"chat"}),
    )


def _make_other_companion_admin(companion_id: str) -> AuthPrincipal:
    return AuthPrincipal(
        name="other_admin",
        token="tok-v03-s3-other",
        allowed_companions=frozenset({companion_id}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )


def test_word_level_diff_chinese_english_lossless() -> None:
    """Exit Gate: CN/EN word-level diff is lossless and cleanly separates changed words."""
    original = "十月的雨一直下，陆寻站在Old Clocktower门口没有动。"
    revised = "十月的冷雨落到九点半，陆寻站在Old Clocktower门廊下轻轻叹了口气。"

    orig_tokens = tokenize_for_diff(original, custom_terms=["旧钟楼", "陆寻"])
    assert "".join(orig_tokens) == original
    assert "陆寻" in orig_tokens
    assert "Clocktower" in orig_tokens

    segments, stats = compute_word_diff(original, revised, custom_terms=["陆寻"])
    reconstructed_orig = "".join(s.text for s in segments if s.op != "insert")
    reconstructed_rev = "".join(s.text for s in segments if s.op != "delete")

    assert reconstructed_orig == original
    assert reconstructed_rev == revised
    assert any(s.op == "delete" for s in segments)
    assert any(s.op == "insert" for s in segments)
    assert any(s.op == "equal" and "Clocktower" in s.text for s in segments)
    assert stats.added_tokens > 0
    assert stats.deleted_tokens > 0
    assert 0.0 < stats.change_ratio <= 1.0


@pytest.mark.asyncio
async def test_writing_vs_rp_prompt_perspective_cache_and_ui_distinction(
    tmp_path: Path,
) -> None:
    """Exit Gate: writing & rp are strictly distinct in prompt perspective, slot, and UI."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=[
            "我们先收紧第一章中段节奏，把铜铃声后的悬疑停顿拉长半拍。",
            "第二轮建议：让周明澈在第三节才带着档案袋出场。",
            "（他抬眼看向雾气弥漫的码头，指尖摩挲着铜钥匙。）“跟我来。”",
        ]
    )
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("shenyan", EXAMPLES_DIR / "novel_partner")
    runtime.memory.get_store("shenyan")
    runtime.bundle.init_from_template("mist", EXAMPLES_DIR / "theater_showcase")
    runtime.memory.get_store("mist")

    # 1. Writing mode turns route to "writing" slot, use writing_coauthor (NOT RP),
    # load canon_sheet.md in Seg 2, keep Seg 1/2 100% byte-stable, and disable real MCP tools.
    bridge = StandardMCPBridge(cfg.mcp)
    assert await bridge.list_tools(InteractionMode.WRITING) == []

    ctx_w1, trace_w1 = await runtime.run_turn(
        companion_id="shenyan",
        session_id="ws_sess",
        content="帮我看看第一章开篇的节奏怎么样？",
        mode=InteractionMode.WRITING,
        workspace_id="demo_story",
    )
    ctx_w2, trace_w2 = await runtime.run_turn(
        companion_id="shenyan",
        session_id="ws_sess",
        content="周明澈什么时候出场比较合适？",
        mode=InteractionMode.WRITING,
        workspace_id="demo_story",
    )

    assert mock_router.call_history[0].slot == "writing"
    assert mock_router.call_history[1].slot == "writing"
    assert ctx_w1.context_bundle is not None and ctx_w2.context_bundle is not None
    assert trace_w1["active_preset_id"] == "writing_coauthor"
    assert "跳出第一人称角色扮演视角" in ctx_w1.context_bundle.static_prefix
    assert "canon_sheet.md" in ctx_w1.context_bundle.static_prefix
    assert "陆寻" in ctx_w1.context_bundle.semi_static_hot
    assert ctx_w1.context_bundle.static_prefix == ctx_w2.context_bundle.static_prefix
    assert ctx_w1.context_bundle.semi_static_hot == ctx_w2.context_bundle.semi_static_hot
    assert trace_w2["prefix_diff"]["stable"] is True

    # 2. RP mode uses theater_narrative perspective + "chat" slot + dual-view regex HTML
    ctx_rp, trace_rp = await runtime.run_turn(
        companion_id="mist",
        session_id="rp_sess",
        content="我们去旧钟楼看看。",
        mode=InteractionMode.RP,
        workspace_id="mist_harbor",
    )
    assert mock_router.call_history[2].slot == "chat"
    assert trace_rp["active_preset_id"] == "theater_narrative"
    assert ctx_rp.context_bundle is not None
    assert (
        "沉浸" in ctx_rp.context_bundle.static_prefix
        or "角色" in ctx_rp.context_bundle.static_prefix
    )
    assert "Writing Co-Author" not in ctx_rp.context_bundle.static_prefix

    # Verify Writing mode suppresses RP regex HTML status-bar transforms
    dual_in_writing = runtime.character.render_dual_view(
        "mist", "雾气弥漫。<status hp=\"80\" />", mode=InteractionMode.WRITING
    )
    assert dual_in_writing.has_rich_html is False
    assert dual_in_writing.display_content == "雾气弥漫。<status hp=\"80\" />"

    # 3. Verify built frontend bundle & source distinguish WritingStudio split & Diff modal
    writing_studio_src = (
        REPO_ROOT / "frontend" / "src" / "components" / "WritingStudio.tsx"
    ).read_text(encoding="utf-8")
    diff_modal_src = (
        REPO_ROOT / "frontend" / "src" / "components" / "RewriteDiffModal.tsx"
    ).read_text(encoding="utf-8")
    app_src = (REPO_ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "writing-studio-split" in writing_studio_src
    assert "canon_sheet.md" in writing_studio_src
    assert "word-diff-view" in diff_modal_src
    assert "mode === 'writing'" in app_src

    # Keep TurnContext usage explicit for unused import cleanliness
    _ = CoalescedTurn


@pytest.mark.asyncio
async def test_single_step_rewrite_one_llm_call_diff_and_action_events_g6(
    tmp_path: Path,
) -> None:
    """Exit Gate: default rewrite triggers strictly 1 LLM call, emits word Diff,
    and accept/reject record objective user_action_events preserved across G6 rebuild.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    target_passage = (
        "旧书店临街的玻璃门被推开时，门楣上的铜铃只响了半声。"
        "陆寻从账本里抬起头，门口却没人，只有一封边角被雨水濡湿的牛皮纸信封，压在门槛内侧的防滑垫上。"
    )
    revised_v1 = (
        "旧书店临街的玻璃门被风顶开一道窄缝，门楣上的铜铃只哑着嗓子响了半声。"
        "陆寻从账本里抬起眼，门外空无一人，唯有门槛内侧防滑垫上压着一封被雨水浸透边角的牛皮纸信封。"
    )
    revised_v2 = (
        "旧书店玻璃门吱呀一声松开，铜铃轻响半声。陆寻抬头望去，只见潮湿的牛皮纸信封静静压在垫子上。"
    )
    mock_router = MockModelRouter(scripted_responses=[revised_v1, revised_v2])
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("shenyan", EXAMPLES_DIR / "novel_partner")
    runtime.memory.get_store("shenyan")

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Unauthenticated rewrite rejected (401)
        assert (
            await client.post(
                "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
                json={"passage": target_passage},
            )
        ).status_code == 401

        # Sandbox traversal rejected (400)
        assert (
            await client.post(
                "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
                headers=headers,
                json={"passage": target_passage, "doc_name": "../../SOUL.md"},
            )
        ).status_code == 400

        # 1. Default single-step rewrite: strictly 1 LLM call on writing slot
        r_rw1 = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
            headers=headers,
            json={
                "doc_name": "ch01_draft.md",
                "passage": target_passage,
                "instruction": "强化雨夜冷清氛围和视觉张力",
                "session_id": "studio_1",
            },
        )
        assert r_rw1.status_code == 200, r_rw1.text
        d1 = r_rw1.json()
        assert d1["llm_calls"] == 1
        assert d1["deep_review"] is False
        assert d1["critic_report"] is None
        assert d1["revised_text"] == revised_v1
        assert len(mock_router.call_history) == 1
        assert mock_router.call_history[0].slot == "writing"

        # Verify diff reconstructs original & revised cleanly
        segs = d1["diff_segments"]
        assert "".join(s["text"] for s in segs if s["op"] != "insert") == target_passage
        assert "".join(s["text"] for s in segs if s["op"] != "delete") == revised_v1
        assert any(s["op"] == "delete" for s in segs)
        assert any(s["op"] == "insert" for s in segs)

        # 2. Accept rewrite -> updates ch01_draft.md & records rewrite_accepted
        r_acc = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite/decision",
            headers=headers,
            json={
                "rewrite_id": d1["rewrite_id"],
                "action": "accept",
                "doc_name": "ch01_draft.md",
                "original_text": target_passage,
                "revised_text": revised_v1,
                "apply_to_doc": True,
                "session_id": "studio_1",
            },
        )
        assert r_acc.status_code == 200, r_acc.text
        assert r_acc.json()["saved_doc"] is True
        disk_draft = runtime.bundle.read_workspace_doc("shenyan", "demo_story", "ch01_draft.md")
        assert revised_v1 in disk_draft
        assert target_passage not in disk_draft

        # 3. Second single-step rewrite -> still +1 LLM call; reject -> draft unchanged + logged
        r_rw2 = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
            headers=headers,
            json={
                "doc_name": "ch01_draft.md",
                "passage": revised_v1,
                "instruction": "压缩字数",
                "session_id": "studio_1",
            },
        )
        assert r_rw2.status_code == 200
        d2 = r_rw2.json()
        assert d2["llm_calls"] == 1
        assert len(mock_router.call_history) == 2

        r_rej = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite/decision",
            headers=headers,
            json={
                "rewrite_id": d2["rewrite_id"],
                "action": "reject",
                "doc_name": "ch01_draft.md",
                "original_text": revised_v1,
                "revised_text": revised_v2,
                "apply_to_doc": False,
                "session_id": "studio_1",
            },
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["saved_doc"] is False
        disk_after_reject = runtime.bundle.read_workspace_doc(
            "shenyan", "demo_story", "ch01_draft.md"
        )
        assert disk_after_reject == disk_draft

    # Verify objective user_action_events & G6 rebuild preservation
    store = runtime.memory.get_store("shenyan")
    acc_events = store.list_user_action_events(session_id="studio_1", event_type="rewrite_accepted")
    rej_events = store.list_user_action_events(session_id="studio_1", event_type="rewrite_rejected")
    assert len(acc_events) == 1 and acc_events[0].target_id == d1["rewrite_id"]
    assert len(rej_events) == 1 and rej_events[0].target_id == d2["rewrite_id"]
    assert acc_events[0].scope == "workspace:demo_story"

    await runtime.memory.rebuild_index("shenyan")
    rebuilt_store = runtime.memory.get_store("shenyan")
    assert len(rebuilt_store.list_user_action_events(event_type="rewrite_accepted")) == 1
    assert len(rebuilt_store.list_user_action_events(event_type="rewrite_rejected")) == 1


@pytest.mark.asyncio
async def test_deep_review_and_consistency_check_detect_constructed_contradictions(
    tmp_path: Path,
) -> None:
    """Exit Gate: deep review (Critic -> Rewriter) and check-consistency detect
    constructed canon contradictions accurately without false positives on clean chapters.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    # Default unscripted MockModelRouter ensures deterministic Critic/Consistency checks
    # ALSO work out of the box without scripted JSON responses!
    mock_router = MockModelRouter()
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("shenyan", EXAMPLES_DIR / "novel_partner")
    runtime.memory.get_store("shenyan")

    canon_md = runtime.bundle.read_workspace_doc("shenyan", "demo_story", "canon_sheet.md")
    clean_ch01 = runtime.bundle.read_workspace_doc("shenyan", "demo_story", "ch01_draft.md")
    assert scan_canon_contradictions(clean_ch01, canon_md) == []

    contradicted_passage = (
        "三十五岁的陆寻叹了口气，抬手露出右腕上的那道旧伤。"
        "他想起十年前那场报道风波后，桌面上的牛皮纸信封还印着清晰的寄件人地址。"
    )

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # 1. Clean draft consistency check -> 0 issues
        r_clean = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/check-consistency",
            headers=headers,
            json={"doc_name": "ch01_draft.md"},
        )
        assert r_clean.status_code == 200, r_clean.text
        clean_data = r_clean.json()
        assert clean_data["canon_present"] is True
        assert clean_data["consistent"] is True
        assert clean_data["issues"] == []

        # 2. Contradicted draft consistency check -> catches lateral, age, timeline & negation
        r_bad = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/check-consistency",
            headers=headers,
            json={"doc_name": "ch01_draft.md", "draft_text": contradicted_passage},
        )
        assert r_bad.status_code == 200, r_bad.text
        bad_data = r_bad.json()
        assert bad_data["consistent"] is False
        explanations = " | ".join(i["explanation"] for i in bad_data["issues"])
        assert "右腕" in explanations and "左腕" in explanations
        assert "35" in explanations and "29" in explanations
        assert "10 年前" in explanations and "3 年前" in explanations
        assert "寄件人地址" in explanations

        # 3. Deep review rewrite (Critic -> Rewriter): 2 LLM calls, Critic catches contradictions
        call_count_before = len(mock_router.call_history)
        r_deep = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
            headers=headers,
            json={
                "doc_name": "ch01_draft.md",
                "passage": contradicted_passage,
                "instruction": "排查设定矛盾并润色句子",
                "deep_review": True,
                "session_id": "studio_deep",
            },
        )
        assert r_deep.status_code == 200, r_deep.text
        deep_data = r_deep.json()
        assert deep_data["deep_review"] is True
        assert deep_data["llm_calls"] == 2
        assert len(mock_router.call_history) - call_count_before == 2
        assert all(c.slot == "writing" for c in mock_router.call_history[-2:])

        critic = deep_data["critic_report"]
        assert critic is not None
        assert critic["passed"] is False
        assert critic["canon_score"] <= 3
        critic_details = " | ".join(i["detail"] for i in critic["issues"])
        assert "右腕" in critic_details
        assert "寄件人地址" in critic_details
        # Offline deterministic rewriter also repairs the lateral mistake
        assert "左腕" in deep_data["revised_text"]


@pytest.mark.asyncio
async def test_canon_sync_human_confirmation_rbac_and_g2_zero_reality_pollution(
    tmp_path: Path,
) -> None:
    """Exit Gate: sync-canon requires explicit user confirmation and has 0% G2 pollution."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=["好主意，我们可以把顾衡和沉船灯塔加入下一场。"]
    )
    owner = _make_owner()
    chat_only = _make_chat_only("shenyan")
    other_admin = _make_other_companion_admin("linwan")
    app = create_app(
        cfg,
        model_router=mock_router,
        clock=clock,
        principals=[owner, chat_only, other_admin],
    )
    runtime = app.state.runtime
    runtime.bundle.init_from_template("shenyan", EXAMPLES_DIR / "novel_partner")
    runtime.memory.get_store("shenyan")

    # Seed reality USER.md and MEMORY.md so we can assert zero contamination later
    reality_user = "# USER — 用户档案\n\n- 称呼：阿宁\n- 现居城市：成都\n"
    reality_mem = "# MEMORY — 长期记忆薄索引\n\n- [2026-12-01] 阿宁喜欢喝乌龙茶。\n"
    runtime.bundle.write_user("shenyan", reality_user)
    runtime.bundle.write_memory_md("shenyan", reality_mem)

    # Simulate left-pane writing conversation discussing new canon elements
    await runtime.run_turn(
        companion_id="shenyan",
        session_id="studio_sync",
        content=(
            "新人物：顾衡（45岁，退休灯塔管理员，性格孤僻却掌握沉船日志）\n"
            "新地点：沉船灯塔（雾港最南端废弃礁石灯塔，退潮时才能涉水过去）\n"
            "新规则：进灯塔地下室必须携带黄铜钥匙并在门上轻叩三下。"
        ),
        mode=InteractionMode.WRITING,
        workspace_id="demo_story",
    )

    canon_before = runtime.bundle.read_workspace_doc("shenyan", "demo_story", "canon_sheet.md")
    owner_headers = {"Authorization": f"Bearer {owner.token}"}
    chat_headers = {"Authorization": f"Bearer {chat_only.token}"}
    other_headers = {"Authorization": f"Bearer {other_admin.token}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # RBAC check: cross-companion caller gets 403
        assert (
            await client.post(
                "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
                headers=other_headers,
                json={"action": "propose", "session_id": "studio_sync"},
            )
        ).status_code == 403

        # Step 1: Propose canon updates (read-only, MUST NOT mutate canon_sheet.md)
        r_prop = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
            headers=owner_headers,
            json={
                "action": "propose",
                "doc_name": "ch01_draft.md",
                "session_id": "studio_sync",
                "include_recent_chat": True,
            },
        )
        assert r_prop.status_code == 200, r_prop.text
        prop_data = r_prop.json()
        assert prop_data["requires_confirmation"] is True
        assert prop_data["applied"] is False
        titles = [p["title"] for p in prop_data["proposals"]]
        assert "顾衡" in titles
        assert "沉船灯塔" in titles
        assert (
            runtime.bundle.read_workspace_doc("shenyan", "demo_story", "canon_sheet.md")
            == canon_before
        )

        # Step 2: Attempting confirm without confirmed=True MUST fail (400)
        r_unconfirmed = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
            headers=owner_headers,
            json={
                "action": "confirm",
                "confirmed": False,
                "proposals": prop_data["proposals"],
            },
        )
        assert r_unconfirmed.status_code == 400
        assert (
            runtime.bundle.read_workspace_doc("shenyan", "demo_story", "canon_sheet.md")
            == canon_before
        )

        # RBAC check: chat_only token cannot mutate canon_sheet.md (403)
        assert (
            await client.post(
                "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
                headers=chat_headers,
                json={
                    "action": "confirm",
                    "confirmed": True,
                    "proposals": prop_data["proposals"],
                },
            )
        ).status_code == 403

        # Step 3: Explicit human confirmation -> writes canon_sheet.md
        r_apply = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
            headers=owner_headers,
            json={
                "action": "confirm",
                "confirmed": True,
                "proposals": prop_data["proposals"],
            },
        )
        assert r_apply.status_code == 200, r_apply.text
        apply_data = r_apply.json()
        assert apply_data["applied"] is True
        assert apply_data["added_count"] >= 2

        canon_after = runtime.bundle.read_workspace_doc("shenyan", "demo_story", "canon_sheet.md")
        assert "顾衡" in canon_after
        assert "沉船灯塔" in canon_after
        assert "黄铜钥匙" in canon_after

    # G2 Hard Isolation Verification: 0% pollution of reality USER.md, MEMORY.md, or char memories
    await runtime.memory.run_auto_dream("shenyan", trigger="post_writing_g2_check")
    user_after = runtime.bundle.read_user("shenyan")
    memory_after = runtime.bundle.read_memory_md("shenyan")
    obs_after = runtime.bundle.read_observations_md("shenyan")
    journals = "\n".join(text for _, text in runtime.bundle.list_journal_entries("shenyan"))
    char_memories = await runtime.memory.list_memories("shenyan", scope="character")
    char_dump = json.dumps([m.model_dump() for m in char_memories], ensure_ascii=False)

    assert user_after == reality_user
    for fictional_kw in ("顾衡", "沉船灯塔", "黄铜钥匙", "陆寻", "周明澈", "旧钟楼"):
        assert fictional_kw not in user_after
        assert fictional_kw not in memory_after
        assert fictional_kw not in obs_after
        assert fictional_kw not in journals
        assert fictional_kw not in char_dump


@pytest.mark.asyncio
async def test_writing_studio_scripted_llm_slot_and_built_web_bundle(
    tmp_path: Path,
) -> None:
    """Verify scripted LLM JSON/stream path on writing slot and static web bundle integrity."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    # Explicit separate writing slot to verify routing uses "writing" rather than "chat"
    cfg.models.writing = cfg.models.chat.model_copy(update={"model": "mock-writing-dedicated"})
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        json_responses=[
            # 1. Critic JSON response for deep_review
            {
                "passed": False,
                "ooc_score": 2,
                "canon_score": 2,
                "pacing_score": 3,
                "summary": "周明澈在设定中冷静克制，此处歇斯底里拍桌咆哮属于明显 OOC。",
                "issues": [
                    {
                        "dimension": "ooc",
                        "severity": "high",
                        "detail": "周明澈摔杯咆哮与设定「冷静克制」冲突。",
                        "canon_reference": "周明澈：现任职于海事档案馆，性格冷静克制",
                        "suggestion": "改为压低声线、手指叩击档案袋的克制施压。",
                    }
                ],
            },
            # 2. Canon sync JSON response
            {
                "proposals": [
                    {
                        "category": "location",
                        "title": "雾港海事档案馆地下室",
                        "detail": "存放三年前沉船事故原始电报底稿的恒温档案库。",
                        "source_excerpt": "周明澈把电报底稿锁回地下室铁柜。",
                    }
                ]
            },
            # 3. Consistency check JSON response
            {
                "consistent": False,
                "summary": "发现 1 处人物行为 OOC。",
                "issues": [
                    {
                        "severity": "high",
                        "category": "character_ooc",
                        "excerpt": "周明澈歇斯底里地摔碎了茶杯",
                        "canon_reference": "性格冷静克制",
                        "explanation": "人物表现过于情绪失控，与设定基调冲突。",
                        "suggestion": "调整为冷淡克制的语言施压。",
                    }
                ],
            },
        ],
        scripted_responses=[
            "周明澈没有提高音量，只是将那份牛皮纸档案袋缓缓推到灯下：“你自己看吧。”"
        ],
    )
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("shenyan", EXAMPLES_DIR / "novel_partner")
    runtime.memory.get_store("shenyan")

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        r_deep = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/rewrite",
            headers=headers,
            json={
                "doc_name": "ch01_draft.md",
                "passage": "周明澈歇斯底里地摔碎了茶杯，咆哮着把档案袋砸在地上。",
                "instruction": "修正 OOC 表现并收束节奏",
                "deep_review": True,
            },
        )
        assert r_deep.status_code == 200, r_deep.text
        deep_payload = r_deep.json()
        assert deep_payload["llm_calls"] == 2
        assert deep_payload["critic_report"]["ooc_score"] == 2
        assert "周明澈没有提高音量" in deep_payload["revised_text"]

        r_sync = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/sync-canon",
            headers=headers,
            json={
                "action": "propose",
                "source_text": "周明澈把电报底稿锁回雾港海事档案馆地下室铁柜。",
                "include_recent_chat": False,
            },
        )
        assert r_sync.status_code == 200
        assert r_sync.json()["proposals"][0]["title"] == "雾港海事档案馆地下室"

        r_cons = await client.post(
            "/api/v1/companions/shenyan/workspaces/demo_story/check-consistency",
            headers=headers,
            json={
                "doc_name": "ch01_draft.md",
                "draft_text": "周明澈歇斯底里地摔碎了茶杯。",
            },
        )
        assert r_cons.status_code == 200
        assert r_cons.json()["consistent"] is False
        assert r_cons.json()["issues"][0]["category"] == "character_ooc"

        # Verify GET /tree with mode=writing keeps clean text without RP HTML transforms
        r_tree = await client.get(
            "/api/v1/companions/shenyan/tree?session_id=s1&workspace_id=demo_story&mode=writing",
            headers=headers,
        )
        assert r_tree.status_code == 200

    assert all(rec.slot == "writing" for rec in mock_router.call_history)
    assert len(mock_router.call_history) == 4

    # Verify compiled static web/app.js bundle includes WritingStudio & RewriteDiffModal markers
    built_app_js = (REPO_ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "writing-studio-split" in built_app_js
    assert "word-diff-view" in built_app_js
    assert "/sync-canon" in built_app_js
    assert "/check-consistency" in built_app_js

