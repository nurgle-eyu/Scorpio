"""v0.3 S2 Exit Gate tests: Dual-view Regex, XSS/ReDoS/AST security, MVU rollback & Lorebook."""

from __future__ import annotations

import json
import random
from pathlib import Path

import httpx
import pytest

from companion_core.character.card_importer import build_png_with_card
from companion_core.character.condition_eval import (
    UnsafeConditionError,
    evaluate_condition,
)
from companion_core.character.lorebook import LorebookEngine
from companion_core.character.regex_pipeline import (
    is_safe_regex_pattern,
    parse_regex_scripts,
    sanitize_display_html,
)
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.mvu import MVUValidationError
from companion_core.core.types import (
    LoreEntry,
    StateChangeProposal,
    VarPatch,
)
from companion_core.llm.mock_router import MockModelRouter
from companion_core.llm.router import bundle_to_chat_messages
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
EXAMPLES_DIR = REPO_ROOT / "companions" / "examples"


def _make_owner() -> AuthPrincipal:
    return AuthPrincipal(
        name="owner",
        token="tok-v03-s2-owner",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )


def _make_chat_only(companion_id: str) -> AuthPrincipal:
    return AuthPrincipal(
        name="chat_only",
        token="tok-v03-s2-chat-only",
        allowed_companions=frozenset({companion_id}),
        scopes=frozenset({"chat"}),
    )


# ------------------------------------------------------------------
# 1. Security Adversarial Tests: XSS, ReDoS, and eval() Escape (100%)
# ------------------------------------------------------------------


XSS_VECTORS: list[str] = [
    '<script>alert("xss1")</script><div>safe</div>',
    '<img src="x" onerror="alert(2)"><span>ok</span>',
    '<svg onload="alert(3)"><circle r="10"/></svg><p>ok</p>',
    '<iframe src="javascript:alert(4)"></iframe><div>ok</div>',
    '<iframe srcdoc="<script>alert(5)</script>"></iframe><div>ok</div>',
    '<a href="javascript:alert(6)">click</a>',
    '<div onclick="alert(7)" onmouseover="alert(8)">hover</div>',
    '<div style="background: url(https://evil.example/leak.png); color: red;">styled</div>',
    '<div style="width: expression(alert(9)); padding: 4px;">ie</div>',
    '<style>@import url("http://evil.example/a.css"); body{display:none}</style><p>hi</p>',
    '<object data="data:text/html,<script>alert(10)</script>"></object>',
    '<button type="submit" formaction="javascript:alert(11)" onclick="evil()" '
    'data-quick-action="安全选项">安全按钮</button>',
    '<details open ontoggle="alert(12)"><summary>详情</summary>正文</details>',
    '<div style="background-image: url(\'http://evil.example/track.gif\'); '
    'behavior: url(xss.htc);">css-leak</div>',
]

REDOS_VECTORS: list[str] = [
    r"/(a+)+$/",
    r"/(a*)*b/",
    r"/([a-zA-Z]+)*$/",
    r"/(a|aa)+$/",
    r"/(.+)+/",
    r"/(.*a){1,500}/",
    r"/(\w+){2,10}/",
    r"/(\1)+/",
    r"/(?<=a+)test/",
    "/" + "a" * 520 + "/",
]

EVAL_ESCAPE_VECTORS: list[str] = [
    "__import__('os').system('echo pwn')",
    "().__class__.__bases__[0].__subclasses__()",
    "eval('1 + 1')",
    "exec('import os')",
    "open('/etc/passwd').read()",
    "[x for x in range(10)]",
    "(lambda: True)()",
    "getattr(hp, '__class__')",
    "f'{hp}'",
    "hp.__class__",
    "vars()['__builtins__']",
    "2 ** 99999999",
    "1 << 100000",
    "__builtins__",
    "hp; import os",
    "(x := 1)",
]


