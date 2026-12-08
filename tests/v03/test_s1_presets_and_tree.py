"""v0.3 S1 Exit Gate tests: Presets, Prefix Diff, CoT Stripping, Tree Rollback & Greetings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from companion_core.character.card_importer import (
    build_png_with_card,
    import_character_card,
    read_companion_greetings,
)
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.types import (
    InteractionMode,
    StateChangeProposal,
)
from companion_core.llm.mock_router import MockModelRouter
from companion_core.llm.router import bundle_to_chat_messages
from companion_core.memory.bundle import SoulBundleManager
from companion_core.presets import (
    PresetCompiler,
    PresetImportError,
    PresetManager,
    parse_st_preset_bytes,
    strip_cot_tags,
)
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
EXAMPLES_DIR = REPO_ROOT / "companions" / "examples"


def _make_auth_owner() -> AuthPrincipal:
    return AuthPrincipal(
        name="owner",
        token="tok-v03-s1-owner",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )


def test_builtin_presets_exist_and_are_neutral(tmp_path: Path) -> None:
    """Verify 3 official builtin presets initialize cleanly in global/presets/*.json."""
    mgr = PresetManager(tmp_path / "global")
    presets = {p.preset_id: p for p in mgr.list_presets()}
    assert {"companion_natural", "theater_narrative", "writing_coauthor"}.issubset(presets.keys())

    # Repo-tracked global/presets/*.json also exist and parse cleanly
    repo_presets_dir = REPO_ROOT / "global" / "presets"
    for pid in ("companion_natural", "theater_narrative", "writing_coauthor"):
        json_path = repo_presets_dir / f"{pid}.json"
        assert json_path.is_file(), f"Missing builtin preset file: {json_path}"
        parsed = json.loads(json_path.read_text(encoding="utf-8"))
        assert parsed["preset_id"] == pid
        assert parsed["source"] == "builtin"
        assert len(parsed["entries"]) >= 3


def test_st_preset_two_types_import_depth_prefill_and_macro_demotion(tmp_path: Path) -> None:
    """Exit Gate: 2 ST preset types import cleanly, handle prefill, depth=1, and time macros."""
    # Type 1: General structured ST Completion Preset
    raw_general = (FIXTURES_DIR / "st_preset_general.json").read_bytes()
    p_general = parse_st_preset_bytes(raw_general, filename="st_preset_general.json")
    assert p_general.source == "st_import"
    assert p_general.take_over_framework is True
    assert p_general.sampling.temperature == pytest.approx(0.82)
    assert p_general.sampling.top_p == pytest.approx(0.92)
    assert p_general.sampling.max_tokens == 2048

    disabled = p_general.get_entry("disabled_extra")
    assert disabled is not None and disabled.enabled is False
    prefill = p_general.get_entry("assistant_prefill")
    assert (
        prefill is not None
        and prefill.role == "assistant"
        and prefill.placement == "depth_message"
    )

    # Type 2: High-modularity multi-toggle ST Preset
    raw_modular = (FIXTURES_DIR / "st_preset_modular.json").read_bytes()
    p_modular = parse_st_preset_bytes(raw_modular, filename="st_preset_modular.json")
    clock = VirtualClock("Asia/Shanghai")
    compiled = PresetCompiler.compile(
        p_modular,
        mode=InteractionMode.RP,
        char_name="沈清晏",
        user_name="旅人",
        current_time=clock.now("test"),
    )
    # Static blocks contain priority + noir style (warm style is disabled)
    static_joined = "\n".join(b.content for b in compiled.static_blocks)
    assert "[ST-Modular-Priority]" in static_joined
    assert "沈清晏" in static_joined and "旅人" in static_joined
    assert "[ST-Style-Noir]" in static_joined
    assert "[ST-Style-Warm]" not in static_joined
    # Temporal macro entry MUST be auto-demoted out of static_prefix into dynamic_blocks!
    assert "temporal_macro_note" in compiled.auto_demoted_entry_ids
    assert "[ST-Temporal-Note]" not in static_joined
    dyn_joined = "\n".join(b.content for b in compiled.dynamic_blocks)
    assert "[ST-Temporal-Note]" in dyn_joined
    assert "{{date}}" not in dyn_joined and "{{time}}" not in dyn_joined

    # Depth=1 anchor lands in depth_injections
    assert len(compiled.depth_injections) == 1
    assert compiled.depth_injections[0].depth == 1
    assert "[ST-Depth-1-Anchor]" in compiled.depth_injections[0].content

    # Importer security: rejects <script> injection without keyword censoring normal text
    bad_payload = json.dumps(
        {"name": "bad", "prompts": [{"identifier": "x", "content": "<script>alert(1)</script>"}]}
    ).encode("utf-8")
    with pytest.raises(PresetImportError, match="script"):
        parse_st_preset_bytes(bad_payload)


def test_cot_cleaner_strips_thinking_and_cot_with_zero_residue() -> None:
    """Exit Gate: <thinking> / <cot> stripped strictly with 0 residue."""
    sample = (
        "<thinking>\n先核对角色立场和线索\n</thinking>\n\n"
        "门铃轻轻响了一声。\n"
        "<cot>不能替用户说话</cot>\n"
        "“坐吧，茶刚滚开。”"
    )
    cleaned, stripped = strip_cot_tags(sample)
    assert stripped is True
    assert "<thinking>" not in cleaned
    assert "<cot>" not in cleaned
    assert "先核对角色立场" not in cleaned
    assert "不能替用户说话" not in cleaned
    assert "门铃轻轻响了一声。" in cleaned
    assert "“坐吧，茶刚滚开。”" in cleaned

    # Also strips truncated unclosed trailing <thinking>
    truncated, stripped2 = strip_cot_tags("正文回复。<thinking>未闭合草稿")
    assert stripped2 is True
    assert truncated == "正文回复。"


@pytest.mark.asyncio
async def test_preset_takeover_depth_insertion_prefill_and_exact_prefix_diff(
    tmp_path: Path,
) -> None:
    """Exit Gate: ST preset takes over framework rules, depth=1 injects accurately,
    Segments 1/2 stay 100% byte-stable, and Prefix Diff pinpoints artificial edits.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=[
            "<thinking>内部推演：检查雾港线索</thinking>\n雨停了，我们进花房吧。",
            "<cot>隐藏草稿：保持克制</cot>\n钟楼的铜铃还在轻响。",
            "第三轮回复，验证缓存差异定位。",
            "第四轮回复，验证段2差异定位。",
        ]
    )
    owner = _make_auth_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("mist", EXAMPLES_DIR / "theater_showcase")
    runtime.memory.get_store("mist")

    # Import both ST presets via API and activate modular preset for RP mode
    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Unauthenticated preset request rejected (fail-closed)
        assert (await client.get("/api/v1/presets")).status_code == 401

        # Import Type-1 (general) and Type-2 (modular) ST presets
        r_gen = await client.post(
            "/api/v1/presets/import",
            headers=headers,
            files={
                "file": (
                    "st_preset_general.json",
                    (FIXTURES_DIR / "st_preset_general.json").read_bytes(),
                    "application/json",
                )
            },
        )
        assert r_gen.status_code == 201, r_gen.text
        gen_preset_id = r_gen.json()["preset"]["preset_id"]

        r_mod = await client.post(
            "/api/v1/presets/import",
            headers=headers,
            files={
                "file": (
                    "st_preset_modular.json",
                    (FIXTURES_DIR / "st_preset_modular.json").read_bytes(),
                    "application/json",
                )
            },
        )
        assert r_mod.status_code == 201, r_mod.text
        mod_preset_id = r_mod.json()["preset"]["preset_id"]

        # Activate modular preset for RP mode
        r_act = await client.put(
            "/api/v1/companions/mist/presets/active",
            headers=headers,
            json={"mode": "rp", "preset_id": mod_preset_id},
        )
        assert r_act.status_code == 200
        assert r_act.json()["active_presets"]["rp"] == mod_preset_id

        # Turn 1 (RP mode) -> CoT must be stripped cleanly with 0 residue
        r1 = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "rp_s1",
                "content": "我们走进玻璃花房看看。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r1.status_code == 200
        reply1 = r1.json()["reply"]
        assert reply1 == "雨停了，我们进花房吧。"
        assert "<thinking>" not in reply1 and "内部推演" not in reply1

        # Verify 0 CoT residue in raw_messages and conversation_nodes
        store = runtime.memory.get_store("mist")
        raw_msgs = store.get_recent_raw_messages("workspace:mist_harbor", "rp_s1", limit=10)
        assert all("<thinking>" not in m.content and "内部推演" not in m.content for m in raw_msgs)
        nodes = store.list_conversation_nodes("rp_s1", "workspace:mist_harbor")
        assert all("<thinking>" not in n.content and "内部推演" not in n.content for n in nodes)

        # Verify imported preset took over framework rules (no legacy _MODE_GUIDELINES)
        bundle1 = mock_router.call_history[0].bundle
        assert bundle1 is not None
        assert "[Framework Rules — Roleplay Mode]" not in bundle1.static_prefix
        assert "[ST-Modular-Priority]" in bundle1.static_prefix
        assert "[ST-Style-Noir]" in bundle1.static_prefix
        assert "[ST-Temporal-Note]" not in bundle1.static_prefix
        assert "[ST-Temporal-Note]" in bundle1.dynamic_inject

        # Advance virtual clock by 3 hours -> Seg 1 & Seg 2 MUST remain 100% identical!
        clock.advance(10800, session_key="mist")
        r2 = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "rp_s1",
                "content": "钟楼那边好像响了一声。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r2.status_code == 200
        reply2 = r2.json()["reply"]
        assert reply2 == "钟楼的铜铃还在轻响。"
        assert "<cot>" not in reply2 and "隐藏草稿" not in reply2

        bundle2 = mock_router.call_history[1].bundle
        assert bundle2 is not None
        assert bundle2.static_prefix.encode("utf-8") == bundle1.static_prefix.encode("utf-8")
        assert bundle2.semi_static_hot.encode("utf-8") == bundle1.semi_static_hot.encode("utf-8")

        # Verify exact depth=1 injection placement (right before last user msg)
        wire_msgs = bundle_to_chat_messages(bundle2)
        assert wire_msgs[-1]["role"] == "user"
        assert "钟楼那边好像响了一声" in wire_msgs[-1]["content"]
        assert wire_msgs[-2]["role"] == "system"
        assert "[ST-Depth-1-Anchor]" in wire_msgs[-2]["content"]
        # Segment 1/2 combined system message at index 0 untouched
        assert "[ST-Depth-1-Anchor]" not in wire_msgs[0]["content"]

        # Verify Trace 2 reports Prefix Diff 100% stable and zero cot_content stored
        t2_resp = await client.get(
            f"/api/v1/companions/mist/traces/{r2.json()['turn_id']}", headers=headers
        )
        assert t2_resp.status_code == 200
        trace2 = t2_resp.json()["trace"]
        assert "cot_content" not in trace2
        assert trace2["prefix_diff"]["stable"] is True
        assert trace2["prefix_diff"]["segment1_stable"] is True
        assert trace2["prefix_diff"]["segment2_stable"] is True
        assert trace2["prefix_diff"]["changed_items"] == []

        # Toggle style_warm ON -> Turn 3 Prefix Diff MUST pinpoint exact entry!
        tog = await client.put(
            f"/api/v1/presets/{mod_preset_id}/entries/style_warm",
            headers=headers,
            json={"enabled": True},
        )
        assert tog.status_code == 200

        r3 = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "rp_s1",
                "content": "继续往前走。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r3.status_code == 200
        t3 = (
            await client.get(
                f"/api/v1/companions/mist/traces/{r3.json()['turn_id']}", headers=headers
            )
        ).json()["trace"]
        assert t3["prefix_diff"]["stable"] is False
        assert t3["prefix_diff"]["segment1_stable"] is False
        assert t3["prefix_diff"]["segment2_stable"] is True
        changed_ids = [c["item_id"] for c in t3["prefix_diff"]["changed_items"]]
        assert f"preset:{mod_preset_id}:style_warm" in changed_ids

        # Modify USER.md (Segment 2) -> Turn 4 Prefix Diff MUST pinpoint user_md!
        runtime.bundle.write_user(
            "mist", "# USER — 旅人\n\n- 称呼：旅人\n- 新增偏好：偏爱雾港故事\n"
        )
        r4 = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "rp_s1",
                "content": "看看柜子里的日志。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r4.status_code == 200
        t4 = (
            await client.get(
                f"/api/v1/companions/mist/traces/{r4.json()['turn_id']}", headers=headers
            )
        ).json()["trace"]
        assert t4["prefix_diff"]["stable"] is False
        assert t4["prefix_diff"]["segment1_stable"] is True
        assert t4["prefix_diff"]["segment2_stable"] is False
        seg2_changes = [
            c for c in t4["prefix_diff"]["changed_items"] if c["segment"] == "semi_static_hot"
        ]
        assert any(
            c["item_id"] == "user_md" and c["change_type"] == "modified" for c in seg2_changes
        )

        # Also verify Type-1 assistant prefill merging compatibility
        await client.put(
            "/api/v1/companions/mist/presets/active",
            headers=headers,
            json={"mode": "rp", "preset_id": gen_preset_id},
        )
        r5 = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "rp_s1",
                "content": "推开门看看。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r5.status_code == 200
        bundle5 = mock_router.call_history[-1].bundle
        assert bundle5 is not None
        assert bundle5.sampling_overrides.get("temperature") == pytest.approx(0.82)
        wire5_merged = bundle_to_chat_messages(bundle5)
        # With merge_assistant_prefill=True, trailing prefill folds into guidance -> last is user
        assert wire5_merged[-1]["role"] == "user"
        assert any("[Assistant Prefill Guidance]" in str(m["content"]) for m in wire5_merged)
        # With merge_assistant_prefill=False, raw trailing assistant prefill is preserved
        wire5_raw = bundle_to_chat_messages(
            bundle5.model_copy(update={"merge_assistant_prefill": False})
        )
        assert wire5_raw[-1]["role"] == "assistant"
        assert "雨声敲着窗沿" in wire5_raw[-1]["content"]


@pytest.mark.asyncio
async def test_conversation_tree_swipe_edit_and_branch_state_rollback(tmp_path: Path) -> None:
    """Exit Gate: Switching Swipe or old branch synchronously calls StateManager.rollback()
    and precisely restores state.json to that branch's version, while logging objective events.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=[
            "分支A第1轮回复：他递给你一杯热茶。",
            "分支A第2轮回复：我们去钟楼顶层看海雾。",
            "Swipe2重生成回复：他沉默地收起了怀表。",
            "分支B编辑后回复：改道去老码头查船票。",
        ]
    )
    owner = _make_auth_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("mist", EXAMPLES_DIR / "theater_showcase")
    runtime.memory.get_store("mist")

    # Turn 1: commits state mood="warm", trust_level=0.72
    _ctx1, trace1 = await runtime.run_turn(
        companion_id="mist",
        session_id="tree_s1",
        content="先坐下来喝杯茶吧。",
        mode=InteractionMode.RP,
        workspace_id="mist_harbor",
        state_proposal=StateChangeProposal(
            reason="branch_a_turn1_warm",
            mood="warm",
            mood_intensity=0.7,
            mood_evidence="一起喝茶气氛缓和",
            trust_delta=0.22,
        ),
    )
    node_a1_id = trace1["tree"]["assistant_node_id"]
    ver_a1 = trace1["tree"]["state_version"]
    state_after_t1 = await runtime.state_manager.get_current("mist")
    assert state_after_t1.mood == "warm"
    assert state_after_t1.trust_level == pytest.approx(0.72)

    # Turn 2 on Branch A: commits state mood="curious", trust_level=0.80
    _ctx2, trace2 = await runtime.run_turn(
        companion_id="mist",
        session_id="tree_s1",
        content="我们去潮汐钟楼看看。",
        mode=InteractionMode.RP,
        workspace_id="mist_harbor",
        state_proposal=StateChangeProposal(
            reason="branch_a_turn2_curious",
            mood="curious",
            mood_intensity=0.8,
            mood_evidence="共同前往钟楼调查",
            trust_delta=0.08,
        ),
    )
    node_u2_id = trace2["tree"]["user_node_id"]
    node_a2_id = trace2["tree"]["assistant_node_id"]
    ver_a2 = trace2["tree"]["state_version"]
    state_after_t2 = await runtime.state_manager.get_current("mist")
    assert state_after_t2.mood == "curious"
    assert state_after_t2.trust_level == pytest.approx(0.80)

    # Swipe regenerate on node_a2 with a DIFFERENT state (mood="tense", trust_delta=-0.20 -> 0.52)
    swipe_regen = await runtime.swipe_node(
        "mist",
        node_a2_id,
        action="regenerate",
        mode=InteractionMode.RP,
        state_proposal=StateChangeProposal(
            reason="swipe2_tense_outcome",
            mood="tense",
            mood_intensity=0.85,
            mood_evidence="对钟楼线索产生分歧",
            trust_delta=-0.20,
        ),
    )
    node_a2_swipe2_id = swipe_regen["node"]["node_id"]
    state_after_swipe2 = await runtime.state_manager.get_current("mist")
    # Swipe regenerate rolled back to parent user's pre-turn state (0.72) before -0.20 => 0.52!
    assert state_after_swipe2.mood == "tense"
    assert state_after_swipe2.trust_level == pytest.approx(0.52)

    # Switch back from Swipe 2 -> Swipe 0 (node_a2) -> state.json rolls back to curious, 0.80!
    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        r_sw = await client.post(
            f"/api/v1/companions/mist/tree/nodes/{node_a2_swipe2_id}/swipe",
            headers=headers,
            json={"action": "switch", "swipe_index": 0, "mode": "rp"},
        )
        assert r_sw.status_code == 200
        assert r_sw.json()["restored_from_version"] == ver_a2
        state_restored_a2 = await runtime.state_manager.get_current("mist")
        assert state_restored_a2.mood == "curious"
        assert state_restored_a2.trust_level == pytest.approx(0.80)

        # Verify objective user_action_events recorded swipe_switched (zero reward/RL keys)
        store = runtime.memory.get_store("mist")
        events = store.list_user_action_events(session_id="tree_s1", event_type="swipe_switched")
        assert len(events) == 1
        assert events[0].target_id == node_a2_id
        assert "reward" not in events[0].payload

        # Edit user floor node_u2 -> forks Branch B with its own state!
        edit_res = await runtime.edit_node(
            "mist",
            node_u2_id,
            "算了，我们改去老码头查船票吧。",
            mode=InteractionMode.RP,
            regenerate=True,
            state_proposal=StateChangeProposal(
                reason="branch_b_harbor_route",
                mood="alert",
                mood_intensity=0.65,
                mood_evidence="转往老码头调查",
                trust_delta=-0.12,
            ),
        )
        assert edit_res["assistant_node"] is not None
        state_branch_b = await runtime.state_manager.get_current("mist")
        assert state_branch_b.mood == "alert"
        assert state_branch_b.trust_level == pytest.approx(0.60)  # 0.72 - 0.12

        # Activate old branch node_a1 (Turn 1) -> state.json rolls back to ver_a1 (warm, 0.72)!
        r_act = await client.post(
            f"/api/v1/companions/mist/tree/nodes/{node_a1_id}/activate",
            headers=headers,
            json={"make_leaf": True},
        )
        assert r_act.status_code == 200
        assert r_act.json()["restored_from_version"] == ver_a1
        state_on_disk = json.loads(
            runtime.bundle.state_file_path("mist").read_text(encoding="utf-8")
        )
        assert state_on_disk["mood"] == "warm"
        assert state_on_disk["trust_level"] == pytest.approx(0.72)

        # Activate old Branch A tip (node_a2) -> restores curious, 0.80 and full active path!
        r_act_a2 = await client.post(
            f"/api/v1/companions/mist/tree/nodes/{node_a2_id}/activate",
            headers=headers,
            json={},
        )
        assert r_act_a2.status_code == 200
        assert r_act_a2.json()["state"]["mood"] == "curious"
        assert r_act_a2.json()["state"]["trust_level"] == pytest.approx(0.80)
        active_contents = [n["content"] for n in r_act_a2.json()["tree"]["active_path"]]
        assert "我们去潮汐钟楼看看。" in active_contents
        assert "算了，我们改去老码头查船票吧。" not in active_contents

        # Verify G6 rebuild_index restores conversation_nodes & user_action_events
        db_path = runtime.bundle.index_db_path("mist")
        assert db_path.exists()
        await runtime.memory.rebuild_index("mist")
        rebuilt_tree = await runtime.get_conversation_tree(
            "mist", session_id="tree_s1", workspace_id="mist_harbor"
        )
        assert rebuilt_tree["active_leaf_id"] == node_a2_id
        rebuilt_events = runtime.memory.get_store("mist").list_user_action_events(
            session_id="tree_s1"
        )
        assert any(e.event_type == "swipe_switched" for e in rebuilt_events)


@pytest.mark.asyncio
async def test_multi_greetings_card_import_and_switching_api(tmp_path: Path) -> None:
    """Exit Gate: CCv3 preserves first_mes + alternate_greetings; theater_showcase has 3;
    switching greetings updates root tree node and feeds LLM history.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)

    # 1. Verify CCv3 PNG import preserves first_mes + alternate_greetings
    card_payload: dict[str, Any] = {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": {
            "name": "陆微光",
            "description": "海边灯塔看守人",
            "first_mes": "你好，{{user}}，这是{{char}}的默认开场白。",
            "alternate_greetings": [
                "备用开场白一：雾起时灯塔亮起，{{char}}向{{user}}招手。",
                "备用开场白二：清晨海风很凉，{{char}}递来一杯热咖啡。",
            ],
        },
    }
    png_bytes = build_png_with_card(card_payload, keyword="ccv3")
    res = import_character_card(bundle, png_bytes, "luweiguang.png", companion_id="luweiguang")
    assert res.greetings_count == 3
    imported_greetings = read_companion_greetings(bundle, "luweiguang", user_name="阿哲")
    assert len(imported_greetings) == 3
    assert "陆微光" in imported_greetings[0]["content"]
    assert "阿哲" in imported_greetings[0]["content"]
    assert "备用开场白二" in imported_greetings[2]["content"]

    # 2. Verify official theater_showcase template & REST greeting switching end-to-end
    mock_router = MockModelRouter(scripted_responses=["你接过船票，汽笛声渐远。"])
    owner = _make_auth_owner()
    app = create_app(cfg, model_router=mock_router, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("showcase", EXAMPLES_DIR / "theater_showcase")
    runtime.memory.get_store("showcase")

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        g_resp = await client.get(
            "/api/v1/companions/showcase/greetings",
            headers=headers,
            params={"session_id": "greet_s1", "workspace_id": "mist_harbor"},
        )
        assert g_resp.status_code == 200
        g_data = g_resp.json()
        assert len(g_data["greetings"]) == 3
        assert g_data["active_index"] == 0

        # Select 3rd opening greeting (index=2: morning ferry ticket scene)
        sel_resp = await client.post(
            "/api/v1/companions/showcase/greetings/select",
            headers=headers,
            json={
                "greeting_index": 2,
                "session_id": "greet_s1",
                "workspace_id": "mist_harbor",
            },
        )
        assert sel_resp.status_code == 200
        sel_data = sel_resp.json()
        assert sel_data["active_index"] == 2
        assert "船票" in sel_data["greeting"]["content"]
        assert len(sel_data["tree"]["active_path"]) == 1

        # Send a user turn -> LLM recent_window MUST contain the selected 3rd greeting!
        chat_resp = await client.post(
            "/api/v1/companions/showcase/chat",
            headers=headers,
            json={
                "session_id": "greet_s1",
                "content": "我选先去吃热汤面。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert chat_resp.status_code == 200
        sent_bundle = mock_router.call_history[-1].bundle
        assert sent_bundle is not None
        assert any("船票" in m.content for m in sent_bundle.recent_window)
        # Active path now has 3 nodes: greeting root -> user -> assistant
        tree_resp = await client.get(
            "/api/v1/companions/showcase/tree",
            headers=headers,
            params={"session_id": "greet_s1", "workspace_id": "mist_harbor"},
        )
        assert tree_resp.status_code == 200
        assert len(tree_resp.json()["active_path"]) == 3
