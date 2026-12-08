"""GUI-friendly model configuration persistence (.env + config.yaml) and connectivity testing."""

from __future__ import annotations

import os
import re
import time
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, Field

from companion_core.config import AppConfig, ModelsConfig, ModelSlotConfig

SimpleProvider = Literal["openai_compatible", "ollama", "mock"]

_ENV_KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


class SlotOverrideInput(BaseModel):
    enabled: bool = False
    provider: SimpleProvider = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key: str | None = Field(default=None, repr=False)


class ModelSettingsUpdateRequest(BaseModel):
    provider: SimpleProvider = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key: str | None = Field(default=None, repr=False)
    clear_api_key: bool = False
    max_tokens: int | None = Field(default=8192, ge=64, le=65536)
    disable_thinking: bool = False
    use_same_for_all: bool = True
    memory_override: SlotOverrideInput | None = None
    writing_override: SlotOverrideInput | None = None


class ModelTestRequest(BaseModel):
    provider: SimpleProvider | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = Field(default=None, repr=False)


def mask_api_key(secret: str | None) -> str:
    """Return a masked display string for an API key without leaking its value."""
    if not secret:
        return ""
    cleaned = secret.strip()
    if len(cleaned) <= 6:
        return "•" * max(4, len(cleaned))
    if len(cleaned) <= 12:
        return f"{cleaned[:2]}••••{cleaned[-2:]}"
    return f"{cleaned[:4]}••••••{cleaned[-4:]}"


def validate_base_url(url: str, *, allow_empty: bool = False) -> str:
    """Validate an HTTP/HTTPS base URL for OpenAI-compatible or Ollama providers."""
    cleaned = url.strip()
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError("接口地址（Base URL）不能为空。")
    try:
        parsed = httpx.URL(cleaned)
    except httpx.InvalidURL as exc:
        raise ValueError("接口地址格式无效。") from exc
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.host
        or parsed.userinfo
        or b"?" in parsed.raw_path
        or "#" in cleaned
    ):
        raise ValueError("接口地址必须以 http:// 或 https:// 开头且包含有效域名或端口。")
    return str(parsed).rstrip("/")


def _credential_matches(slot: ModelSlotConfig | None, base_url: str) -> bool:
    if slot is None or slot.provider != "openai_compatible":
        return False
    try:
        return validate_base_url(slot.base_url) == base_url
    except ValueError:
        return False


def _key_env_for_update(name: str, base_url: str, current: ModelSlotConfig | None) -> str:
    default = f"COMPANION_{name.upper()}_API_KEY"
    # Keep a first-use name for compatibility. Use endpoint-specific variables once a key
    # exists, so failed saves and in-flight requests cannot pair an old URL with a new key.
    if (current is None or current.provider != "openai_compatible") and not os.getenv(default):
        return default
    fingerprint = sha256(base_url.encode()).hexdigest()[:20].upper()
    return f"{default}_{fingerprint}"


def _validate_key(key: str) -> str:
    if "\n" in key or "\r" in key:
        raise ValueError("API Key 不能包含换行符。")
    return key.strip()


def update_env_file(env_path: Path, updates: dict[str, str | None]) -> None:
    """Safely update key=value pairs in `.env` while preserving comments and unrelated keys."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing_lines: list[str] = (
        env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    )

    remaining = dict(updates)
    new_lines: list[str] = []

    def _format_env_value(val: str) -> str:
        if any(ch in val for ch in (" ", "#", '"', "'", "\t")):
            escaped = val.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'
        return val

    for line in existing_lines:
        match = _ENV_KEY_RE.match(line)
        if match and match.group(1) in updates:
            key = match.group(1)
            new_val = remaining.pop(key, None)
            if new_val is None:
                continue
            new_lines.append(f"{key}={_format_env_value(new_val)}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        if val is not None:
            new_lines.append(f"{key}={_format_env_value(val)}")

    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
    tmp_path.replace(env_path)

    for key, val in updates.items():
        if val is None or val == "":
            os.environ.pop(key, None)
        else:
            os.environ[key] = val


def _slot_to_safe_yaml_dict(slot: ModelSlotConfig) -> dict[str, Any]:
    """Serialize a ModelSlotConfig to YAML dict guaranteed to contain zero inline secrets."""
    data = slot.model_dump(mode="json", exclude_none=True)
    if slot.max_tokens is None:
        data["max_tokens"] = None
    data.pop("api_key", None)
    return data


def save_models_config_to_yaml(config_path: Path, models_cfg: ModelsConfig) -> None:
    """Persist only non-secret model slot fields to config.yaml (atomic replace)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    raw: dict[str, Any] = {}
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    models_section = dict(raw.get("models") or {})
    models_section["chat"] = _slot_to_safe_yaml_dict(models_cfg.chat)
    models_section["memory"] = _slot_to_safe_yaml_dict(models_cfg.memory)
    if models_cfg.writing is not None:
        models_section["writing"] = _slot_to_safe_yaml_dict(models_cfg.writing)
    else:
        models_section.pop("writing", None)
    models_section["embedding"] = models_cfg.embedding.model_dump(mode="json", exclude_none=True)
    raw["models"] = models_section

    rendered = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
    tmp_path = config_path.with_suffix(".yaml.tmp")
    tmp_path.write_text(rendered, encoding="utf-8")
    tmp_path.replace(config_path)


