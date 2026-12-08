"""Integration regressions from the v0.3 S1–S3 review."""

import asyncio
from pathlib import Path

import httpx
import pytest

from companion_core.config import AppConfig
from companion_core.core.coalescer import TurnCoalescer
from companion_core.core.types import (
    IncomingMessage,
    InteractionMode,
    LoreEntry,
    PrefixItemDigest,
    TurnCommitPayload,
    VarPatch,
)
from companion_core.llm.context_assembler import compute_prefix_diff
from companion_core.llm.mock_router import MockModelRouter
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal


@pytest.fixture
async def app(tmp_path):
    config = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    config.features.character_lorebook = True
    owner = AuthPrincipal(
        name="review",
        token="review",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )
    app = create_app(
        config, model_router=MockModelRouter(scripted_responses=["OK"] * 10), principals=[owner]
    )
    runtime = app.state.runtime
    runtime.bundle.init_from_template("show", Path("companions/examples/theater_showcase"))
    yield app
    await runtime.shutdown()


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost/api/v1/companions/show/",
        headers={"Authorization": "Bearer review"},
    ) as client:
        yield client


@pytest.mark.parametrize("mode", ["rp", "writing"])
async def test_default_workspace_isolated_from_chat(app, client, mode):
    response = await client.post("chat", json={"content": "fiction-only", "mode": mode})
    assert response.status_code == 200
    tree = (await client.get("tree", params={"mode": mode})).json()
    assert tree["scope"] == "workspace:default"
    assert tree["active_path"][0]["content"] == "fiction-only"
    response = await client.post("chat", json={"content": "ordinary chat"})
    assert response.status_code == 200
    trace = app.state.runtime.get_trace("show", response.json()["turn_id"])
    assert trace["segments"]["recent_window_count"] == 1


async def test_debounce_isolates_simultaneous_modes():
    coalescer = TurnCoalescer(debounce_ms=10)

    def message(mode):
        return IncomingMessage(
            companion_id="show", session_id="same", msg_id=mode.value, mode=mode, content=mode.value
        )

    chat, story = await asyncio.gather(
        *(
            coalescer.submit(message(mode))
            for mode in (InteractionMode.CHAT, InteractionMode.WRITING)
        )
    )
    assert (chat.scope, chat.merged_content) == ("character", "chat")
    assert (story.scope, story.merged_content) == ("workspace:default", "writing")


async def test_branch_restore_preserves_other_workspace_values_and_schema(app):
    rt = app.state.runtime
    _, trace = await rt.run_turn(
        companion_id="show",
        session_id="s",
        workspace_id="a",
        mode=InteractionMode.RP,
        content="start",
    )
    for workspace, value in (("a", 62), ("b", 83)):
        await rt.patch_workspace_vars(
            "show",
            workspace,
            [VarPatch(scope=f"workspace:{workspace}", path="fog", value=value)],
            schema={"type": "object", "properties": {"fog": {"type": "integer"}}},
        )
    before = await rt.get_workspace_vars("show", "b")
    await rt.activate_branch("show", trace["tree"]["assistant_node_id"])
    after = await rt.get_workspace_vars("show", "b")
    assert after["vars"] == before["vars"]
    assert after["schema"] == before["schema"]
    assert "fog" not in (await rt.get_workspace_vars("show", "a"))["vars"]


async def test_legacy_history_still_visible_after_second_tree_turn(app):
    rt = app.state.runtime
    await rt.memory.commit_turn(
        "show",
        TurnCommitPayload(
            turn_id="legacy",
            session_id="s",
            scope="workspace:old",
            user_content="legacy question",
            assistant_content="legacy answer",
            created_at="2026-01-01T00:00:00Z",
        ),
    )
    for msg in ("new one", "new two"):
        ctx, _ = await rt.run_turn(
            companion_id="show",
            session_id="s",
            workspace_id="old",
            mode=InteractionMode.RP,
            content=msg,
        )
        history = [m.content for m in ctx.context_bundle.recent_window]
        assert history[:2] == ["legacy question", "legacy answer"]
        assert history.count("legacy question") == 1


async def test_rewound_branch_excludes_keywords_and_sticky_state(app):
    rt = app.state.runtime
    rt.upsert_lorebook_entry(
        "show",
        LoreEntry(entry_id="abandoned", keys=["old_keyword"], content="old branch fact", sticky=5),
    )

    async def turn(text):
        return await rt.run_turn(
            companion_id="show",
            session_id="s",
            workspace_id="fiction",
            mode=InteractionMode.RP,
            content=text,
        )

    _, root = await turn("begin")
    ctx, old = await turn("old_keyword")
    assert "abandoned" in {entry.entry_id for entry in ctx.triggered_lore}
    await rt.activate_branch("show", root["tree"]["assistant_node_id"], make_leaf=True)
    ctx, _ = await turn("choose a different route")
    assert "abandoned" not in {entry.entry_id for entry in ctx.triggered_lore}
    await rt.activate_branch("show", old["tree"]["assistant_node_id"])
    ctx, _ = await turn("continue")
    assert "abandoned" in ctx.metadata["lore_diagnostics"]["sticky_carried_ids"]


async def test_duplicate_chapter_creation_preserves_winner(client):
    async def create(url, text):
        return await client.put(url, json={"create_only": True, "content": text})

    for i in range(12):
        url = f"workspaces/story{i}/docs/ch.md"
        results = await asyncio.gather(create(url, "first"), create(url, "second"))
        statuses = [r.status_code for r in results]
        assert sorted(statuses) == [200, 409], [r.text for r in results]
        winner = ["first", "second"][statuses.index(200)]
        assert (await client.get(url)).json()["content"] == winner


async def test_concurrent_rewrites_preserve_winner(client):
    url = "workspaces/story/docs/ch.md"
    assert (await client.put(url, json={"content": "left right"})).status_code == 200

    async def accept(text):
        return await client.post(
            "workspaces/story/rewrite/decision",
            json={
                "doc_name": "ch.md",
                "action": "accept",
                "rewrite_id": text.split()[0],
                "expected_doc_content": "left right",
                "updated_doc_content": text,
            },
        )

    results = await asyncio.gather(accept("LEFT right"), accept("left RIGHT"))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(r.json()["doc_content"] for r in results if r.status_code == 200)
    assert (await client.get(url)).json()["content"] == winner


def test_prefix_order_only_change_identifies_moved_items():
    def item(name):
        return PrefixItemDigest(
            segment="static_prefix", item_id=name, label=name, sha256=name, length=1
        )

    a, b = item("a"), item("b")
    report = compute_prefix_diff([a, b], [b, a])
    assert not report.segment1_stable and report.segment2_stable
    assert [(c.item_id, c.change_type) for c in report.changed_items] == [
        ("a", "moved"),
        ("b", "moved"),
    ]
    repeated = compute_prefix_diff([a, a, b], [a, b])
    assert [(c.item_id, c.change_type) for c in repeated.changed_items] == [("a", "removed")]
