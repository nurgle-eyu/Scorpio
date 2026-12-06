"""Phase 3 tests: Static Web Debug Console, real server auth/origin regression, & X-Ray workflow."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidStatus

from companion_core.config import AppConfig
from companion_core.core.types import CandidateMemoryInput, TurnCommitPayload
from companion_core.llm.mock_router import MockModelRouter
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LiveConsoleServer:
    """Runs the real FastAPI + static Web Debug Console app on a loopback port."""

    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self._config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
        )
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(f"http://127.0.0.1:{self.port}/healthz", timeout=0.5)
                if resp.status_code == 200:
                    return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("Live Companion Core debug server failed to start within 15s.")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=8.0)


@pytest.mark.asyncio
async def test_debug_console_static_assets_and_security_regression(tmp_path: Path) -> None:
    """Verify static Web UI is served without Node and all unauthorized/cross-origin ops fail."""
    port = _find_free_port()
    cfg = AppConfig(
        data_dir=tmp_path / "companions",
        global_dir=tmp_path / "global",
    )
    cfg.server.host = "127.0.0.1"
    cfg.server.port = port
    cfg.features.input_debounce_ms = 0

    owner_token = "phase3-owner-secret-token"
    chat_only_token = "phase3-chat-only-token"
    alpha_only_token = "phase3-alpha-only-token"

    principals = [
        AuthPrincipal(
            name="owner",
            token=owner_token,
            allowed_companions=frozenset({"*"}),
            scopes=frozenset({"chat", "admin", "debug"}),
        ),
        AuthPrincipal(
            name="chat_only",
            token=chat_only_token,
            allowed_companions=frozenset({"*"}),
            scopes=frozenset({"chat"}),
        ),
        AuthPrincipal(
            name="alpha_admin",
            token=alpha_only_token,
            allowed_companions=frozenset({"alpha"}),
            scopes=frozenset({"chat", "admin", "debug"}),
        ),
    ]

    app = create_app(cfg, model_router=MockModelRouter(), principals=principals)
    runtime = app.state.runtime
    runtime.bundle.init_companion("alpha", display_name="阿尔法")
    runtime.bundle.init_companion("beta", display_name="贝塔")
    runtime.memory.get_store("alpha")
    runtime.memory.get_store("beta")

    # Seed one turn & memory on beta so X-Ray / memory edit / Dream targets exist
    _, beta_trace = await runtime.run_turn(
        companion_id="beta",
        session_id="seed_sess",
        content="记得我每周三晚上七点都要去学吉他，对花生严重过敏。",
    )
    beta_turn_id = beta_trace["turn_id"]
    seed_receipt = await runtime.memory.commit_turn(
        "beta",
        TurnCommitPayload(
            turn_id="turn_seed_mem",
            session_id="seed_sess",
            scope="character",
            user_content="我最喜欢喝手冲曼特宁咖啡",
            assistant_content="记住啦",
            created_at=runtime.clock.now_iso("beta"),
            candidates=[
                CandidateMemoryInput(
                    category="preference",
                    content="用户最喜欢喝手冲曼特宁咖啡",
                    persona_note="聊到咖啡时挺开心的",
                    emotional_salience=0.7,
                )
            ],
            skip_anti_junk=True,
        ),
    )
    beta_mem_id = seed_receipt.committed_memory_ids[0]

    server = _LiveConsoleServer(app, port)
    server.start()
    base_url = f"http://127.0.0.1:{port}"
    trusted_origin = f"http://127.0.0.1:{port}"
    evil_origin = "https://evil-attacker.example"

    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            # 1. Static Web Debug Console served directly by FastAPI with zero leaked tokens
            index_resp = await client.get("/")
            assert index_resp.status_code == 200
            assert "Context X-Ray" in index_resp.text
            assert "Time-Travel" in index_resp.text
            assert "Auto Dream" in index_resp.text
            assert owner_token not in index_resp.text

            js_resp = await client.get("/web/app.js")
            css_resp = await client.get("/web/styles.css")
            assert js_resp.status_code == 200
            assert css_resp.status_code == 200
            assert "companion.bearer." in js_resp.text
            assert owner_token not in js_resp.text

            # 2. Unauthorized (no token / bad token) debug console actions MUST be rejected (401)
            for headers in ({}, {"Authorization": "Bearer wrong-token"}):
                assert (
                    await client.get("/api/v1/companions/beta/traces", headers=headers)
                ).status_code == 401
                assert (
                    await client.get(
                        f"/api/v1/companions/beta/traces/{beta_turn_id}", headers=headers
                    )
                ).status_code == 401
                assert (
                    await client.put(
                        "/api/v1/companions/beta/files/memory",
                        json={"content": "# tampered"},
                        headers=headers,
                    )
                ).status_code == 401
                assert (
                    await client.put(
                        f"/api/v1/companions/beta/memories/{beta_mem_id}",
                        json={"content": "tampered"},
                        headers=headers,
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        f"/api/v1/companions/beta/memories/{beta_mem_id}/retract",
                        json={"reason": "tamper"},
                        headers=headers,
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/companions/beta/maintenance/dream", headers=headers
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/companions/beta/debug/time-travel",
                        json={"offset_seconds": 3600},
                        headers=headers,
                    )
                ).status_code == 401

            # 3. Scope-restricted caller (chat-only) MUST be forbidden (403) on X-Ray / Edit / Dream
            chat_headers = {"Authorization": f"Bearer {chat_only_token}", "Origin": trusted_origin}
            assert (
                await client.get(
                    f"/api/v1/companions/beta/traces/{beta_turn_id}", headers=chat_headers
                )
            ).status_code == 403
            assert (
                await client.put(
                    "/api/v1/companions/beta/files/memory",
                    json={"content": "# forbidden"},
                    headers=chat_headers,
                )
            ).status_code == 403
            assert (
                await client.put(
                    f"/api/v1/companions/beta/memories/{beta_mem_id}",
                    json={"content": "forbidden"},
                    headers=chat_headers,
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/companions/beta/maintenance/dream", headers=chat_headers
                )
            ).status_code == 403

            # 4. Cross-companion caller (alpha_admin -> beta) MUST be forbidden (403)
            alpha_headers = {
                "Authorization": f"Bearer {alpha_only_token}",
                "Origin": trusted_origin,
            }
            assert (
                await client.get(
                    f"/api/v1/companions/beta/traces/{beta_turn_id}", headers=alpha_headers
                )
            ).status_code == 403
            assert (
                await client.put(
                    "/api/v1/companions/beta/files/memory",
                    json={"content": "# cross-char"},
                    headers=alpha_headers,
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/companions/beta/maintenance/dream", headers=alpha_headers
                )
            ).status_code == 403

            # 5. Cross-origin (untrusted Origin) HTTP requests MUST fail (403) even with token
            evil_headers = {"Authorization": f"Bearer {owner_token}", "Origin": evil_origin}
            assert (
                await client.get(
                    f"/api/v1/companions/beta/traces/{beta_turn_id}", headers=evil_headers
                )
            ).status_code == 403
            assert (
                await client.put(
                    "/api/v1/companions/beta/files/memory",
                    json={"content": "# csrf"},
                    headers=evil_headers,
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/companions/beta/maintenance/dream", headers=evil_headers
                )
            ).status_code == 403

            # 6. Cross-origin & unauthenticated WebSocket connections MUST be rejected
            with pytest.raises((InvalidStatus, Exception)):
                async with ws_connect(
                    f"ws://127.0.0.1:{port}/api/v1/ws/beta/s_unauth",
                    origin=trusted_origin,
                ) as ws:
                    await ws.recv()

            with pytest.raises((InvalidStatus, Exception)):
                async with ws_connect(
                    f"ws://127.0.0.1:{port}/api/v1/ws/beta/s_evil",
                    origin=evil_origin,
                    subprotocols=[f"companion.bearer.{owner_token}"],
                ) as ws:
                    await ws.recv()

            # 7. Authorized same-origin Web Debug Console full workflow MUST succeed end-to-end
            owner_headers = {"Authorization": f"Bearer {owner_token}", "Origin": trusted_origin}

            # 7a. List templates and create a new companion from `daily_companion`
            tpl_resp = await client.get("/api/v1/templates", headers=owner_headers)
            assert tpl_resp.status_code == 200
            tpl_ids = {t["template_id"] for t in tpl_resp.json()["templates"]}
            assert {"daily_companion", "novel_partner"}.issubset(tpl_ids)

            create_resp = await client.post(
                "/api/v1/companions",
                json={"companion_id": "linwan_demo", "template": "daily_companion"},
                headers=owner_headers,
            )
            assert create_resp.status_code == 201
            assert create_resp.json()["template"] == "daily_companion"

            # 7b. Real-time WebSocket chat using Sec-WebSocket-Protocol subprotocol auth
            events: list[dict[str, Any]] = []
            async with ws_connect(
                f"ws://127.0.0.1:{port}/api/v1/ws/beta/web_s1",
                origin=trusted_origin,
                subprotocols=[f"companion.bearer.{owner_token}"],
            ) as ws:
                await ws.send(
                    '{"type":"user_message","msg_id":"m1","content":"记得我喜欢喝什么咖啡吗？","mode":"chat"}'
                )
                for _ in range(20):
                    raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                    import json

                    ev = json.loads(raw)
                    events.append(ev)
                    if ev.get("type") == "turn_completed":
                        break

            ev_types = [e["type"] for e in events]
            assert "turn_started" in ev_types
            assert "bubble_done" in ev_types
            assert "turn_completed" in ev_types
            ws_turn_id = next(e["turn_id"] for e in events if e["type"] == "turn_completed")

            # 7c. Context X-Ray list + detail inspection
            traces_resp = await client.get("/api/v1/companions/beta/traces", headers=owner_headers)
            assert traces_resp.status_code == 200
            assert any(t["turn_id"] == ws_turn_id for t in traces_resp.json()["traces"])

            xray_resp = await client.get(
                f"/api/v1/companions/beta/traces/{ws_turn_id}", headers=owner_headers
            )
            assert xray_resp.status_code == 200
            trace_obj = xray_resp.json()["trace"]
            assert trace_obj["segments"]["static_prefix_len"] > 0
            assert trace_obj["segments"]["semi_static_hot_len"] > 0
            assert any("曼特宁" in r["item"]["content"] for r in trace_obj["recalled_memories"])

            # 7d. Append-Only memory edit via Debug Console endpoint (G3: old item superseded)
            edit_resp = await client.put(
                f"/api/v1/companions/beta/memories/{beta_mem_id}",
                json={"content": "用户现在改喝低因燕麦拿铁", "reason": "debug_console_edit"},
                headers=owner_headers,
            )
            assert edit_resp.status_code == 200
            new_mem_id = edit_resp.json()["memory"]["id"]
            assert new_mem_id != beta_mem_id

            active_mems = await client.get(
                "/api/v1/companions/beta/memories?status=active", headers=owner_headers
            )
            active_contents = [m["content"] for m in active_mems.json()["memories"]]
            assert any("低因燕麦拿铁" in c for c in active_contents)
            assert all("曼特宁" not in c for c in active_contents)

            # 7e. Workspace listing & editing (isolated from MEMORY.md)
            ws_save = await client.put(
                "/api/v1/companions/beta/workspaces/story_x/docs/canon_sheet.md",
                json={"content": "# Canon\n主角名叫顾沉舟"},
                headers=owner_headers,
            )
            assert ws_save.status_code == 200
            ws_list = await client.get("/api/v1/companions/beta/workspaces", headers=owner_headers)
            assert ws_list.status_code == 200
            assert any(w["workspace_id"] == "story_x" for w in ws_list.json()["workspaces"])

            # 7f. Time-Travel + Auto Dream + Config Toggles + State History
            t0_resp = await client.get("/api/v1/companions/beta/debug/time", headers=owner_headers)
            assert t0_resp.status_code == 200
            tt_resp = await client.post(
                "/api/v1/companions/beta/debug/time-travel",
                json={"offset_seconds": 10800},
                headers=owner_headers,
            )
            assert tt_resp.status_code == 200
            assert tt_resp.json()["current_time"] != t0_resp.json()["current_time"]

            dream_resp = await client.post(
                "/api/v1/companions/beta/maintenance/dream", headers=owner_headers
            )
            assert dream_resp.status_code == 200
            assert dream_resp.json()["report"]["status"] == "ok"

            cfg_get = await client.get("/api/v1/companions/beta/config", headers=owner_headers)
            assert cfg_get.status_code == 200
            assert "features" in cfg_get.json()

            state_resp = await client.get("/api/v1/companions/beta/state", headers=owner_headers)
            assert state_resp.status_code == 200
            assert "versions" in state_resp.json()
    finally:
        server.stop()