def serialize_model_settings(config: AppConfig) -> dict[str, Any]:
    """Return sanitized GUI model settings state (masked keys only, zero secret values)."""
    chat = config.models.chat
    memory = config.models.memory
    writing = config.models.writing

    chat_key = chat.resolve_api_key()
    mem_key = memory.resolve_api_key()
    write_key = writing.resolve_api_key() if writing is not None else None

    provider: SimpleProvider = (
        chat.provider if chat.provider in ("openai_compatible", "ollama", "mock") else "mock"
    )
    both_initial_mock = chat.provider == "mock" and memory.provider == "mock" and writing is None
    use_same = both_initial_mock or (
        memory.provider == chat.provider
        and memory.base_url == chat.base_url
        and memory.model == chat.model
        and memory.api_key_env == chat.api_key_env
        and writing is None
    )

    configured = (
        provider == "mock"
        or (provider == "ollama" and bool(chat.model.strip()))
        or (
            provider == "openai_compatible"
            and bool(chat.base_url.strip())
            and bool(chat.model.strip())
            and bool(chat_key)
        )
    )

    return {
        "provider": provider,
        "base_url": chat.base_url,
        "model": chat.model,
        "max_tokens": chat.max_tokens,
        "disable_thinking": chat.disable_thinking,
        "has_api_key": bool(chat_key),
        "api_key_masked": mask_api_key(chat_key),
        "api_key_env": chat.api_key_env or "COMPANION_CHAT_API_KEY",
        "use_same_for_all": use_same,
        "needs_onboarding": provider == "mock" and chat.model == "mock-chat",
        "configured": configured,
        "memory_slot": {
            "enabled": not use_same
            and (
                memory.provider != chat.provider
                or memory.base_url != chat.base_url
                or memory.model != chat.model
            ),
            "provider": memory.provider,
            "base_url": memory.base_url,
            "model": memory.model,
            "has_api_key": bool(mem_key),
            "api_key_masked": mask_api_key(mem_key),
        },
        "writing_slot": {
            "enabled": writing is not None,
            "provider": writing.provider if writing else chat.provider,
            "base_url": writing.base_url if writing else chat.base_url,
            "model": writing.model if writing else chat.model,
            "has_api_key": bool(write_key),
            "api_key_masked": mask_api_key(write_key),
        },
    }


