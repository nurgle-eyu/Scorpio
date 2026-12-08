import asyncio
from datetime import UTC, datetime

import httpx

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal


async def test_idle_dream_uses_persisted_turns_from_both_http_interfaces(tmp_path):
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.memory.auto_dream_min_turns = 2
    cfg.memory.auto_dream_idle_hours = 1
    clock = VirtualClock("UTC", fixed_time=datetime(2026, 12, 1, tzinfo=UTC))
    owner = AuthPrincipal(name="owner", token="dream-test-owner")
    app = create_app(cfg, clock=clock, principals=[owner])
    runtime = app.state.runtime
    runtime.bundle.init_companion("linwan")
    store = runtime.memory.get_store("linwan")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers={"Authorization": f"Bearer {owner.token}"},
    ) as client:
        rest = await client.post(
            "/api/v1/companions/linwan/chat", json={"content": "今天下雨，回家泡了红茶。"}
        )
        assert rest.status_code == 200
        clock.advance(3600)
        await runtime.maybe_run_silent_dream("linwan")
        assert store.get_last_maintenance_run("auto_dream") is None
        openai = await client.post(
            "/v1/chat/completions",
            json={
                "model": "companion:linwan",
                "messages": [{"role": "user", "content": "周末我要去书店看看。"}],
            },
        )
        assert openai.status_code == 200
    await runtime.shutdown()

    restarted = create_app(cfg, clock=clock, principals=[owner]).state.runtime
    restarted_store = restarted.memory.get_store("linwan")
    await restarted.maybe_run_silent_dream("linwan")
    assert restarted_store.get_last_maintenance_run("auto_dream") is None
    async with restarted._track_turn("linwan"):
        clock.advance(3600)
        await restarted.maybe_run_silent_dream("linwan")
        assert restarted_store.get_last_maintenance_run("auto_dream") is None
    notice: asyncio.Queue[None] = asyncio.Queue(maxsize=1)
    restarted.dream_notices["linwan"] = {notice}
    restarted.start_maintenance()
    try:
        restarted.set_time_travel("linwan", offset_seconds=3600)
        await asyncio.wait_for(notice.get(), timeout=5)
        first_dream = restarted_store.get_last_maintenance_run("auto_dream")
        assert first_dream is not None
        clock.advance(3600)
        await restarted.maybe_run_silent_dream("linwan")
        assert restarted_store.get_last_maintenance_run("auto_dream") == first_dream
    finally:
        await restarted.shutdown()
