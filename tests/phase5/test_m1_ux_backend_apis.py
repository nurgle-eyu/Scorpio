"""M1 tests: GUI model settings, lossless profile codec, avatar uploads, & card covers."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest
import yaml

from companion_core.character.avatar import MAX_AVATAR_BYTES
from companion_core.character.bundle_io import export_companion_bundle
from companion_core.character.card_importer import (
    build_minimal_png,
    build_png_with_card,
    import_character_card,
)
from companion_core.config import AppConfig, load_config
from companion_core.llm.router import HeterogeneousModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal


def _make_app(
    tmp_path: Path,
    *,
    model_test_client: httpx.AsyncClient | None = None,
):
    cfg = AppConfig(
        data_dir=tmp_path / "companions",
        global_dir=tmp_path / "global",
    )
    cfg.server.host = "127.0.0.1"
    cfg.server.port = 8765
    owner_token = "m1-owner-secret"
    chat_token = "m1-chat-only"
    principals = [
        AuthPrincipal(
            name="owner",
            token=owner_token,
            allowed_companions=frozenset({"*"}),
            scopes=frozenset({"chat", "admin", "debug"}),
        ),
        AuthPrincipal(
            name="chat_only",
            token=chat_token,
            allowed_companions=frozenset({"*"}),
            scopes=frozenset({"chat"}),
        ),
        AuthPrincipal(
            name="companion_admin",
            token="m1-companion-admin",
            allowed_companions=frozenset({"linwan"}),
            scopes=frozenset({"admin"}),
        ),
    ]
    app = create_app(
        cfg,
        principals=principals,
        config_path=tmp_path / "config.yaml",
        env_file=tmp_path / ".env",
        model_test_client=model_test_client,
    )
    app.state.runtime.bundle.init_companion("linwan", display_name="林晚")
    app.state.runtime.memory.get_store("linwan")
    return app, owner_token, chat_token


@pytest.mark.asyncio
async def test_model_settings_crud_zero_yaml_leak_and_connectivity_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COMPANION_CHAT_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_MEMORY_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_WRITING_API_KEY", raising=False)

    # Mock upstream OpenAI-compatible & Ollama HTTP responses
    def _mock_upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            auth = request.headers.get("authorization", "")
            if auth == "Bearer sk-valid-secret-9999":
                return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]})
            return httpx.Response(401, json={"error": "invalid_api_key"})
        if request.url.path.endswith("/api/tags"):
            if request.url.port == 11435:
                return httpx.Response(200, json={"models": []})
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]})
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_upstream))
    app, owner_token, chat_token = _make_app(tmp_path, model_test_client=mock_client)
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    chat_headers = {"Authorization": f"Bearer {chat_token}"}

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8765"
        ) as client:
            # Fail-closed auth & RBAC checks
            assert (await client.get("/api/v1/settings/model")).status_code == 401
            unauth_put = await client.put("/api/v1/settings/model", json={"provider": "mock"})
            assert unauth_put.status_code == 401
            assert (
                await client.put(
                    "/api/v1/settings/model", json={"provider": "mock"}, headers=chat_headers
                )
            ).status_code == 403

            # Initial state
            init_resp = await client.get("/api/v1/settings/model", headers=owner_headers)
            assert init_resp.status_code == 200
            init_data = init_resp.json()
            assert init_data["provider"] == "mock"
            assert init_data["needs_onboarding"] is True

            # Connectivity test: bad key vs valid key vs Ollama
            bad_test = await client.post(
                "/api/v1/settings/model/test",
                json={
                    "provider": "openai_compatible",
                    "base_url": "https://api.example.com/v1",
                    "model": "deepseek-chat",
                    "api_key": "sk-wrong-key",
                },
                headers=owner_headers,
            )
            assert bad_test.status_code == 200
            assert bad_test.json()["ok"] is False
            assert "密钥无效" in bad_test.json()["message"]

            good_test = await client.post(
                "/api/v1/settings/model/test",
                json={
                    "provider": "openai_compatible",
                    "base_url": "https://api.example.com/v1",
                    "model": "deepseek-chat",
                    "api_key": "sk-valid-secret-9999",
                },
                headers=owner_headers,
            )
            assert good_test.status_code == 200
            assert good_test.json()["ok"] is True

            ollama_test = await client.post(
                "/api/v1/settings/model/test",
                json={
                    "provider": "ollama",
                    "base_url": "http://127.0.0.1:11434",
                    "model": "qwen2.5:7b",
                },
                headers=owner_headers,
            )
            assert ollama_test.status_code == 200
            assert ollama_test.json()["ok"] is True
            no_model = await client.post(
                "/api/v1/settings/model/test",
                json={"provider": "ollama", "base_url": "http://127.0.0.1:11435", "model": "qwen"},
                headers=owner_headers,
            )
            assert no_model.json()["ok"] is False
            assert no_model.json()["detail"] == "model_not_found"

            # Save OpenAI-compatible model settings -> key ONLY in .env, NEVER in config.yaml
            secret_key = "sk-valid-secret-9999"
            put_resp = await client.put(
                "/api/v1/settings/model",
                json={
                    "provider": "openai_compatible",
                    "base_url": "https://api.example.com/v1",
                    "model": "deepseek-chat",
                    "api_key": secret_key,
                    "use_same_for_all": True,
                },
                headers=owner_headers,
            )
            assert put_resp.status_code == 200
            put_data = put_resp.json()
            assert put_data["saved"] is True
            assert put_data["has_api_key"] is True
            assert secret_key not in json.dumps(put_data)
            assert "••••" in put_data["api_key_masked"]

            # Verify YAML file has ZERO secret leak
            yaml_text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
            assert secret_key not in yaml_text
            parsed_yaml = yaml.safe_load(yaml_text)
            assert "api_key" not in parsed_yaml["models"]["chat"]
            assert parsed_yaml["models"]["chat"]["model"] == "deepseek-chat"
            assert parsed_yaml["models"]["memory"]["model"] == "deepseek-chat"

            # Verify .env holds key and runtime ModelRouter was hot-updated
            env_text = (tmp_path / ".env").read_text(encoding="utf-8")
            assert f"COMPANION_CHAT_API_KEY={secret_key}" in env_text
            assert os.getenv("COMPANION_CHAT_API_KEY") == secret_key
            assert isinstance(app.state.runtime.router, HeterogeneousModelRouter)
            assert app.state.runtime.router.models.chat.model == "deepseek-chat"
            assert app.state.runtime.router.models.chat.provider == "openai_compatible"

            scoped_headers = {"Authorization": "Bearer m1-companion-admin"}
            for method, suffix in (("get", ""), ("put", ""), ("post", "/test")):
                response = await client.request(
                    method, f"/api/v1/settings/model{suffix}", headers=scoped_headers, json={}
                )
                assert response.status_code == 403

            changed_service = {"base_url": "https://other.example/v1", "model": "deepseek-chat"}
            probe = await client.post(
                "/api/v1/settings/model/test", json=changed_service, headers=owner_headers
            )
            assert probe.json()["detail"] == "missing_api_key"
            rejected = await client.put(
                "/api/v1/settings/model", json=changed_service, headers=owner_headers
            )
            assert rejected.status_code == 400
            assert app.state.runtime.config.models.chat.base_url == "https://api.example.com/v1"

            saved_again = await client.put(
                "/api/v1/settings/model",
                json={
                    **changed_service,
                    "api_key": "new-service-test-key",
                    "use_same_for_all": False,
                    "memory_override": {
                        "enabled": True,
                        "base_url": "https://api.example.com/v1",
                        "model": "deepseek-chat",
                        "api_key": "separate-memory-test-key",
                    },
                },
                headers=owner_headers,
            )
            assert saved_again.status_code == 200
            switched = app.state.runtime.config.models
            assert switched.chat.resolve_api_key() == "new-service-test-key"
            assert switched.memory.resolve_api_key() == "separate-memory-test-key"
            monkeypatch.setenv("COMPANION_CHAT_BASE_URL", "https://api.example.com/v1")
            restarted = load_config(tmp_path / "config.yaml", load_env=False)
            assert restarted.models.chat.resolve_api_key() is None
    finally:
        await mock_client.aclose()


@pytest.mark.asyncio
async def test_profile_codec_lossless_roundtrip_and_sync(tmp_path: Path) -> None:
    app, owner_token, chat_token = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {owner_token}"}

    # Add a custom hand-written section in SOUL.md and USER.md to verify lossless preservation
    bundle: SoulBundleManager = app.state.runtime.bundle
    bundle.write_soul(
        "linwan",
        "# SOUL — 林晚（模板）\n\n开头的角色说明。\n\n"
        "## 核心定位\n- 名字：林晚\n- 定位：温和老朋友\n\n"
        "## 表达原则\n- 自然口语，短句聊天。\n\n"
        "## 自定义手写段\n- 这里是手写的高级约定，必须保留。\n",
    )
    bundle.write_user(
        "linwan",
        "# USER — 用户档案\n\n用户档案前言。\n\n## 基础信息\n- 称呼：阿宁\n\n"
        "## 你的喜好与习惯\n这段正文必须保留。\n\n"
        "## 偏好与雷区\n- 偏好：喜欢安静喝咖啡\n- 雷区：讨厌说教\n\n"
        "## 相处契约\n- 难过时先陪我待着。\n",
    )
    bundle.write_text(
        "linwan",
        "skills/voice_anchors.md",
        "# Voice Anchors\n\n- 风格提示：短句。\n- 角色说明：尊重停顿。\n\n"
        "- 用户：第一行\n  第二行\n"
        "  林晚：回答一\n    回答二\n",
    )
    original_user = bundle.read_user("linwan")
    original_voice = bundle.read_voice_anchors("linwan")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
        get_resp = await client.get("/api/v1/companions/linwan/profile", headers=headers)
        assert get_resp.status_code == 200
        prof = get_resp.json()["profile"]
        assert (
            await client.get(
                "/api/v1/companions/linwan/profile",
                headers={"Authorization": f"Bearer {chat_token}"},
            )
        ).status_code == 403
        assert prof["display_name"] == "林晚"
        assert prof["user_notes"]["call_name"] == "阿宁"
        assert "喜欢安静喝咖啡" in prof["user_notes"]["likes_habits"]
        assert "讨厌说教" in prof["user_notes"]["boundaries"]
        assert "自定义手写段" in prof["extra_soul_sections"]
        assert "相处契约" in prof["user_notes"]["extra_sections"]
        assert prof["speaking_examples"] == [
            {"user": "第一行\n第二行", "assistant": "回答一\n回答二"}
        ]

        partial = await client.put(
            "/api/v1/companions/linwan/profile", json={"tagline": "一句新介绍"}, headers=headers
        )
        assert partial.status_code == 200
        assert bundle.read_user("linwan") == original_user
        assert bundle.read_voice_anchors("linwan") == original_voice

        # Update via friendly card payload
        put_resp = await client.put(
            "/api/v1/companions/linwan/profile",
            json={
                "display_name": "晚晚",
                "tagline": "爱喝热茶的深夜树洞",
                "personality_tags": ["温柔细心", "夜猫子", "爱吐槽"],
                "speaking_examples": [
                    {"user": "好累呀\n今天很忙", "assistant": "先瘫一会儿，别硬撑啦。\n歇一歇。"},
                    {"user": "明天要早起", "assistant": "那今晚十一点我催你睡！"},
                ],
                "backstory": "住在安静老街二楼的自由插画师。",
                "user_notes": {
                    "call_name": "小宁",
                    "likes_habits": ["喜欢手冲耶加雪菲", "晚上九点后有空"],
                    "recent_focus": ["准备下周作品集"],
                    "boundaries": ["不要催婚", "讨厌长篇说教"],
                },
            },
            headers=headers,
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["synced"] is True

        # Verify Markdown truth files updated cleanly AND preserved custom hand-written sections
        soul_md = bundle.read_soul("linwan")
        user_md = bundle.read_user("linwan")
        voice_md = bundle.read_voice_anchors("linwan")
        assert "名字：晚晚" in soul_md
        assert "温柔细心、夜猫子、爱吐槽" in soul_md
        assert "这里是手写的高级约定，必须保留。" in soul_md
        assert "称呼：小宁" in user_md
        assert "准备下周作品集" in user_md
        assert "难过时先陪我待着。" in user_md
        assert "先瘫一会儿，别硬撑啦。" in voice_md
        assert "# SOUL — 晚晚（模板）" in soul_md
        assert "开头的角色说明。" in soul_md
        assert "用户档案前言。" in user_md
        assert "这段正文必须保留。" in user_md
        assert "风格提示：短句。" in voice_md
        assert "角色说明：尊重停顿。" in voice_md
        assert put_resp.json()["profile"]["speaking_examples"][0] == {
            "user": "好累呀\n今天很忙",
            "assistant": "先瘫一会儿，别硬撑啦。\n歇一歇。",
        }


@pytest.mark.asyncio
async def test_avatar_upload_presets_security_and_card_cover_extraction(tmp_path: Path) -> None:
    app, owner_token, _ = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {owner_token}"}
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
        # Presets endpoint
        presets_resp = await client.get("/api/v1/avatar-presets", headers=headers)
        assert presets_resp.status_code == 200
        presets = presets_resp.json()["presets"]
        assert len(presets) == 6

        # Default avatar returns offline SVG
        default_av = await client.get("/api/v1/companions/linwan/avatar", headers=headers)
        assert default_av.status_code == 200
        assert "image/svg+xml" in default_av.headers["content-type"]

        # Reject unauthenticated avatar fetch
        assert (await client.get("/api/v1/companions/linwan/avatar")).status_code == 401

        # Select a built-in preset
        preset_set = await client.post(
            "/api/v1/companions/linwan/avatar",
            json={"preset_id": "moon_rabbit"},
            headers=headers,
        )
        assert preset_set.status_code == 200
        assert preset_set.json()["avatar"]["preset_id"] == "moon_rabbit"

        # Reject invalid magic bytes (fake PNG / SVG XSS attempt)
        bad_svg = await client.post(
            "/api/v1/companions/linwan/avatar",
            files={"file": ("evil.png", b"<svg><script>alert(1)</script></svg>", "image/png")},
            headers=headers,
        )
        assert bad_svg.status_code == 400

        # Reject oversized payload (>5MB)
        big_payload = build_minimal_png() + b"0" * (MAX_AVATAR_BYTES + 10)
        oversized = await client.post(
            "/api/v1/companions/linwan/avatar",
            files={"file": ("big.png", big_payload, "image/png")},
            headers=headers,
        )
        assert oversized.status_code == 413

        # Upload valid PNG avatar
        valid_png = build_minimal_png()
        up_resp = await client.post(
            "/api/v1/companions/linwan/avatar",
            files={"file": ("me.png", valid_png, "image/png")},
            headers=headers,
        )
        assert up_resp.status_code == 200
        assert up_resp.json()["avatar"]["kind"] == "custom"

        got_png = await client.get("/api/v1/companions/linwan/avatar", headers=headers)
        assert got_png.status_code == 200
        assert got_png.headers["content-type"] == "image/png"
        assert got_png.content == valid_png

        # Export stripped bundle preserves assets/avatar.png
        bundle: SoulBundleManager = app.state.runtime.bundle
        zip_bytes = export_companion_bundle(bundle, "linwan", strip_personal_memory=True)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            assert "linwan/assets/avatar.png" in names
            assert "linwan/assets/avatar.json" in names

        # Delete resets to default preset
        del_resp = await client.delete("/api/v1/companions/linwan/avatar", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["avatar"]["kind"] == "default"

        # PNG card import extracts avatar into assets/avatar.png + avatar.png
        card_png = build_png_with_card(
            {"spec": "chara_card_v3", "spec_version": "3.0", "data": {"name": "星野"}}
        )
        res = import_character_card(bundle, card_png, "xingye.png", companion_id="xingye")
        assert res.has_avatar is True
        assert (bundle.companion_root("xingye") / "assets" / "avatar.png").is_file()
        assert (bundle.companion_root("xingye") / "avatar.png").is_file()
        card_av = await client.get("/api/v1/companions/xingye/avatar", headers=headers)
        assert card_av.status_code == 200
        assert card_av.headers["content-type"] == "image/png"
