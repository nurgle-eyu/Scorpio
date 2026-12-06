"""Configuration schema and secret-safe loader for Phase 4 optional ecosystem extensions.

All Phase 4 extensions default to `enabled = False` so the v0.1 core kernel runs
with zero external plugins and zero breaking changes when extensions are disabled.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

_FORBIDDEN_INLINE_SECRET_KEYS = frozenset(
    {
        "api_key",
        "token",
        "bot_token",
        "access_token",
        "secret",
        "webhook_secret",
        "webhook_key",
        "callback_token",
        "password",
    }
)

_FORBIDDEN_PERSONAL_WECHAT_PROTOCOLS = frozenset(
    {
        "itchat",
        "wxpy",
        "wxauto",
        "wxhook",
        "wechat_personal",
        "personal_wechat",
        "ntchat",
        "gewechat_personal",
    }
)


class ExtensionError(RuntimeError):
    """Base error raised by optional Phase 4 ecosystem extensions."""


class ExtensionDisabledError(ExtensionError):
    """Raised when an explicitly disabled extension is invoked directly."""


class UnsafePluginConfigError(ExtensionError, ValueError):
    """Raised when a plugin config violates security or compliance boundaries."""


def _is_forbidden_secret_key(low_key: str) -> bool:
    if low_key.endswith("_env"):
        return False
    if low_key in _FORBIDDEN_INLINE_SECRET_KEYS:
        return True
    return low_key.endswith(("_api_key", "_token", "_secret", "_webhook_key", "_password"))


def _validate_no_inline_secrets(node: Any, path_prefix: str = "extensions") -> None:
    """Reject plaintext credentials embedded directly in YAML configs."""
    if isinstance(node, dict):
        for raw_key, value in node.items():
            key = str(raw_key).strip()
            low = key.lower()
            cur_path = f"{path_prefix}.{key}"
            if _is_forbidden_secret_key(low) and isinstance(value, str) and value.strip():
                raise UnsafePluginConfigError(
                    f"Inline credential '{cur_path}' is forbidden in YAML. "
                    "Use an *_env field referencing an environment variable."
                )
            if low in {"protocol", "driver", "adapter", "wechat_mode"} and isinstance(value, str):
                norm = value.strip().lower().replace("-", "_")
                if norm in _FORBIDDEN_PERSONAL_WECHAT_PROTOCOLS:
                    raise UnsafePluginConfigError(
                        f"Unsafe personal WeChat reverse-engineering protocol '{value}' is "
                        "strictly forbidden (AGENTS.md §2.2)."
                    )
            _validate_no_inline_secrets(value, cur_path)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _validate_no_inline_secrets(item, f"{path_prefix}[{idx}]")


class OneBotChannelConfig(BaseModel):
    """Configuration for OneBot v11 (QQ / NapCat / Lagrange) adapter."""

    enabled: bool = False
    companion_id: str = "linwan"
    api_base_url: str = "http://127.0.0.1:3000"
    access_token_env: str = "COMPANION_ONEBOT_TOKEN"
    webhook_secret_env: str = "COMPANION_ONEBOT_SECRET"
    bot_self_id: str = ""
    require_at_in_group: bool = True
    allowed_group_ids: list[str] = Field(default_factory=list)
    allowed_user_ids: list[str] = Field(default_factory=list)
    timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)


class TelegramChannelConfig(BaseModel):
    """Configuration for official Telegram Bot API adapter."""

    enabled: bool = False
    companion_id: str = "linwan"
    api_base_url: str = "https://api.telegram.org"
    bot_token_env: str = "COMPANION_TELEGRAM_BOT_TOKEN"
    webhook_secret_env: str = "COMPANION_TELEGRAM_WEBHOOK_SECRET"
    bot_username: str = ""
    require_mention_in_group: bool = True
    allowed_chat_ids: list[str] = Field(default_factory=list)
    timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)


class DiscordChannelConfig(BaseModel):
    """Configuration for official Discord Bot REST / Webhook adapter."""

    enabled: bool = False
    companion_id: str = "linwan"
    api_base_url: str = "https://discord.com/api/v10"
    bot_token_env: str = "COMPANION_DISCORD_BOT_TOKEN"
    public_key_hex: str = ""
    bot_user_id: str = ""
    require_mention_in_guild: bool = True
    allowed_channel_ids: list[str] = Field(default_factory=list)
    timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)


class WeComChannelConfig(BaseModel):
    """Configuration for compliant Enterprise WeChat (WeCom) Group Robot / Official Callback.

    Strictly forbids personal-account reverse-engineering protocols.
    """

    enabled: bool = False
    companion_id: str = "linwan"
    mode: Literal["group_webhook", "official_app_callback"] = "group_webhook"
    protocol: str = "official_wecom"
    api_base_url: str = "https://qyapi.weixin.qq.com"
    webhook_key_env: str = "COMPANION_WECOM_WEBHOOK_KEY"
    callback_token_env: str = "COMPANION_WECOM_CALLBACK_TOKEN"
    corp_id_env: str = "COMPANION_WECOM_CORP_ID"
    timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)

    @model_validator(mode="after")
    def _reject_unsafe_protocol(self) -> WeComChannelConfig:
        norm = self.protocol.strip().lower().replace("-", "_")
        if norm in _FORBIDDEN_PERSONAL_WECHAT_PROTOCOLS:
            raise UnsafePluginConfigError(
                f"Forbidden personal WeChat protocol '{self.protocol}'. "
                "Only official Enterprise WeChat (WeCom) APIs are permitted."
            )
        if "key=" in self.api_base_url.lower():
            raise UnsafePluginConfigError(
                "Do not embed webhook keys in WeCom api_base_url; use webhook_key_env."
            )
        return self


class ChannelsConfig(BaseModel):
    """All optional IM channel adapter switches (all disabled by default)."""

    onebot: OneBotChannelConfig = Field(default_factory=OneBotChannelConfig)
    telegram: TelegramChannelConfig = Field(default_factory=TelegramChannelConfig)
    discord: DiscordChannelConfig = Field(default_factory=DiscordChannelConfig)
    wecom: WeComChannelConfig = Field(default_factory=WeComChannelConfig)


class ExternalMemoryConfig(BaseModel):
    """Configuration for optional external MemoryBackend adapters (Mem0 / Letta)."""

    provider: Literal["local", "mem0", "letta"] = "local"
    mem0_enabled: bool = False
    mem0_base_url: str = "https://api.mem0.ai"
    mem0_api_key_env: str = "COMPANION_MEM0_API_KEY"
    mem0_org_id: str = ""
    mem0_project_id: str = ""
    mem0_timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)

    letta_enabled: bool = False
    letta_base_url: str = "http://127.0.0.1:8283"
    letta_api_key_env: str = "COMPANION_LETTA_API_KEY"
    letta_agent_prefix: str = "companion"
    letta_timeout_sec: float = Field(default=10.0, gt=0.0, le=60.0)


class MultimodalConfig(BaseModel):
    """Configuration for streaming TTS sentence chunking & Live2D/Open-LLM-VTuber bridges."""

    tts_chunking_enabled: bool = False
    tts_min_chunk_chars: int = Field(default=4, ge=1, le=50)
    tts_max_chunk_chars: int = Field(default=120, ge=20, le=500)
    live2d_enabled: bool = False
    open_llm_vtuber_compat: bool = False


class ProactiveConfig(BaseModel):
    """Configuration for offline proactive check-in scheduler (strictly disabled by default)."""

    enabled: bool = False
    min_idle_hours: float = Field(default=8.0, ge=0.1)
    min_interval_hours: float = Field(default=12.0, ge=0.5)
    max_proactive_per_day: int = Field(default=2, ge=0, le=20)
    quiet_hours_start: int = Field(default=23, ge=0, le=23)
    quiet_hours_end: int = Field(default=8, ge=0, le=23)
    check_promises: bool = True
    promise_lead_minutes: int = Field(default=30, ge=0, le=1440)
    target_companions: list[str] = Field(default_factory=list)


class MCPExamplesConfig(BaseModel):
    """Optional toggles for Phase 4 lifestyle example MCP Servers."""

    web_search_enabled: bool = False
    calendar_reminder_enabled: bool = False
    music_together_enabled: bool = False


class ExtensionsConfig(BaseModel):
    """Root configuration for all hot-pluggable Phase 4 ecosystem extensions."""

    enabled: bool = False
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    external_memory: ExternalMemoryConfig = Field(default_factory=ExternalMemoryConfig)
    multimodal: MultimodalConfig = Field(default_factory=MultimodalConfig)
    proactive: ProactiveConfig = Field(default_factory=ProactiveConfig)
    mcp_examples: MCPExamplesConfig = Field(default_factory=MCPExamplesConfig)


def load_extensions_config(config_path: str | Path | None = None) -> ExtensionsConfig:
    """Load optional `extensions` section from YAML without touching core v0.1 AppConfig."""
    if config_path is None:
        return ExtensionsConfig()
    path = Path(config_path)
    if not path.exists():
        return ExtensionsConfig()
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return ExtensionsConfig()
    ext_raw = loaded.get("extensions")
    if not isinstance(ext_raw, dict):
        return ExtensionsConfig()
    _validate_no_inline_secrets(ext_raw, "extensions")
    return ExtensionsConfig.model_validate(ext_raw)
