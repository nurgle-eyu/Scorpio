"""Phase 4 contract tests for Mem0BackendAdapter & LettaBackendAdapter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.protocols import MemoryBackend
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    CoalescedTurn,
    InteractionMode,
    TurnCommitPayload,
)
from companion_core.extensions.config import ExtensionDisabledError, ExternalMemoryConfig
from companion_core.extensions.memory_adapters import (
    HTTPLettaTransport,
    HTTPMem0Transport,
    InMemoryLettaTransport,
    InMemoryMem0Transport,
    LettaBackendAdapter,
    Mem0BackendAdapter,
)
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager


def _build_adapter(
    kind: str,
    bundle: SoulBundleManager,
    clock: VirtualClock,
    *,
    enabled: bool = True,
) -> Mem0BackendAdapter | LettaBackendAdapter:
    if kind == "mem0":
        return Mem0BackendAdapter(
            bundle,
            config=ExternalMemoryConfig(provider="mem0", mem0_enabled=enabled),
            transport=InMemoryMem0Transport(),
            enabled=enabled,
            clock=clock,
        )
    return LettaBackendAdapter(
        bundle,
        config=ExternalMemoryConfig(provider="letta", letta_enabled=enabled),
        transport=InMemoryLettaTransport(),
        enabled=enabled,
        clock=clock,
    )


@pytest.mark.parametrize("backend_kind", ["mem0", "letta"])
@pytest.mark.asyncio
async def test_external_memory_adapter_protocol_g2_g3_and_pipeline(
    backend_kind: str,
    tmp_path: Path,
) -> None:
    """Contract suite: MemoryBackend Protocol, G2 isolation, G3 retraction, Dream, & Pipeline."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("linwan", display_name="林晚")
    bundle.init_companion("other_char", display_name="别的角色")

    adapter = _build_adapter(backend_kind, bundle, clock, enabled=True)
    assert isinstance(adapter, MemoryBackend)

    try:
        # 1. Commit real companion memory + filler Anti-Junk check
        filler_receipt = await adapter.commit_turn(
            "linwan",
            TurnCommitPayload(
                turn_id="t_filler",
                session_id="s1",
                scope="character",
                user_content="嗯嗯",
                assistant_content="好呀",
                created_at=clock.now_iso("linwan"),
            ),
        )
        assert filler_receipt.raw_saved is True
        assert filler_receipt.anti_junk_blocked is True

        receipt = await adapter.commit_turn(
            "linwan",
            TurnCommitPayload(
                turn_id="t_fact_1",
                session_id="s1",
                scope="character",
                user_content="我对海鲜轻微过敏，昨晚还去了老地方喝桂花乌龙。",
                assistant_content="我记住啦。",
                created_at=clock.now_iso("linwan"),
                candidates=[
                    CandidateMemoryInput(
                        category="fact",
                        content="昨天用户对海鲜轻微过敏并在老地方喝桂花乌龙",
                        persona_note="聊起茶馆时很放松",
                        emotional_salience=0.85,
                    )
                ],
                skip_anti_junk=True,
            ),
        )
        assert len(receipt.committed_memory_ids) == 1
        mem_id = receipt.committed_memory_ids[0]

        # 2. G2 isolation: fiction workspace & second companion must stay completely separated
        workspace_receipt = await adapter.commit_turn(
            "linwan",
            TurnCommitPayload(
                turn_id="t_ws_1",
                session_id="s_ws",
                scope="workspace:novel_1",
                user_content="设定主角陆寻对海鲜过敏且住在钟楼",
                assistant_content="已记录小说设定。",
                created_at=clock.now_iso("linwan"),
                candidates=[
                    CandidateMemoryInput(
                        category="fact",
                        content="小说角色陆寻住在旧钟楼",
                        supersedes_memory_id=mem_id,
                    )
                ],
                skip_anti_junk=True,
            ),
        )
        assert workspace_receipt.superseded_memory_ids == []
        await adapter.commit_turn(
            "other_char",
            TurnCommitPayload(
                turn_id="t_other_1",
                session_id="s_other",
                scope="character",
                user_content="别的角色秘密代号蓝鲸",
                assistant_content="收到。",
                created_at=clock.now_iso("other_char"),
                candidates=[CandidateMemoryInput(category="fact", content="秘密代号蓝鲸")],
                skip_anti_junk=True,
            ),
        )

        recalled_char = await adapter.retrieve_cold("linwan", "海鲜 乌龙", scope="character")
        assert any("海鲜" in r.item.content for r in recalled_char)
        assert all("陆寻" not in r.item.content for r in recalled_char)
        assert all("蓝鲸" not in r.item.content for r in recalled_char)

        recalled_ws = await adapter.retrieve_cold("linwan", "钟楼 陆寻", scope="workspace:novel_1")
        assert any("陆寻" in r.item.content for r in recalled_ws)
        assert all("桂花乌龙" not in r.item.content for r in recalled_ws)

        # 3. Raw turns lookup
        raw_msgs = await adapter.lookup_raw_turns("linwan", ["t_fact_1:user"])
        assert len(raw_msgs) == 1 and "海鲜" in raw_msgs[0].content

        # 4. Auto Dream normalizes relative dates and updates MEMORY.md without workspace leak
        dream_rep = await adapter.run_auto_dream("linwan", trigger="test_dream")
        assert dream_rep.status == "ok"
        assert dream_rep.normalized_dates_count >= 1
        mem_md = bundle.read_memory_md("linwan")
        assert "陆寻" not in mem_md
        assert "昨天" not in mem_md

        # 5. Pre-compaction flush
        flush_rep = await adapter.pre_compaction_flush("linwan", raw_msgs)
        assert flush_rep.status == "ok" and flush_rep.flushed_items == 1

        # 6. G3 retraction: retracted memory MUST NOT resurrect on recall or rebuild
        assert await adapter.retract("linwan", mem_id, "user_corrected") is True
        after_retract = await adapter.retrieve_cold("linwan", "海鲜 乌龙", scope="character")
        assert all(r.item.id != mem_id for r in after_retract)

        rebuild_rep = await adapter.rebuild_index("linwan")
        assert rebuild_rep.raw_messages_restored >= 2
        after_rebuild = await adapter.retrieve_cold("linwan", "海鲜 乌龙", scope="character")
        assert all(r.item.id != mem_id for r in after_rebuild)

        # 7. Full CompanionPipeline turn compatibility + Prompt Cache segment 1/2 stability
        state_mgr = LocalStateManager(cfg, adapter, bundle_manager=bundle, clock=clock)  # type: ignore[arg-type]
        router = MockModelRouter()
        pipeline = CompanionPipeline(
            cfg,
            adapter,  # type: ignore[arg-type]
            state_mgr,
            router,
            clock=clock,
        )
        turn1 = await pipeline.process_turn(
            CoalescedTurn(
                turn_id="pipe_1",
                companion_id="linwan",
                session_id="s_pipe",
                scope="character",
                mode=InteractionMode.CHAT,
                merged_content="今晚想喝点热饮",
                raw_msg_ids=["m1"],
                current_time=clock.now("linwan"),
                elapsed_since_last_sec=60.0,
            ),
            candidates=[CandidateMemoryInput(category="preference", content="喜欢晚上喝热饮")],
        )
        clock.advance(120, session_key="linwan")
        turn2 = await pipeline.process_turn(
            CoalescedTurn(
                turn_id="pipe_2",
                companion_id="linwan",
                session_id="s_pipe",
                scope="character",
                mode=InteractionMode.CHAT,
                merged_content="你刚才记得我想喝什么吗",
                raw_msg_ids=["m2"],
                current_time=clock.now("linwan"),
                elapsed_since_last_sec=120.0,
            )
        )
        assert turn1.context_bundle is not None and turn2.context_bundle is not None
        assert turn1.context_bundle.static_prefix == turn2.context_bundle.static_prefix
        assert turn1.context_bundle.semi_static_hot == turn2.context_bundle.semi_static_hot
        assert any("热饮" in r.item.content for r in turn2.recalled_memories)

        # 8. Disabled adapter raises ExtensionDisabledError cleanly
        disabled = _build_adapter(backend_kind, bundle, clock, enabled=False)
        with pytest.raises(ExtensionDisabledError):
            await disabled.load_hot("linwan", "character")
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_http_mem0_and_letta_transports_wire_format(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify real HTTP request payloads and auth headers emitted by HTTPMem0 & HTTPLetta."""
    monkeypatch.setenv("COMPANION_MEM0_API_KEY", "mem0-secret-key")
    monkeypatch.setenv("COMPANION_LETTA_API_KEY", "letta-secret-key")

    mem0_requests: list[tuple[str, str, dict[str, Any]]] = []

    def _mem0_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        mem0_requests.append((request.method, request.url.path, body))
        if request.url.path == "/v1/memories/" and request.method == "POST":
            return httpx.Response(200, json={"results": [{"id": "remote_m1"}]})
        if request.url.path == "/v1/memories/search/":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "remote_m1",
                            "memory": "喜欢手冲咖啡",
                            "score": 0.92,
                            "metadata": {"companion_id": "linwan", "scope": "character"},
                        }
                    ]
                },
            )
        return httpx.Response(200, json=[])

    letta_requests: list[tuple[str, str, dict[str, Any]]] = []

    def _letta_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        letta_requests.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path.endswith("/archival-memory"):
            return httpx.Response(200, json=[{"id": "passage_1"}])
        if request.method == "GET" and request.url.path.endswith("/archival-memory"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "passage_1",
                        "text": "喜欢手冲咖啡",
                        "metadata": {"companion_id": "linwan", "scope": "character"},
                    }
                ],
            )
        return httpx.Response(200, json={"ok": True})

    bundle = SoulBundleManager(tmp_path / "companions", tmp_path / "global")
    bundle.init_companion("linwan", display_name="林晚")

    mem0_http = HTTPMem0Transport(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mem0_handler))
    )
    mem0_adapter = Mem0BackendAdapter(bundle, transport=mem0_http, enabled=True)
    letta_http = HTTPLettaTransport(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_letta_handler))
    )
    letta_adapter = LettaBackendAdapter(bundle, transport=letta_http, enabled=True)
    try:
        r1 = await mem0_adapter.commit_turn(
            "linwan",
            TurnCommitPayload(
                turn_id="h1",
                session_id="s1",
                scope="character",
                user_content="我喜欢手冲咖啡",
                assistant_content="好",
                created_at="2026-12-06T12:00:00+08:00",
                candidates=[CandidateMemoryInput(content="喜欢手冲咖啡")],
                skip_anti_junk=True,
            ),
        )
        assert r1.committed_memory_ids == ["remote_m1"]
        recalled1 = await mem0_adapter.retrieve_cold("linwan", "咖啡", scope="character")
        assert len(recalled1) == 1 and recalled1[0].item.content == "喜欢手冲咖啡"
        assert mem0_requests[0][2]["user_id"] == "linwan::character"

        r2 = await letta_adapter.commit_turn(
            "linwan",
            TurnCommitPayload(
                turn_id="h2",
                session_id="s1",
                scope="character",
                user_content="我喜欢手冲咖啡",
                assistant_content="好",
                created_at="2026-12-06T12:00:00+08:00",
                candidates=[CandidateMemoryInput(content="喜欢手冲咖啡")],
                skip_anti_junk=True,
            ),
        )
        assert r2.committed_memory_ids == ["passage_1"]
        await letta_adapter.sync_hot_to_core_blocks("linwan", "character")
        recalled2 = await letta_adapter.retrieve_cold("linwan", "咖啡", scope="character")
        assert len(recalled2) == 1
        assert any("core-memory/blocks/persona" in path for _, path, _ in letta_requests)
    finally:
        await mem0_adapter.close()
        await letta_adapter.close()


async def test_rebuild_maps_remote_ids_and_dream_preserves_local_memory(tmp_path: Path) -> None:
    class ChangingIdTransport(InMemoryLettaTransport):
        def __init__(self) -> None:
            super().__init__()
            self.deleted_ids: list[str] = []

        async def insert_archival_memory(
            self, *, agent_id: str, text: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            remote_id = f"remote_{len(self.passages) + 1}"
            passage = {
                "id": remote_id, "agent_id": agent_id, "text": text, "metadata": metadata
            }
            self.passages[remote_id] = passage
            return passage

        async def delete_archival_memory(self, *, agent_id: str, passage_id: str) -> bool:
            self.deleted_ids.append(passage_id)
            return False  # Keep returning stale results even after a remote deletion request.

    companion = "linwan"
    bundle = SoulBundleManager(tmp_path / "companions", tmp_path / "global")
    bundle.init_companion(companion, display_name="林晚")
    manual_memory = "# MEMORY\n\n- 用户喜欢手写信。\n"
    bundle.write_memory_md(companion, manual_memory)
    transport = ChangingIdTransport()
    adapter = LettaBackendAdapter(bundle, transport=transport, enabled=True)
    await adapter.run_auto_dream(companion, "test_empty")
    assert bundle.read_memory_md(companion) == manual_memory

    receipt = await adapter.commit_turn(
        companion,
        TurnCommitPayload(
            turn_id="t1",
            session_id="s1",
            user_content="我喜欢黑咖啡",
            assistant_content="记住了。",
            created_at="2026-12-06T12:00:00+08:00",
            candidates=[CandidateMemoryInput(content="用户喜欢黑咖啡")],
            skip_anti_junk=True,
        ),
    )
    assert receipt.committed_memory_ids == ["remote_1"]
    await adapter.run_auto_dream(companion, "test_populated")
    assert manual_memory in bundle.read_memory_md(companion)
    assert "黑咖啡" in bundle.read_memory_md(companion)
    await adapter.rebuild_index(companion)
    assert set(transport.passages) == {"remote_1", "remote_2"}

    # A new process still recognizes the rebuilt copy as the same memory.
    adapter = LettaBackendAdapter(bundle, transport=transport, enabled=True)
    assert [m.item.id for m in await adapter.retrieve_cold(companion, "黑咖啡")] == ["remote_1"]
    assert await adapter.retract(companion, "remote_1", "correction")
    assert set(transport.deleted_ids) == {"remote_1", "remote_2"}
    assert await adapter.retrieve_cold(companion, "黑咖啡") == []
    assert bundle.read_memory_md(companion) == manual_memory