def apply_model_settings_update(
    config: AppConfig,
    body: ModelSettingsUpdateRequest,
    *,
    config_path: Path,
    env_file: Path,
) -> ModelsConfig:
    """Validate, persist (.env + config.yaml), and construct updated ModelsConfig."""
    provider = body.provider
    if provider == "mock":
        base_url = ""
        model_name = body.model.strip() or "mock-chat"
    elif provider == "ollama":
        base_url = validate_base_url(body.base_url or "http://127.0.0.1:11434")
        model_name = body.model.strip()
        if not model_name:
            raise ValueError("请填写本地 Ollama 模型名称（例如 qwen2.5:7b）。")
    else:
        base_url = validate_base_url(body.base_url)
        model_name = body.model.strip()
        if not model_name:
            raise ValueError("请填写模型名称（例如 deepseek-chat）。")

    current_chat = config.models.chat
    chat_env = current_chat.api_key_env if provider == "openai_compatible" else ""
    env_updates: dict[str, str | None] = {}
    if body.clear_api_key and current_chat.api_key_env:
        env_updates[current_chat.api_key_env] = None
    if provider == "openai_compatible":
        if body.clear_api_key:
            raise ValueError("自定义在线 API 需要填写 API Key。")
        if body.api_key and body.api_key.strip():
            key = _validate_key(body.api_key)
            chat_env = _key_env_for_update("chat", base_url, current_chat)
            env_updates[chat_env] = key
        elif not _credential_matches(current_chat, base_url) or not current_chat.resolve_api_key():
            raise ValueError("请为当前接口地址填写 API Key。")

    effective_max_tokens = (
        body.max_tokens if "max_tokens" in body.model_fields_set else config.models.chat.max_tokens
    )
    effective_disable_thinking = (
        body.disable_thinking
        if "disable_thinking" in body.model_fields_set
        else config.models.chat.disable_thinking
    )

    new_chat = config.models.chat.model_copy(
        update={
            "provider": provider,
            "base_url": base_url,
            "model": model_name,
            "api_key_env": chat_env,
            "api_key_base_url": base_url if provider == "openai_compatible" else None,
            "max_tokens": effective_max_tokens,
            "disable_thinking": effective_disable_thinking,
        }
    )

    def configure_override(
        name: str, override: SlotOverrideInput, current: ModelSlotConfig | None
    ) -> ModelSlotConfig:
        override_url = ""
        key_env = ""
        if override.provider != "mock":
            default_url = "http://127.0.0.1:11434" if override.provider == "ollama" else base_url
            override_url = validate_base_url(override.base_url or default_url)
        if override.provider == "openai_compatible":
            if override.api_key and override.api_key.strip():
                key = _validate_key(override.api_key)
                key_env = _key_env_for_update(name, override_url, current)
                env_updates[key_env] = key
            elif (
                current is not None
                and _credential_matches(current, override_url)
                and current.resolve_api_key()
                and env_updates.get(current.api_key_env, True) is not None
                and current.api_key_env != current_chat.api_key_env
            ):
                key_env = current.api_key_env
            elif _credential_matches(new_chat, override_url):
                key_env = chat_env
            else:
                raise ValueError(f"请为 {name} 槽位的接口地址填写 API Key。")
        previous = current or ModelSlotConfig(temperature=0.8)
        return previous.model_copy(
            update={
                "provider": override.provider,
                "base_url": override_url,
                "model": override.model.strip() or model_name,
                "api_key_env": key_env,
                "api_key_base_url": override_url
                if override.provider == "openai_compatible"
                else None,
                "max_tokens": effective_max_tokens,
                "disable_thinking": effective_disable_thinking,
            }
        )

    new_memory = config.models.memory.model_copy(
        update={
            "provider": provider,
            "base_url": base_url,
            "model": model_name,
            "api_key_env": chat_env,
            "api_key_base_url": base_url if provider == "openai_compatible" else None,
            "max_tokens": effective_max_tokens,
            "disable_thinking": effective_disable_thinking,
        }
    )
    new_writing = None
    if not body.use_same_for_all:
        if body.memory_override and body.memory_override.enabled:
            new_memory = configure_override("memory", body.memory_override, config.models.memory)
        if body.writing_override and body.writing_override.enabled:
            new_writing = configure_override(
                "writing", body.writing_override, config.models.writing
            )

    if env_updates:
        update_env_file(env_file, env_updates)

    new_models = ModelsConfig(
        chat=new_chat,
        memory=new_memory,
        writing=new_writing,
        embedding=config.models.embedding,
    )
    save_models_config_to_yaml(config_path, new_models)
    return new_models


