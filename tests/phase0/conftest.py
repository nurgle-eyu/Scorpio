"""Shared fixtures for Phase 0 offline test suite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine


@pytest.fixture
def base_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path / "companions",
        global_dir=tmp_path / "global",
        timezone="Asia/Shanghai",
    )


@pytest.fixture
def fixed_clock() -> VirtualClock:
    tz = timezone(timedelta(hours=8))
    return VirtualClock(
        "Asia/Shanghai",
        fixed_time=datetime(2026, 12, 5, 20, 0, 0, tzinfo=tz),
    )


@pytest.fixture
def bundle_manager(base_config: AppConfig) -> SoulBundleManager:
    mgr = SoulBundleManager(
        base_config.data_dir,
        base_config.global_dir,
        memory_md_max_lines=base_config.memory.memory_md_max_lines,
        global_memory_shared=base_config.features.global_memory_shared,
    )
    mgr.init_companion("luna", display_name="Luna")
    return mgr


@pytest.fixture
def memory_engine(
    base_config: AppConfig,
    bundle_manager: SoulBundleManager,
    fixed_clock: VirtualClock,
) -> LocalMemoryEngine:
    return LocalMemoryEngine(base_config, bundle_manager=bundle_manager, clock=fixed_clock)


@pytest.fixture
def state_manager(
    base_config: AppConfig,
    memory_engine: LocalMemoryEngine,
    bundle_manager: SoulBundleManager,
    fixed_clock: VirtualClock,
) -> LocalStateManager:
    return LocalStateManager(
        base_config, memory_engine, bundle_manager=bundle_manager, clock=fixed_clock
    )


@pytest.fixture
def mock_router() -> MockModelRouter:
    return MockModelRouter()


@pytest.fixture
def pipeline(
    base_config: AppConfig,
    memory_engine: LocalMemoryEngine,
    state_manager: LocalStateManager,
    mock_router: MockModelRouter,
    fixed_clock: VirtualClock,
) -> CompanionPipeline:
    return CompanionPipeline(
        base_config,
        memory_engine,
        state_manager,
        mock_router,
        clock=fixed_clock,
    )