def test_xss_adversarial_sanitization_100_percent_blocked() -> None:
    """Exit Gate: 100% interception of XSS, event handlers, scripts, and external CSS/HTML loads."""
    for payload in XSS_VECTORS:
        sanitized, _actions = sanitize_display_html(payload)
        low = sanitized.lower()
        assert "<script" not in low, f"Script leaked in: {sanitized}"
        assert "<iframe" not in low, f"Iframe leaked in: {sanitized}"
        assert "<svg" not in low, f"SVG leaked in: {sanitized}"
        assert "<img" not in low, f"IMG leaked in: {sanitized}"
        assert "<style" not in low, f"Style tag leaked in: {sanitized}"
        assert "<object" not in low, f"Object tag leaked in: {sanitized}"
        assert "onerror" not in low, f"onerror leaked in: {sanitized}"
        assert "onload" not in low, f"onload leaked in: {sanitized}"
        assert "onclick" not in low, f"onclick leaked in: {sanitized}"
        assert "onmouseover" not in low, f"onmouseover leaked in: {sanitized}"
        assert "ontoggle" not in low, f"ontoggle leaked in: {sanitized}"
        assert "javascript:" not in low, f"javascript: leaked in: {sanitized}"
        assert "formaction" not in low, f"formaction leaked in: {sanitized}"
        assert "url(" not in low, f"CSS url() leaked in: {sanitized}"
        assert "expression(" not in low, f"CSS expression() leaked in: {sanitized}"
        assert "@import" not in low, f"CSS @import leaked in: {sanitized}"
        assert "evil.example" not in low, f"External URL leaked in: {sanitized}"

    # Verify legitimate pure HTML/CSS status card + declarative quick-action button survives
    safe_card = (
        '<section class="cc-status-card" style="padding: 8px; border-radius: 10px; '
        'color: #222;"><strong>状态</strong>'
        '<button type="button" data-quick-action="检查钟楼">▸ 检查钟楼</button></section>'
    )
    cleaned, actions = sanitize_display_html(safe_card)
    assert '<section class="cc-status-card"' in cleaned
    assert 'padding: 8px' in cleaned
    assert 'data-quick-action="检查钟楼"' in cleaned
    assert actions == [{"label": "▸ 检查钟楼", "prompt": "检查钟楼"}]


def test_redos_adversarial_patterns_100_percent_rejected() -> None:
    """Exit Gate: ReDoS patterns are statically rejected with zero catastrophic backtracking."""
    for bad_pattern in REDOS_VECTORS:
        safe, reason = is_safe_regex_pattern(bad_pattern)
        assert safe is False, f"ReDoS pattern unexpectedly accepted: {bad_pattern}"
        assert reason

    scripts, warnings = parse_regex_scripts(
        [
            {"id": f"bad_{i}", "findRegex": pat, "replaceString": "x"}
            for i, pat in enumerate(REDOS_VECTORS)
        ],
        strict=False,
    )
    assert scripts == []
    assert len(warnings) == len(REDOS_VECTORS)


def test_ast_condition_evaluator_blocks_100_percent_eval_escapes() -> None:
    """Exit Gate: Controlled AST evaluator handles valid expressions and blocks 100% escapes."""
    env = {
        "hp": 80,
        "clue_count": 3,
        "phase": "exploration",
        "inventory": ["火把", "青铜徽章"],
        "lantern_lit": True,
    }
    assert evaluate_condition("hp > 50 and '青铜徽章' in inventory", env) is True
    assert evaluate_condition("clue_count >= 2 and phase == 'exploration'", env) is True
    assert evaluate_condition("not lantern_lit or clue_count == 3", env) is True
    assert evaluate_condition("hp - 20 == 60 and clue_count < 2", env) is False
    assert evaluate_condition("missing_var >= 1", env) is False

    blocked = 0
    for evil in EVAL_ESCAPE_VECTORS:
        with pytest.raises(UnsafeConditionError):
            evaluate_condition(evil, env)
        blocked += 1
    assert blocked == len(EVAL_ESCAPE_VECTORS)