async def test_model_connectivity(
    config: AppConfig,
    req: ModelTestRequest,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Run a lightweight connectivity check and return friendly Chinese diagnostics."""
    chat = config.models.chat
    provider = req.provider or (
        chat.provider if chat.provider in ("openai_compatible", "ollama", "mock") else "mock"
    )
    base_url = (req.base_url if req.base_url is not None else chat.base_url).strip()
    model = (req.model if req.model is not None else chat.model).strip()

    if provider == "mock":
        return {
            "ok": True,
            "provider": "mock",
            "message": "离线试玩模式已就绪，可以直接开始聊天与体验全部界面。",
            "detail": "mock_ready",
            "latency_ms": 0.1,
        }

    try:
        clean_url = validate_base_url(
            base_url or ("http://127.0.0.1:11434" if provider == "ollama" else "")
        )
    except ValueError as exc:
        return {
            "ok": False,
            "provider": provider,
            "message": str(exc),
            "detail": "invalid_base_url",
            "latency_ms": 0.0,
        }

    if not model:
        return {
            "ok": False,
            "provider": provider,
            "message": "请先填写模型名称（Model）。",
            "detail": "missing_model",
            "latency_ms": 0.0,
        }

    api_key = req.api_key.strip() if req.api_key else ""
    if not api_key and _credential_matches(chat, clean_url):
        api_key = chat.resolve_api_key() or ""
    if provider == "openai_compatible" and not api_key:
        return {
            "ok": False,
            "provider": provider,
            "message": "请为当前接口地址填写 API Key。",
            "detail": "missing_api_key",
            "latency_ms": 0.0,
        }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=12.0)
    t0 = time.perf_counter()
    try:
        if provider == "ollama":
            resp = await client.get(f"{clean_url}/api/tags")
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "provider": provider,
                    "message": f"本地 Ollama 返回异常状态（HTTP {resp.status_code}）。",
                    "detail": f"http_{resp.status_code}",
                    "latency_ms": latency_ms,
                }
            try:
                payload = resp.json()
            except ValueError:
                payload = None
            entries = payload.get("models") if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                return {
                    "ok": False,
                    "provider": provider,
                    "message": "接口未返回有效的 Ollama 模型列表。",
                    "detail": "invalid_model_list",
                    "latency_ms": latency_ms,
                }
            models = [
                str(m.get("name") or m.get("model") or "") for m in entries if isinstance(m, dict)
            ]
            default_tag = model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"
            matched = model in models or default_tag in models
            if matched:
                return {
                    "ok": True,
                    "provider": provider,
                    "message": f"连接成功！本地 Ollama 模型「{model}」已就绪。",
                    "detail": "ollama_ok",
                    "latency_ms": latency_ms,
                    "available_models": models[:20],
                }
            return {
                "ok": False,
                "provider": provider,
                "message": (
                    f"已连上 Ollama，但未找到模型「{model}」。请先运行 ollama pull {model}。"
                ),
                "detail": "model_not_found",
                "latency_ms": latency_ms,
                "available_models": models[:20],
            }

        # OpenAI-compatible: first probe GET /models, fallback to minimal /chat/completions
        headers = {"Authorization": f"Bearer {api_key}"}
        models_resp = await client.get(f"{clean_url}/models", headers=headers)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        if models_resp.status_code in (401, 403):
            return {
                "ok": False,
                "provider": provider,
                "message": "密钥无效或没有访问权限，请检查 API Key 是否填写正确。",
                "detail": f"auth_error_{models_resp.status_code}",
                "latency_ms": latency_ms,
            }

        if models_resp.status_code == 200:
            try:
                data = models_resp.json()
            except ValueError:
                data = {}
            entries = data.get("data") if isinstance(data, dict) else None
            ids = (
                [str(item["id"]) for item in entries if isinstance(item, dict) and item.get("id")]
                if isinstance(entries, list)
                else []
            )
            if model in ids:
                return {
                    "ok": True,
                    "provider": provider,
                    "message": f"连接成功！接口与模型「{model}」校验通过。",
                    "detail": "models_ok",
                    "latency_ms": latency_ms,
                    "available_models": ids[:30],
                }
            if ids:
                return {
                    "ok": False,
                    "provider": provider,
                    "message": f"接口已连通，但未在模型列表中找到「{model}」，请确认模型名称拼写。",
                    "detail": "model_not_found",
                    "latency_ms": latency_ms,
                    "available_models": ids[:30],
                }

        # Fallback minimal chat completion probe when relay/provider disables GET /models
        chat_resp = await client.post(
            f"{clean_url}/chat/completions",
            headers={**headers, "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 1,
                "stream": False,
            },
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if chat_resp.status_code == 200:
            try:
                data = chat_resp.json()
            except ValueError:
                data = None
            if not isinstance(data, dict) or not data.get("choices"):
                return {
                    "ok": False,
                    "provider": provider,
                    "message": "接口未返回有效的模型响应。",
                    "detail": "invalid_model_response",
                    "latency_ms": latency_ms,
                }
            return {
                "ok": True,
                "provider": provider,
                "message": f"连接成功！模型「{model}」可以正常响应。",
                "detail": "chat_probe_ok",
                "latency_ms": latency_ms,
            }
        if chat_resp.status_code in (401, 403):
            return {
                "ok": False,
                "provider": provider,
                "message": "密钥无效或没有权限，请检查 API Key。",
                "detail": f"auth_error_{chat_resp.status_code}",
                "latency_ms": latency_ms,
            }
        if chat_resp.status_code == 404:
            return {
                "ok": False,
                "provider": provider,
                "message": f"模型名称「{model}」不存在，或接口地址缺少 /v1 路径。",
                "detail": "not_found_404",
                "latency_ms": latency_ms,
            }
        return {
            "ok": False,
            "provider": provider,
            "message": f"接口返回错误（HTTP {chat_resp.status_code}），请核对 Base URL 与模型名。",
            "detail": f"http_{chat_resp.status_code}",
            "latency_ms": latency_ms,
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "provider": provider,
            "message": "连接超时，请检查网络或代理设置。",
            "detail": "timeout",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    except httpx.HTTPError:
        return {
            "ok": False,
            "provider": provider,
            "message": "接口地址无法访问，请检查 Base URL 是否正确或本地服务是否已启动。",
            "detail": "network_error",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    finally:
        if owns_client:
            await client.aclose()
