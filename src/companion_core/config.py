"""Configuration schema and environment-aware loader for Companion Core."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


class EnvironmentCredential(BaseModel):
    api_key_env: str = ""

    def resolve_api_key(self) -> str | None:
        if not self.api_key_env:
            return None
        return os.getenv(self.api_key_env, "").strip() or None


class ModelSlotConfig(EnvironmentCredential):
    """Configuration for a single LLM routing slot."""

    provider: Literal[
        "mock",
        "openai_compatible",
        "anthropic",
        "gemini",
        "ollama",
    ] = "mock"
    base_url: str = ""
    model: str = "mock-model"
    api_key_base_url: str | None = None
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=8192, ge=64, le=65536)
    disable_thinking: bool = False
    timeout_sec: float = Field(default=60.0, gt=0.0)
    input_price_per_1m: float | None = Field(default=None, ge=0.0)
    cached_input_price_per_1m: float | None = Field(default=None, ge=0.0)
    output_price_per_1m: float | None = Field(default=None, ge=0.0)

    def resolve_api_key(self) -> str | None:
        if self.api_key_base_url is not None and (
            self.provider != "openai_compatible"
            or self.base_url.rstrip("/") != self.api_key_base_url
        ):
            return None
        return super().resolve_api_key()


class EmbeddingSlotConfig(EnvironmentCredential):
    """Optional embedding model configuration (gracefully degrades to FTS5 when disabled)."""

    enabled: bool = False
    provider: Literal["mock", "openai_compatible", "ollama"] = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = ""
    api_key_env: str = "COMPANION_EMBEDDING_API_KEY"
    dimensions: int = Field(default=1024, ge=8, le=8192)


class ModelsConfig(BaseModel):
    """Heterogeneous model slot configuration."""

    chat: ModelSlotConfig = Field(
        default_factory=lambda: ModelSlotConfig(
            provider="mock",
            model="mock-chat",
            api_key_env="COMPANION_CHAT_API_KEY",
            temperature=0.7,
        )
    )
    memory: ModelSlotConfig = Field(
        default_factory=lambda: ModelSlotConfig(
            provider="mock",
            model="mock-memory",
            api_key_env="COMPANION_MEMORY_API_KEY",
            temperature=0.2,
        )
    )
    writing: ModelSlotConfig | None = None
    embedding: EmbeddingSlotConfig = Field(default_factory=EmbeddingSlotConfig)

    def get_slot(self, slot: Literal["chat", "memory", "writing"]) -> ModelSlotConfig:
        if slot == "writing":
            return self.writing if self.writing is not None else self.chat
        if slot == "memory":
            return self.memory
        return self.chat


class MemoryConfig(BaseModel):
    """Three-tier cognitive memory configuration."""

    strategy: Literal["r1_observational", "r2_hybrid"] = "r2_hybrid"
    recall_mode: Literal["auto_prefetch", "agentic_tool"] = "auto_prefetch"
    persona_note_enabled: bool = True
    memory_md_max_lines: int = Field(default=180, ge=20, le=500)
    pre_compaction_flush: bool = True
    pre_compaction_threshold_ratio: float = Field(default=0.80, ge=0.4, le=0.98)
    auto_dream_idle_hours: float = Field(default=6.0, ge=0.1)
    auto_dream_min_turns: int = Field(default=20, ge=1)
    r1_max_observations: int = Field(default=40, ge=5, le=200)
    clarity_summary_days: float = Field(default=7.0, ge=0.5)
    clarity_impression_days: float = Field(default=21.0, ge=1.0)
    auto_extract_enabled: bool = False
    cold_top_k: int = Field(default=6, ge=1, le=50)
    edge_hop_depth: int = Field(default=1, ge=0, le=2)
    recent_window_turns: int = Field(default=12, ge=2, le=100)
    max_context_tokens: int = Field(default=8192, ge=1024, le=200000)
    watcher_debounce_ms: int = Field(default=1500, ge=100, le=30000)


class AntiJunkConfig(BaseModel):
    """Externally configurable Anti-Junk Ingest Gate rules."""

    enabled: bool = True
    min_meaningful_chars: int = Field(default=4, ge=1, le=100)
    duplicate_similarity_threshold: float = Field(default=0.88, ge=0.5, le=1.0)
    echo_similarity_threshold: float = Field(default=0.82, ge=0.5, le=1.0)
    filler_patterns: list[str] = Field(
        default_factory=lambda: [
            r"^(嗯+|哦+|啊+|好(的|吧|呀|哒)?|行|ok|okay|哈哈+|呵呵+|嘿嘿+|晚安|早安|早呀|拜拜|再见|收到|知道了|谢谢|谢啦|没事|没关系)[!！。.~～?？\s]*$",
        ]
    )
    preserve_keywords: list[str] = Field(
        default_factory=lambda: [
            "记得",
            "约定",
            "答应",
            "改天",
            "其实",
            "讨厌",
            "喜欢",
            "过敏",
            "不要",
            "不是",
            "错了",
            "忘掉",
            "删除",
            "生日",
            "周",
            "明天",
            "下周",
            "医院",
            "加班",
            "难过",
            "委屈",
            "生气",
        ]
    )


class FeaturesConfig(BaseModel):
    """Orthogonal feature toggles (D-06 ~ D-09)."""

    input_debounce_ms: int = Field(default=1200, ge=0, le=10000)
    multi_bubble_pacing: bool = True
    temporal_awareness: bool = True
    relationship_friction: bool = False
    character_lorebook: bool = True
    mental_crisis_guard: bool = True
    global_memory_shared: bool = False
    character_strategy: Literal["raw_persona", "soul_plus_anchors", "skill_injected"] = (
        "soul_plus_anchors"
    )


class EvalConfig(BaseModel):
    """Evaluation runner safety & budget controls."""

    real_eval_enabled: bool = False
    max_cost_usd: float = Field(default=5.0, ge=0.0)
    default_longrun_turns: int = Field(default=50, ge=10, le=500)
    output_dir: Path = Path("./eval/runs")

    @field_validator("output_dir", mode="before")
    @classmethod
    def _coerce_output_dir(cls, value: str | Path) -> Path:
        return Path(value)


class ImportLimitsConfig(BaseModel):
    """Hard security bounds for CCv2/CCv3 PNG, JSON, and .charx imports."""

    max_input_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_uncompressed_bytes: int = Field(default=20 * 1024 * 1024, ge=4096, le=200 * 1024 * 1024)
    max_archive_entries: int = Field(default=100, ge=1, le=2000)
    max_single_entry_bytes: int = Field(default=8 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_lore_entries: int = Field(default=500, ge=1, le=5000)
    max_compression_ratio: float = Field(default=100.0, ge=2.0, le=1000.0)


class CharacterConfig(BaseModel):
    """Character engine, Lorebook trigger, and anti-repetition controls."""

    lorebook_token_budget: int = Field(default=1024, ge=64, le=16384)
    lorebook_scan_depth: int = Field(default=4, ge=1, le=20)
    anti_repetition_window: int = Field(default=20, ge=5, le=50)
    import_limits: ImportLimitsConfig = Field(default_factory=ImportLimitsConfig)


class MCPServerConfig(BaseModel):
    """Configuration for a single standard MCP Server (stdio / SSE / Streamable HTTP)."""

    name: str
    transport: Literal["stdio", "sse", "streamable_http"] = "stdio"
    command: list[str] = Field(default_factory=list)
    url: str = ""
    env_vars: list[str] = Field(default_factory=list)
    headers_env: dict[str, str] = Field(default_factory=dict)
    timeout_sec: float = Field(default=15.0, gt=0.0, le=120.0)
    enabled: bool = True
    side_effect_tools: list[str] = Field(default_factory=list)
    allow_in_writing_mode: bool = False


class MCPConfig(BaseModel):
    """MCP Client and tool bridge configuration."""

    enabled: bool = True
    servers: list[MCPServerConfig] = Field(default_factory=list)


class ServerTokenConfig(BaseModel):
    """API token definition referencing an environment variable (never inline secrets)."""

    name: str = "owner"
    token_env: str = "COMPANION_SERVER_TOKEN"
    allowed_companions: list[str] = Field(default_factory=lambda: ["*"])
    scopes: list[Literal["chat", "admin", "debug"]] = Field(
        default_factory=lambda: ["chat", "admin", "debug"]
    )

    def resolve_token(self) -> str | None:
        if not self.token_env:
            return None
        return os.getenv(self.token_env, "").strip() or None


class ServerConfig(BaseModel):
    """HTTP / WebSocket / OpenAI-compatible server defaults and security policy."""

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    allow_non_loopback: bool = False
    allowed_origins: list[str] = Field(default_factory=list)
    auth_tokens: list[ServerTokenConfig] = Field(default_factory=list)
    openai_merge_bubbles: bool = True

    def effective_allowed_origins(self) -> list[str]:
        if self.allowed_origins:
            return [origin.rstrip("/") for origin in self.allowed_origins if origin.strip()]
        return [
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            f"http://[::1]:{self.port}",
        ]


class AppConfig(BaseModel):
    """Root configuration schema for Companion Core."""

    data_dir: Path = Path("./companions")
    global_dir: Path = Path("./global")
    timezone: str = "Asia/Shanghai"
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    anti_junk: AntiJunkConfig = Field(default_factory=AntiJunkConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    character: CharacterConfig = Field(default_factory=CharacterConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    eval: EvalConfig = Field(default_factory=EvalConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    @field_validator("data_dir", "global_dir", mode="before")
    @classmethod
    def _coerce_path(cls, value: str | Path) -> Path:
        return Path(value)


def _apply_env_overrides(raw: dict[str, Any]) -> dict[str, Any]:
    """Apply COMPANION_* environment overrides without mutating caller dicts."""
    data: dict[str, Any] = {k: v for k, v in raw.items()}

    if env_data_dir := os.getenv("COMPANION_DATA_DIR"):
        data["data_dir"] = env_data_dir
    if env_global_dir := os.getenv("COMPANION_GLOBAL_DIR"):
        data["global_dir"] = env_global_dir
    if env_tz := os.getenv("COMPANION_TIMEZONE"):
        data["timezone"] = env_tz

    models = dict(data.get("models") or {})
    for slot in ("chat", "memory", "writing"):
        prefix = f"COMPANION_{slot.upper()}_"
        provider = os.getenv(f"{prefix}PROVIDER")
        base_url = os.getenv(f"{prefix}BASE_URL")
        model_name = os.getenv(f"{prefix}MODEL")
        if provider or base_url or model_name:
            slot_cfg = dict(models.get(slot) or {})
            if provider:
                slot_cfg["provider"] = provider
            if base_url:
                slot_cfg["base_url"] = base_url
            if model_name:
                slot_cfg["model"] = model_name
            models[slot] = slot_cfg

    emb_enabled = os.getenv("COMPANION_EMBEDDING_ENABLED")
    emb_provider = os.getenv("COMPANION_EMBEDDING_PROVIDER")
    emb_base_url = os.getenv("COMPANION_EMBEDDING_BASE_URL")
    emb_model = os.getenv("COMPANION_EMBEDDING_MODEL")
    if any(v is not None for v in (emb_enabled, emb_provider, emb_base_url, emb_model)):
        emb_cfg = dict(models.get("embedding") or {})
        if emb_enabled is not None:
            emb_cfg["enabled"] = emb_enabled.lower() in {"1", "true", "yes", "on"}
        if emb_provider:
            emb_cfg["provider"] = emb_provider
        if emb_base_url:
            emb_cfg["base_url"] = emb_base_url
        if emb_model:
            emb_cfg["model"] = emb_model
        models["embedding"] = emb_cfg

    if models:
        data["models"] = models

    memory = dict(data.get("memory") or {})
    if strategy := os.getenv("COMPANION_MEMORY_STRATEGY"):
        memory["strategy"] = strategy
    if recall_mode := os.getenv("COMPANION_MEMORY_RECALL_MODE"):
        memory["recall_mode"] = recall_mode
    if memory:
        data["memory"] = memory

    features = dict(data.get("features") or {})
    if (debounce := os.getenv("COMPANION_INPUT_DEBOUNCE_MS")) is not None:
        features["input_debounce_ms"] = int(debounce)
    if (friction := os.getenv("COMPANION_RELATIONSHIP_FRICTION")) is not None:
        features["relationship_friction"] = friction.lower() in {"1", "true", "yes", "on"}
    if char_strategy := os.getenv("COMPANION_CHARACTER_STRATEGY"):
        features["character_strategy"] = char_strategy
    if features:
        data["features"] = features

    eval_cfg = dict(data.get("eval") or {})
    if (real_eval := os.getenv("COMPANION_EVAL_REAL_ENABLED")) is not None:
        eval_cfg["real_eval_enabled"] = real_eval.lower() in {"1", "true", "yes", "on"}
    if (max_cost := os.getenv("COMPANION_EVAL_MAX_COST_USD")) is not None:
        eval_cfg["max_cost_usd"] = float(max_cost)
    if eval_cfg:
        data["eval"] = eval_cfg

    return data


def load_config(
    config_path: str | Path | None = None,
    *,
    env_file: str | Path | None = ".env",
    load_env: bool = True,
) -> AppConfig:
    """Load AppConfig from YAML file with optional .env and environment variable overrides."""
    if load_env and env_file is not None:
        env_path = Path(env_file)
        if env_path.exists():
            load_dotenv(env_path, override=False)

    raw: dict[str, Any] = {}
    if config_path is not None:
        path = Path(config_path)
        if path.exists():
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
    else:
        for candidate in (Path("config.yaml"), Path("config.example.yaml")):
            if candidate.exists():
                loaded = yaml.safe_load(candidate.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
                break

    models = raw.get("models")
    if isinstance(models, dict):
        for slot in ("chat", "memory", "writing", "embedding"):
            settings = models.get(slot)
            if isinstance(settings, dict) and "api_key" in settings:
                raise ValueError(f"models.{slot}.api_key is forbidden in YAML. Use api_key_env.")
    server = raw.get("server")
    if isinstance(server, dict):
        auth_tokens = server.get("auth_tokens")
        if isinstance(auth_tokens, list):
            for idx, entry in enumerate(auth_tokens):
                if isinstance(entry, dict) and "token" in entry:
                    raise ValueError(
                        f"server.auth_tokens[{idx}].token is forbidden in YAML. Use token_env."
                    )
    merged = _apply_env_overrides(raw)
    return AppConfig.model_validate(merged)