# ------------------------------------------------------------------
# 2. Type-1 Card: Multi-Greeting + Recursive/Sticky/Cooldown/Depth Lorebook
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_card_type1_greetings_recursive_sticky_cooldown_delay_and_depth_cache(
    tmp_path: Path,
) -> None:
    """Exit Gate: Type-1 card imports cleanly, recursion stops at depth=3 without infinite loop,
    Sticky/Cooldown/Delay/Probability work, and depth insertion keeps Seg 1 & Seg 2 100% stable.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=[
            "星盘指向子夜秘库。",
            "我们继续观察星轨。",
            "天穹骤暗，环食开始了。",
        ]
    )
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner])
    runtime = app.state.runtime

    raw_type1 = (FIXTURES_DIR / "card_type1_greetings_lorebook.json").read_bytes()
    imp = runtime.character.import_card(raw_type1, "type1.json", companion_id="stargazer")
    assert imp.greetings_count == 3
    assert imp.lore_entries_count == 8
    runtime.memory.get_store("stargazer")

    # Unit-verify recursive depth cap=3 + cycle guard (rec_depth0 -> 1 -> 2 -> 3, NOT 4!)
    lore_engine = LorebookEngine(runtime.bundle)
    diag: dict[str, object] = {}
    rec_hits = lore_engine.match(
        "stargazer",
        "我拿起黄铜星盘。",
        token_budget=2048,
        session_key="rec_test",
        turn_index=1,
        max_recursion_depth=3,
        diagnostics=diag,
    )
    rec_ids = {e.entry_id for e in rec_hits}
    assert {
        "rec_depth0_astrolabe",
        "rec_depth1_vault",
        "rec_depth2_scroll",
        "rec_depth3_corridor",
    }.issubset(rec_ids)
    assert "rec_depth4_unreachable" not in rec_ids

    # Unit-verify Sticky=2 + Cooldown=2 + Delay=3
    lore_engine.reset_session("stargazer")
    # Turn 1: trigger "暴雪" (sticky=2 stays active turns 2-3; cooldown=2 blocks turns 4-5)
    t1 = lore_engine.match(
        "stargazer", "外面突降暴雪，抬头看天穹。", 2048, session_key="sc_test", turn_index=1
    )
    assert any(e.entry_id == "sticky_cooldown_blizzard" for e in t1)
    assert not any(e.entry_id == "delayed_eclipse" for e in t1)  # delay=3

    # Turn 2: no keyword "暴雪", but sticky carries it!
    t2 = lore_engine.match("stargazer", "倒一杯热茶。", 2048, session_key="sc_test", turn_index=2)
    assert any(e.entry_id == "sticky_cooldown_blizzard" for e in t2)

    # Turn 3: sticky still active (1+2=3), AND delay=3 now allows "天穹" to trigger!
    t3 = lore_engine.match("stargazer", "再看一眼天穹。", 2048, session_key="sc_test", turn_index=3)
    assert any(e.entry_id == "sticky_cooldown_blizzard" for e in t3)
    assert any(e.entry_id == "delayed_eclipse" for e in t3)

    # Turn 4 & 5: sticky expired, cooldown=2 blocks "暴雪" even when keyword appears!
    t4 = lore_engine.match("stargazer", "暴雪又来了！", 2048, session_key="sc_test", turn_index=4)
    assert not any(e.entry_id == "sticky_cooldown_blizzard" for e in t4)
    t5 = lore_engine.match("stargazer", "暴雪还在下！", 2048, session_key="sc_test", turn_index=5)
    assert not any(e.entry_id == "sticky_cooldown_blizzard" for e in t5)

    # Turn 6: cooldown finished, "暴雪" triggers again!
    t6 = lore_engine.match(
        "stargazer", "暴雪再次席卷山顶。", 2048, session_key="sc_test", turn_index=6
    )
    assert any(e.entry_id == "sticky_cooldown_blizzard" for e in t6)

    # Probability test with deterministic RNG
    prob_entry = LoreEntry(
        entry_id="prob_zero",
        title="零概率条目",
        content="永不触发",
        keys=["测试"],
        probability=0.0,
    )
    lore_engine.save_entries(
        "stargazer", [*lore_engine.load_entries("stargazer"), prob_entry]
    )
    p_hits = lore_engine.match(
        "stargazer", "测试一下", 2048, rng=random.Random(42)
    )
    assert not any(e.entry_id == "prob_zero" for e in p_hits)

    # End-to-end RP turns: verify depth=1 & depth=2 Lorebook injection NEVER pollutes Seg 1 / Seg 2!
    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        r1 = await client.post(
            "/api/v1/companions/stargazer/chat",
            headers=headers,
            json={
                "session_id": "rp_star",
                "content": "我想看看星盘。",
                "mode": "rp",
                "workspace_id": "star_arc",
            },
        )
        assert r1.status_code == 200
        b1 = mock_router.call_history[0].bundle
        assert b1 is not None
        # Constant lore in Seg 1; depth=1/2 lore lands strictly in depth_injections!
        assert "白露天文台" in b1.static_prefix
        assert "子夜秘库" not in b1.static_prefix
        assert "子夜秘库" not in b1.semi_static_hot
        assert any(
            d.entry_id == "lore:rec_depth1_vault" and d.depth == 1
            for d in b1.depth_injections
        )
        assert any(
            d.entry_id == "lore:rec_depth2_scroll" and d.depth == 2
            for d in b1.depth_injections
        )

        wire1 = bundle_to_chat_messages(b1)
        assert wire1[-1]["role"] == "user"
        assert any("子夜秘库" in str(m["content"]) for m in wire1[1:-1])

        # Turn 2 without triggering recursion -> Seg 1 & Seg 2 remain 100% byte-identical!
        clock.advance(7200, session_key="stargazer")
        r2 = await client.post(
            "/api/v1/companions/stargazer/chat",
            headers=headers,
            json={
                "session_id": "rp_star",
                "content": "继续喝口热茶吧。",
                "mode": "rp",
                "workspace_id": "star_arc",
            },
        )
        assert r2.status_code == 200
        b2 = mock_router.call_history[1].bundle
        assert b2 is not None
        assert b2.static_prefix.encode("utf-8") == b1.static_prefix.encode("utf-8")
        assert b2.semi_static_hot.encode("utf-8") == b1.semi_static_hot.encode("utf-8")

        t2_trace = (
            await client.get(
                f"/api/v1/companions/stargazer/traces/{r2.json()['turn_id']}", headers=headers
            )
        ).json()["trace"]
        assert t2_trace["prefix_diff"]["stable"] is True
        assert t2_trace["prefix_diff"]["changed_items"] == []


# ------------------------------------------------------------------
# 3. Type-2 Card: Dual-View Regex + Pure HTML/CSS Status Bar + Quick Actions
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_card_type2_dual_view_regex_html_statusbar_and_chat_mode_minimal(
    tmp_path: Path,
) -> None:
    """Exit Gate: Type-2 card extracts regex_scripts, preserves raw_content for DB/LLM,
    renders sanitized pure HTML/CSS status bar + quick actions in RP mode, and keeps chat plain.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    raw_reply = (
        "窗外海浪拍打车窗，列车长低声提醒。\n\n"
        "[HUD|车厢=2号餐车|时速=110km/h|车票=检票完成]\n"
        "[CHOICE|继续往前走|我推开2号餐车的门继续往前走。]"
        "<script>alert('should-be-stripped')</script>"
    )
    mock_router = MockModelRouter(
        scripted_responses=[
            raw_reply,
            "好的，我们进入1号车厢。",
            raw_reply,
        ]
    )
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, principals=[owner])
    runtime = app.state.runtime

    raw_type2 = json.loads((FIXTURES_DIR / "card_type2_regex_statusbar.json").read_text("utf-8"))
    png_bytes = build_png_with_card(raw_type2, keyword="ccv3")
    imp = runtime.character.import_card(png_bytes, "train_conductor.png", companion_id="conductor")
    assert imp.regex_scripts_count == 2
    runtime.memory.get_store("conductor")

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Greetings in RP workspace carry dual-view display_content + quick_actions
        g_res = await client.get(
            "/api/v1/companions/conductor/greetings",
            headers=headers,
            params={"session_id": "train_s1", "workspace_id": "night_train"},
        )
        assert g_res.status_code == 200
        g0 = g_res.json()["greetings"][0]
        assert "[HUD|" in g0["content"]
        assert "cc-status-card" in g0["display_content"]
        assert len(g0["quick_actions"]) == 2

        # RP Turn 1: raw_content preserved in DB/LLM, display_reply rendered safely without <script>
        r1 = await client.post(
            "/api/v1/companions/conductor/chat",
            headers=headers,
            json={
                "session_id": "train_s1",
                "content": "去2号餐车看看。",
                "mode": "rp",
                "workspace_id": "night_train",
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert "[HUD|车厢=2号餐车|时速=110km/h|车票=检票完成]" in body1["reply"]
        assert "cc-status-card" in body1["display_reply"]
        assert "车厢: 2号餐车" in body1["display_reply"]
        assert "<script" not in body1["display_reply"].lower()
        assert body1["quick_actions"] == [
            {"label": "继续往前走", "prompt": "我推开2号餐车的门继续往前走。"}
        ]

        # Turn 2: LLM recent_window MUST receive raw_content ([HUD|...]), NOT HTML markup!
        r2 = await client.post(
            "/api/v1/companions/conductor/chat",
            headers=headers,
            json={
                "session_id": "train_s1",
                "content": "我推开2号餐车的门继续往前走。",
                "mode": "rp",
                "workspace_id": "night_train",
            },
        )
        assert r2.status_code == 200
        sent_window = mock_router.call_history[1].bundle.recent_window  # type: ignore[union-attr]
        asst_hist = [m.content for m in sent_window if m.role == "assistant"]
        assert any("[HUD|车厢=2号餐车" in txt for txt in asst_hist)
        assert all("cc-status-card" not in txt for txt in asst_hist)

        # Companion chat mode stays plain minimal bubble (no HTML status card injection!)
        r_chat = await client.post(
            "/api/v1/companions/conductor/chat",
            headers=headers,
            json={
                "session_id": "chat_plain",
                "content": "今天辛苦啦。",
                "mode": "chat",
            },
        )
        assert r_chat.status_code == 200
        assert "cc-status-card" not in r_chat.json()["display_reply"]
        assert r_chat.json()["quick_actions"] == []


# ------------------------------------------------------------------
# 4. Type-3 Card + Theater Showcase: MVU Schema, G2 Isolation, Branch Rollback
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_card_type3_mvu_schema_validation_g2_isolation_and_branch_rollback(
    tmp_path: Path,
) -> None:
    """Exit Gate: Type-3 MVU card validates Schema/bounds via StateManager.propose_and_commit(),
    gates Lorebook by AST condition, maintains 0% reality USER.md/MEMORY.md pollution (G2),
    and rolls back MVU workspace_vars accurately when switching conversation branches!
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock("Asia/Shanghai")
    mock_router = MockModelRouter(
        scripted_responses=[
            (
                "我们在坍塌的石柱旁找到了青铜徽章，同时警戒升级。\n"
                '<mvu_update>{"inventory": {"op": "append", "value": "青铜徽章"}, '
                '"alert_level": {"op": "inc", "value": 2}, "phase": "exploration"}</mvu_update>'
            ),
            (
                "你举起青铜徽章推开石门，内殿暗梯显现，但你被落石擦伤。\n"
                '<mvu_update>{"hp": {"op": "dec", "value": 35}}</mvu_update>'
            ),
            (
                "另一条分支：我们选择先撤回营地休整。\n"
                '<mvu_update>{"phase": "retreat", "hp": 95}</mvu_update>'
            ),
        ]
    )
    owner = _make_owner()
    chat_only = _make_chat_only("ruins_guide")
    app = create_app(cfg, model_router=mock_router, clock=clock, principals=[owner, chat_only])
    runtime = app.state.runtime

    raw_type3 = (FIXTURES_DIR / "card_type3_mvu_schema.json").read_bytes()
    imp = runtime.character.import_card(raw_type3, "ruins_guide.json", companion_id="ruins_guide")
    assert imp.mvu_vars_count == 5
    runtime.memory.get_store("ruins_guide")

    # Record baseline reality USER.md & MEMORY.md for G2 zero-pollution check
    orig_user_md = runtime.bundle.read_user("ruins_guide")
    orig_memory_md = runtime.bundle.read_memory_md("ruins_guide")

    # G2 hard boundary: attempting to write MVU var to "character" scope MUST fail!
    with pytest.raises(MVUValidationError, match="workspace:"):
        await runtime.state_manager.propose_and_commit(
            "ruins_guide",
            "illegal_scope_turn",
            StateChangeProposal(
                reason="illegal_character_scope",
                var_patches=[VarPatch(scope="character", path="hp", op="set", value=10)],
            ),
        )

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Fail-closed auth checks on new S2 endpoints
        assert (
            await client.get("/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars")
        ).status_code == 401
        assert (
            await client.get("/api/v1/companions/ruins_guide/lorebook")
        ).status_code == 401
        # Chat-only token cannot mutate Lorebook (admin required -> 403)
        r_forbid = await client.put(
            "/api/v1/companions/ruins_guide/lorebook/entries/mvu_gated_inner_sanctum",
            headers={"Authorization": f"Bearer {chat_only.token}"},
            json={"enabled": False},
        )
        assert r_forbid.status_code == 403

        # Schema boundary rejection via REST PATCH: hp=999 > maximum 100 -> 400 (atomic, unchanged!)
        r_bad_bound = await client.patch(
            "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars",
            headers=headers,
            json={"patches": [{"path": "hp", "op": "set", "value": 999}]},
        )
        assert r_bad_bound.status_code == 400
        # Schema enum rejection
        r_bad_enum = await client.patch(
            "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars",
            headers=headers,
            json={"patches": [{"path": "phase", "op": "set", "value": "invalid_phase"}]},
        )
        assert r_bad_enum.status_code == 400
        # Schema additionalProperties=false rejection
        r_bad_unknown = await client.patch(
            "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars",
            headers=headers,
            json={"patches": [{"path": "hacked_var", "op": "set", "value": 1}]},
        )
        assert r_bad_unknown.status_code == 400

        # Confirm state untouched after rejected patches
        vars0 = (
            await client.get(
                "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars", headers=headers
            )
        ).json()
        assert vars0["vars"]["hp"] == 80
        assert vars0["vars"]["alert_level"] == 1
        assert vars0["vars"]["phase"] == "camp"

        # Turn 1: Before getting 青铜徽章 & alert_level=3, AST-gated lore MUST NOT trigger!
        r1 = await client.post(
            "/api/v1/companions/ruins_guide/chat",
            headers=headers,
            json={
                "session_id": "mvu_s1",
                "content": "我们检查一下石门周围。",
                "mode": "rp",
                "workspace_id": "ruins_arc",
            },
        )
        assert r1.status_code == 200
        t1 = (
            await client.get(
                f"/api/v1/companions/ruins_guide/traces/{r1.json()['turn_id']}", headers=headers
            )
        ).json()["trace"]
        assert t1["triggered_lore"] == []
        # Reply display strips <mvu_update> cleanly
        assert "<mvu_update>" not in r1.json()["display_reply"]
        node_turn1 = r1.json()["tree"]["assistant_node_id"]
        ver_turn1 = r1.json()["tree"]["state_version"]

        # Verify Turn 1 MVU commit succeeded via StateManager
        vars1 = (
            await client.get(
                "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars", headers=headers
            )
        ).json()
        assert "青铜徽章" in vars1["vars"]["inventory"]
        assert vars1["vars"]["alert_level"] == 3
        assert vars1["vars"]["phase"] == "exploration"
        assert vars1["vars"]["hp"] == 80

        # Turn 2: Now hp=80>50, '青铜徽章' in inventory, alert_level>=3 & phase=='exploration'
        # -> BOTH AST-gated Lorebook entries MUST trigger at depth=1 without breaking Seg 1/2!
        b1 = mock_router.call_history[0].bundle
        r2 = await client.post(
            "/api/v1/companions/ruins_guide/chat",
            headers=headers,
            json={
                "session_id": "mvu_s1",
                "content": "把青铜徽章按在石门上试试。",
                "mode": "rp",
                "workspace_id": "ruins_arc",
            },
        )
        assert r2.status_code == 200
        b2 = mock_router.call_history[1].bundle
        assert b1 is not None and b2 is not None
        assert b2.static_prefix.encode("utf-8") == b1.static_prefix.encode("utf-8")
        assert b2.semi_static_hot.encode("utf-8") == b1.semi_static_hot.encode("utf-8")

        t2 = (
            await client.get(
                f"/api/v1/companions/ruins_guide/traces/{r2.json()['turn_id']}", headers=headers
            )
        ).json()["trace"]
        trig_ids = {e["entry_id"] for e in t2["triggered_lore"]}
        assert trig_ids == {"mvu_gated_inner_sanctum", "mvu_gated_boss_phase"}
        assert t2["prefix_diff"]["stable"] is True

        # After Turn 2, hp dropped by 35 -> hp == 45!
        vars2 = (
            await client.get(
                "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars", headers=headers
            )
        ).json()
        assert vars2["vars"]["hp"] == 45

        # Swipe regenerate on Turn 2: rolls back to pre-Turn2 (hp=80), then applies retreat (hp=95)
        node_turn2 = r2.json()["tree"]["assistant_node_id"]
        r_sw_regen = await client.post(
            f"/api/v1/companions/ruins_guide/tree/nodes/{node_turn2}/swipe",
            headers=headers,
            json={"action": "regenerate", "mode": "rp"},
        )
        assert r_sw_regen.status_code == 200
        vars_sw = (
            await client.get(
                "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars", headers=headers
            )
        ).json()
        assert vars_sw["vars"]["hp"] == 95
        assert vars_sw["vars"]["phase"] == "retreat"

        # Activate earlier branch (Turn 1 node) -> MVU workspace_vars MUST roll back precisely!
        r_rb = await client.post(
            f"/api/v1/companions/ruins_guide/tree/nodes/{node_turn1}/activate",
            headers=headers,
            json={"make_leaf": True},
        )
        assert r_rb.status_code == 200
        assert r_rb.json()["restored_from_version"] == ver_turn1

        vars_rolled_back = (
            await client.get(
                "/api/v1/companions/ruins_guide/workspaces/ruins_arc/vars", headers=headers
            )
        ).json()
        assert vars_rolled_back["vars"]["hp"] == 80
        assert vars_rolled_back["vars"]["phase"] == "exploration"
        assert vars_rolled_back["vars"]["alert_level"] == 3
        assert "青铜徽章" in vars_rolled_back["vars"]["inventory"]

        # G2 Verification: 0% pollution of reality USER.md, MEMORY.md, or character-scope memories!
        assert runtime.bundle.read_user("ruins_guide") == orig_user_md
        assert runtime.bundle.read_memory_md("ruins_guide") == orig_memory_md
        char_mems = await runtime.memory.list_memories("ruins_guide", scope="character")
        assert not any("青铜徽章" in m.content or "石门" in m.content for m in char_mems)


@pytest.mark.asyncio
async def test_theater_showcase_template_full_s2_features_and_lorebook_crud(tmp_path: Path) -> None:
    """Verify upgraded official `theater_showcase` template ships with multi-greetings,
    MVU schema, dual-view regex status bar + quick actions, and recursive/conditional Lorebook.
    """
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    mock_router = MockModelRouter(
        scripted_responses=[
            (
                "他推开樟木柜，取出一份泛黄的航行证词。\n\n"
                "[STATUS|地点=玻璃花房暗层|雾浓=55%|线索=3|信赖=50]\n"
                "[ACTION|翻看十三号航行页|我接过泛黄的航行证词，翻到被撕过的第十三页。]\n"
                '<mvu_update>{"location": "玻璃花房暗层", "clue_count": 3, '
                '"trust_score": 50}</mvu_update>'
            )
        ]
    )
    owner = _make_owner()
    app = create_app(cfg, model_router=mock_router, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_from_template("mist", EXAMPLES_DIR / "theater_showcase")
    runtime.memory.get_store("mist")

    headers = {"Authorization": f"Bearer {owner.token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Check Lorebook API lists groups & cache hints and rejects unsafe AST condition on create
        lb_res = await client.get("/api/v1/companions/mist/lorebook", headers=headers)
        assert lb_res.status_code == 200
        lb_data = lb_res.json()
        assert lb_data["total"] >= 7
        assert "mvu_gated" in lb_data["groups"]
        assert any(e["cache_hint"] == "static_prefix" for e in lb_data["entries"])
        assert any(e["cache_hint"] == "depth_1" for e in lb_data["entries"])

        r_evil_lore = await client.post(
            "/api/v1/companions/mist/lorebook/entries",
            headers=headers,
            json={
                "entry_id": "evil_cond",
                "title": "恶作剧条件",
                "content": "不应该被保存",
                "keys": ["暗门"],
                "condition": "__import__('os').system('id')",
            },
        )
        assert r_evil_lore.status_code == 400

        # Manually advance MVU vars via API to unlock `secret_vault_reveal` (clue>=2 and trust>=40)
        r_patch = await client.patch(
            "/api/v1/companions/mist/workspaces/mist_harbor/vars",
            headers=headers,
            json={
                "patches": [
                    {"path": "clue_count", "op": "set", "value": 2},
                    {"path": "trust_score", "op": "set", "value": 45},
                ]
            },
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["vars"]["clue_count"] == 2

        # Run RP turn mentioning 钟楼 & 档案: recursive chain + MVU-gated vault + HTML HUD
        r_chat = await client.post(
            "/api/v1/companions/mist/chat",
            headers=headers,
            json={
                "session_id": "show_s1",
                "content": "钟楼响了，我们打开樟木柜查档案真相吧。",
                "mode": "rp",
                "workspace_id": "mist_harbor",
            },
        )
        assert r_chat.status_code == 200
        chat_data = r_chat.json()
        assert "cc-status-card" in chat_data["display_reply"]
        assert "玻璃花房暗层" in chat_data["display_reply"]
        assert "<mvu_update>" not in chat_data["display_reply"]
        assert chat_data["quick_actions"] == [
            {
                "label": "翻看十三号航行页",
                "prompt": "我接过泛黄的航行证词，翻到被撕过的第十三页。",
            }
        ]

        trace = (
            await client.get(
                f"/api/v1/companions/mist/traces/{chat_data['turn_id']}", headers=headers
            )
        ).json()["trace"]
        trig_ids = {e["entry_id"] for e in trace["triggered_lore"]}
        # Recursive chain (tidal_bell_tower -> sunken_ship_ledger -> brass_key_cipher) + MVU gated!
        assert {
            "tidal_bell_tower",
            "sunken_ship_ledger",
            "brass_key_cipher",
            "secret_vault_reveal",
        }.issubset(trig_ids)
