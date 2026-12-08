"""Server runtime container coordinating Memory, State, Character, MCP, Pipeline, and Traces."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from companion_core.character.card_importer import read_companion_greetings
from companion_core.character.creator import ConversationalCharacterCreator
from companion_core.character.engine import Phase2CharacterEngine
from companion_core.config import AppConfig, ModelsConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.coalescer import TurnCoalescer, conversation_scope
from companion_core.core.mvu import (
    resolve_effective_workspace_vars,
    validate_workspace_scope,
)
from companion_core.core.pipeline import (
    CompanionPipeline,
    TextDeltaCallback,
    ToolEventCallback,
)
from companion_core.core.protocols import MCPBridge, ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    ChatMessage,
    CoalescedTurn,
    ConversationNode,
    InteractionMode,
    LoreEntry,
    StateChangeProposal,
    ToolCallRequest,
    TurnContext,
    UserActionEvent,
    VarPatch,
)
from companion_core.llm.router import HeterogeneousModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.memory.bundle import SoulBundleManager, WorkspaceConflictError
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.presets.builtin_presets import PresetManager
from companion_core.safety.crisis_guard import MentalCrisisGuardMiddleware
from companion_core.writing import (
    CanonConsistencyChecker,
    CanonEntryProposal,
    CanonSyncEngine,
    WritingRewriter,
)

logger = logging.getLogger(__name__)


class CompanionServerRuntime:
    """Shared cognitive core runtime mounted inside FastAPI app.state."""

    def __init__(
        self,
        config: AppConfig,
        *,
        model_router: ModelRouter | None = None,
        mcp_bridge: MCPBridge | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self.config = config
        self.clock = clock or VirtualClock(config.timezone)
        self.bundle = SoulBundleManager(
            config.data_dir,
            config.global_dir,
            memory_md_max_lines=config.memory.memory_md_max_lines,
            global_memory_shared=config.features.global_memory_shared,
        )
        self.router: ModelRouter = model_router or HeterogeneousModelRouter(
            config.models,
            max_cost_usd=config.eval.max_cost_usd,
        )
        self.memory = LocalMemoryEngine(
            config,
            bundle_manager=self.bundle,
            clock=self.clock,
            model_router=self.router,
        )
        self.state_manager = LocalStateManager(
            config,
            self.memory,
            bundle_manager=self.bundle,
            clock=self.clock,
        )
        self.character = Phase2CharacterEngine(config, self.bundle)
        self.creator = ConversationalCharacterCreator()
        self.mcp_bridge: MCPBridge = mcp_bridge or StandardMCPBridge(config.mcp)
        self.crisis_guard = MentalCrisisGuardMiddleware(
            enabled=config.features.mental_crisis_guard,
        )
        self.coalescer = TurnCoalescer(
            debounce_ms=config.features.input_debounce_ms,
            clock=self.clock,
        )
        self.preset_manager = PresetManager(config.global_dir)
        self.rewriter = WritingRewriter(
            self.bundle,
            self.router,
            preset_manager=self.preset_manager,
        )
        self.canon_sync = CanonSyncEngine(self.bundle, self.memory, self.router)
        self.consistency = CanonConsistencyChecker(self.bundle, self.router)
        self.pipeline = CompanionPipeline(
            config,
            self.memory,
            self.state_manager,
            self.router,
            clock=self.clock,
            character_engine=self.character,
            mcp_bridge=self.mcp_bridge,
            crisis_guard=self.crisis_guard,
            preset_manager=self.preset_manager,
        )
        # Per-session turn locks and last interaction timestamps
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._last_turn_time: dict[str, str] = {}
        self._active_turns: dict[str, int] = {}
        self._last_activity: dict[str, str] = {}
        self._dream_locks: dict[str, asyncio.Lock] = {}
        self.dream_notices: dict[str, set[asyncio.Queue[None]]] = {}
        self._dream_wakeup = asyncio.Event()
        self._dream_task: asyncio.Task[None] | None = None
        self._stopping = False
        # In-memory trace cache backed by companion-local traces.jsonl (stripped on export)
        self._traces: dict[tuple[str, str], dict[str, Any]] = {}

    def resolve_examples_root(self) -> Path | None:
        """Locate the sanitized example companion templates directory."""
        candidates: list[Path] = [self.bundle.data_dir / "examples"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "companions" / "examples")
        candidates.extend(
            [
                Path(__file__).resolve().parents[3] / "companions" / "examples",
                Path.cwd() / "companions" / "examples",
            ]
        )
        for candidate in candidates:
            if candidate.is_dir():
                return candidate.resolve()
        return None

    def list_example_templates(self) -> list[dict[str, str]]:
        root = self.resolve_examples_root()
        if root is None:
            return []
        templates: list[dict[str, str]] = []
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and (entry / "SOUL.md").is_file():
                first_line = ""
                for line in (entry / "SOUL.md").read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        first_line = line.strip().lstrip("# ").strip()
                        break
                templates.append({"template_id": entry.name, "title": first_line or entry.name})
        return templates

    def _get_session_lock(self, key: str) -> asyncio.Lock:
        lock = self._session_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[key] = lock
        return lock

    def companion_exists(self, companion_id: str) -> bool:
        root = self.bundle.companion_root(companion_id)
        return root.is_dir() and (root / "SOUL.md").is_file()

    def sync_feature_config(self) -> None:
        """Propagate runtime config toggles to child engines."""
        self.character.sync_config(self.config)
        self.crisis_guard.enabled = self.config.features.mental_crisis_guard
        self.coalescer.debounce_ms = self.config.features.input_debounce_ms
        self.bundle.global_memory_shared = self.config.features.global_memory_shared

    def reload_models(self, new_models: ModelsConfig) -> None:
        """Hot-update runtime model routing slots across pipeline and memory engines."""
        self.config.models = new_models
        if isinstance(self.router, HeterogeneousModelRouter):
            self.router.models = new_models
        else:
            new_router = HeterogeneousModelRouter(
                new_models,
                max_cost_usd=self.config.eval.max_cost_usd,
            )
            self.router = new_router
            self.pipeline.router = new_router
            self.memory.model_router = new_router
            self.memory.extractor.model_router = new_router
            self.rewriter.router = new_router
            self.canon_sync.router = new_router
            self.consistency.router = new_router

    def _dream_lock(self, companion_id: str) -> asyncio.Lock:
        return self._dream_locks.setdefault(companion_id, asyncio.Lock())

    @asynccontextmanager
    async def _track_turn(self, companion_id: str) -> AsyncIterator[None]:
        async with self._dream_lock(companion_id):
            self._active_turns[companion_id] = self._active_turns.get(companion_id, 0) + 1
        try:
            yield
        finally:
            self._last_activity[companion_id] = self.clock.now_iso(companion_id)
            self._active_turns[companion_id] -= 1

    async def maybe_run_silent_dream(self, companion_id: str) -> None:
        """Run maintenance only between turns and after both persisted thresholds are met."""
        async with self._dream_lock(companion_id):
            if self._active_turns.get(companion_id) or self._stopping:
                return
            last_activity = self._last_activity.get(companion_id)
            if last_activity is None:
                store = self.memory.get_store(companion_id)
                last_activity = await asyncio.to_thread(store.last_user_turn_at)
            if last_activity is None:
                return
            idle_seconds = self.clock.elapsed_seconds(last_activity, self.clock.now(companion_id))
            if not await self.memory.should_run_auto_dream(companion_id, idle_seconds):
                return
            report = await self.memory.run_auto_dream(companion_id, trigger="silent_auto")
            if report.status == "ok":
                for queue in self.dream_notices.get(companion_id, ()):
                    if not queue.full():
                        queue.put_nowait(None)

    def start_maintenance(self) -> None:
        self._stopping = False
        self._dream_task = asyncio.create_task(self._maintain_when_idle())

    async def _maintain_when_idle(self) -> None:
        while not self._stopping:
            self._dream_wakeup.clear()
            for companion_id in await asyncio.to_thread(self.bundle.list_companions):
                try:
                    await self.maybe_run_silent_dream(companion_id)
                except Exception:
                    logger.exception("Auto Dream failed for companion %s", companion_id)
            if not self._stopping:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._dream_wakeup.wait(), timeout=30)

    async def _persist_tree_node(
        self,
        companion_id: str,
        node: ConversationNode,
        *,
        deactivate_siblings: bool = False,
    ) -> ConversationNode:
        store = self.memory.get_store(companion_id)
        await asyncio.to_thread(
            store.insert_conversation_node, node, deactivate_siblings=deactivate_siblings
        )
        await asyncio.to_thread(
            self.bundle.append_archive_record,
            companion_id,
            "conversation_nodes",
            {**node.model_dump(), "deactivate_siblings": deactivate_siblings},
        )
        return node

    async def _archive_branch_activation(
        self,
        companion_id: str,
        session_id: str,
        scope: str,
        node_id: str,
        make_leaf: bool | None = None,
    ) -> None:
        await asyncio.to_thread(
            self.bundle.append_archive_record,
            companion_id,
            "conversation_nodes",
            {
                "op": "activate",
                "session_id": session_id,
                "scope": scope,
                "node_id": node_id,
                "make_leaf": make_leaf,
            },
        )

    def _serialize_tree_node(
        self,
        companion_id: str,
        node: ConversationNode,
        *,
        mode: InteractionMode | None = None,
    ) -> dict[str, Any]:
        payload = node.model_dump()
        eff_mode = mode if mode is not None else (
            InteractionMode.RP if node.scope.startswith("workspace:") else InteractionMode.CHAT
        )
        if node.role == "assistant" and eff_mode == InteractionMode.RP:
            dual = self.character.render_dual_view(
                companion_id,
                node.content,
                mode=InteractionMode.RP,
            )
            payload["display_content"] = dual.display_content
            payload["quick_actions"] = dual.quick_actions
            payload["has_rich_html"] = dual.has_rich_html
        else:
            payload["display_content"] = node.content
            payload["quick_actions"] = []
            payload["has_rich_html"] = False
        return payload

    async def _build_tree_payload(
        self,
        companion_id: str,
        session_id: str,
        scope: str,
        *,
        mode: InteractionMode | None = None,
    ) -> dict[str, Any]:
        store = self.memory.get_store(companion_id)
        nodes = await asyncio.to_thread(store.list_conversation_nodes, session_id, scope)
        active_path = await asyncio.to_thread(store.get_active_path, session_id, scope)
        siblings_by_group: dict[str, list[dict[str, Any]]] = {}
        for n in nodes:
            siblings_by_group.setdefault(n.swipe_group_id, []).append(
                {
                    "node_id": n.node_id,
                    "swipe_index": n.swipe_index,
                    "is_active": n.is_active,
                    "state_version": n.state_version,
                    "created_at": n.created_at,
                }
            )
        state = await self.state_manager.get_current(companion_id)
        return {
            "companion_id": companion_id,
            "session_id": session_id,
            "scope": scope,
            "active_leaf_id": active_path[-1].node_id if active_path else None,
            "active_path": [
                self._serialize_tree_node(companion_id, n, mode=mode) for n in active_path
            ],
            "nodes": [self._serialize_tree_node(companion_id, n, mode=mode) for n in nodes],
            "siblings_by_group": siblings_by_group,
            "current_state_version": state.version,
        }

    async def get_workspace_vars(
        self, companion_id: str, workspace_id: str
    ) -> dict[str, Any]:
        scope = validate_workspace_scope(f"workspace:{workspace_id}")
        state = await self.state_manager.get_current(companion_id)
        eff_vars, eff_schema = resolve_effective_workspace_vars(
            state.workspace_vars, state.var_schemas, scope
        )
        return {
            "companion_id": companion_id,
            "workspace_id": workspace_id,
            "scope": scope,
            "state_version": state.version,
            "vars": eff_vars,
            "schema": eff_schema,
            "workspace_scopes": sorted(state.workspace_vars.keys()),
        }

    async def patch_workspace_vars(
        self,
        companion_id: str,
        workspace_id: str,
        patches: list[VarPatch],
        *,
        reason: str = "user_manual_var_edit",
        schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scope = validate_workspace_scope(f"workspace:{workspace_id}")
        normalized_patches = [
            p.model_copy(update={"scope": scope}) for p in patches
        ]
        proposal = StateChangeProposal(
            reason=reason,
            var_patches=normalized_patches,
            var_schemas={scope: schema} if schema is not None else None,
        )
        turn_id = f"var_edit_{uuid.uuid4().hex[:10]}"
        result = await self.state_manager.propose_and_commit(companion_id, turn_id, proposal)
        eff_vars, eff_schema = resolve_effective_workspace_vars(
            result.state.workspace_vars, result.state.var_schemas, scope
        )
        return {
            "companion_id": companion_id,
            "workspace_id": workspace_id,
            "scope": scope,
            "state_version": result.new_version,
            "vars": eff_vars,
            "schema": eff_schema,
            "notes": result.notes,
        }

    def list_lorebook_entries(self, companion_id: str) -> dict[str, Any]:
        entries = self.character.lorebook.load_entries(companion_id)
        groups = sorted({e.group for e in entries if e.group})
        serialized: list[dict[str, Any]] = []
        for e in entries:
            if e.constant and not e.condition:
                cache_hint = "static_prefix"
            elif e.depth > 0 or e.position == "at_depth":
                cache_hint = f"depth_{e.depth}"
            else:
                cache_hint = "dynamic_inject"
            serialized.append({**e.model_dump(), "cache_hint": cache_hint})
        return {
            "companion_id": companion_id,
            "entries": serialized,
            "groups": groups,
            "total": len(serialized),
            "enabled_count": sum(1 for e in entries if e.enabled),
        }

    def upsert_lorebook_entry(self, companion_id: str, entry: LoreEntry) -> dict[str, Any]:
        entries = self.character.lorebook.load_entries(companion_id)
        replaced = False
        for idx, existing in enumerate(entries):
            if existing.entry_id == entry.entry_id:
                entries[idx] = entry
                replaced = True
                break
        if not replaced:
            entries.append(entry)
        self.character.lorebook.save_entries(companion_id, entries)
        return self.list_lorebook_entries(companion_id)

    def update_lorebook_entry(
        self, companion_id: str, entry_id: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        entries = self.character.lorebook.load_entries(companion_id)
        target_idx = next((i for i, e in enumerate(entries) if e.entry_id == entry_id), None)
        if target_idx is None:
            raise KeyError(f"Lorebook entry '{entry_id}' not found.")
        merged = entries[target_idx].model_copy(update=updates)
        entries[target_idx] = LoreEntry.model_validate(merged.model_dump())
        self.character.lorebook.save_entries(companion_id, entries)
        return self.list_lorebook_entries(companion_id)

    def delete_lorebook_entry(self, companion_id: str, entry_id: str) -> dict[str, Any]:
        entries = self.character.lorebook.load_entries(companion_id)
        kept = [e for e in entries if e.entry_id != entry_id]
        if len(kept) == len(entries):
            raise KeyError(f"Lorebook entry '{entry_id}' not found.")
        self.character.lorebook.save_entries(companion_id, kept)
        return self.list_lorebook_entries(companion_id)

    async def get_greetings(
        self,
        companion_id: str,
        *,
        session_id: str = "default",
        workspace_id: str | None = None,
        mode: InteractionMode | None = None,
    ) -> dict[str, Any]:
        scope = conversation_scope(workspace_id, mode)
        eff_mode = mode if mode is not None else (
            InteractionMode.RP if scope.startswith("workspace:") else InteractionMode.CHAT
        )
        greetings = await asyncio.to_thread(read_companion_greetings, self.bundle, companion_id)
        if eff_mode == InteractionMode.RP:
            for g in greetings:
                dual = self.character.render_dual_view(
                    companion_id, str(g["content"]), mode=InteractionMode.RP
                )
                g["display_content"] = dual.display_content
                g["quick_actions"] = dual.quick_actions
                g["has_rich_html"] = dual.has_rich_html
        else:
            for g in greetings:
                g["display_content"] = g["content"]
                g["quick_actions"] = []
                g["has_rich_html"] = False
        store = self.memory.get_store(companion_id)
        active_path = await asyncio.to_thread(store.get_active_path, session_id, scope)
        greeting_group = f"greeting:{session_id}:{scope}"
        active_index = 0
        has_conversation = False
        if active_path:
            root = active_path[0]
            if root.swipe_group_id == greeting_group:
                active_index = root.swipe_index
                has_conversation = len(active_path) > 1
            else:
                has_conversation = True
        return {
            "companion_id": companion_id,
            "session_id": session_id,
            "scope": scope,
            "greetings": greetings,
            "active_index": active_index,
            "has_conversation": has_conversation,
        }

    async def select_greeting(
        self,
        companion_id: str,
        greeting_index: int,
        *,
        session_id: str = "default",
        workspace_id: str | None = None,
        mode: InteractionMode | None = None,
    ) -> dict[str, Any]:
        scope = conversation_scope(workspace_id, mode)
        greetings = await asyncio.to_thread(read_companion_greetings, self.bundle, companion_id)
        if mode == InteractionMode.RP or (mode is None and scope.startswith("workspace:")):
            for g in greetings:
                dual = self.character.render_dual_view(
                    companion_id, str(g["content"]), mode=InteractionMode.RP
                )
                g["display_content"] = dual.display_content
                g["quick_actions"] = dual.quick_actions
                g["has_rich_html"] = dual.has_rich_html
        else:
            for g in greetings:
                g["display_content"] = g["content"]
                g["quick_actions"] = []
                g["has_rich_html"] = False
        if not greetings:
            raise KeyError(f"Companion '{companion_id}' defines no opening greetings.")
        if greeting_index < 0 or greeting_index >= len(greetings):
            raise IndexError(
                f"greeting_index {greeting_index} out of range (0..{len(greetings) - 1})."
            )

        lock_key = f"{companion_id}:{session_id}"
        async with self._get_session_lock(lock_key):
            store = self.memory.get_store(companion_id)
            greeting_group = f"greeting:{session_id}:{scope}"
            existing_siblings = await asyncio.to_thread(store.list_swipe_siblings, greeting_group)
            prev_active = next((n for n in existing_siblings if n.is_active), None)
            chosen_existing = next(
                (n for n in existing_siblings if n.swipe_index == greeting_index), None
            )

            baseline_ver = await self.state_manager.ensure_snapshot(
                companion_id, reason="greeting_baseline"
            )
            now_iso = self.clock.now_iso(companion_id)

            if chosen_existing is not None:
                new_path = await asyncio.to_thread(
                    store.activate_node_branch,
                    session_id,
                    scope,
                    chosen_existing.node_id,
                    make_leaf=False,
                )
                await self._archive_branch_activation(
                    companion_id, session_id, scope, chosen_existing.node_id, make_leaf=False
                )
                target_ver = next(
                    (n.state_version for n in reversed(new_path) if n.state_version is not None),
                    baseline_ver,
                )
                restored_state = await self.state_manager.rollback(
                    companion_id, target_ver, scope=scope
                )
                chosen_node = chosen_existing
            else:
                chosen_node = ConversationNode(
                    node_id=f"node_greet_{uuid.uuid4().hex[:10]}",
                    parent_node_id=None,
                    session_id=session_id,
                    scope=scope,
                    role="assistant",
                    content=str(greetings[greeting_index]["content"]),
                    swipe_group_id=greeting_group,
                    swipe_index=greeting_index,
                    is_active=True,
                    state_version=baseline_ver,
                    turn_id=None,
                    created_at=now_iso,
                )
                await self._persist_tree_node(
                    companion_id, chosen_node, deactivate_siblings=True
                )
                cur_state = await self.state_manager.get_current(companion_id)
                restored_state = (
                    await self.state_manager.rollback(companion_id, baseline_ver, scope=scope)
                    if cur_state.version != baseline_ver
                    else cur_state
                )

            if prev_active is not None and prev_active.node_id != chosen_node.node_id:
                await self.memory.record_user_action_event(
                    companion_id,
                    UserActionEvent(
                        event_id=f"uae_{uuid.uuid4().hex[:12]}",
                        session_id=session_id,
                        scope=scope,
                        event_type="swipe_switched",
                        target_id=chosen_node.node_id,
                        payload={
                            "kind": "greeting",
                            "swipe_group_id": greeting_group,
                            "from_node_id": prev_active.node_id,
                            "to_node_id": chosen_node.node_id,
                            "swipe_index": greeting_index,
                        },
                        created_at=now_iso,
                    ),
                )

            tree = await self._build_tree_payload(companion_id, session_id, scope, mode=mode)
            return {
                "greeting": greetings[greeting_index],
                "active_index": greeting_index,
                "node": chosen_node.model_dump(),
                "state": restored_state.model_dump(),
                "tree": tree,
            }

    async def get_conversation_tree(
        self,
        companion_id: str,
        *,
        session_id: str = "default",
        workspace_id: str | None = None,
        mode: InteractionMode | None = None,
    ) -> dict[str, Any]:
        scope = conversation_scope(workspace_id, mode)
        return await self._build_tree_payload(companion_id, session_id, scope, mode=mode)

    # ------------------------------------------------------------------
    # v0.3 S3: Writing Studio (Rewriter, Canon Sync & Consistency Check)
    # ------------------------------------------------------------------

    async def rewrite_workspace_passage(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        passage: str,
        instruction: str = "",
        doc_name: str = "ch01_draft.md",
        context_before: str = "",
        context_after: str = "",
        deep_review: bool = False,
        session_id: str = "main_desktop",
    ) -> dict[str, Any]:
        result = await self.rewriter.rewrite(
            companion_id,
            workspace_id,
            passage=passage,
            instruction=instruction,
            doc_name=doc_name,
            context_before=context_before,
            context_after=context_after,
            deep_review=deep_review,
            session_id=session_id,
        )
        return {
            "companion_id": companion_id,
            "scope": f"workspace:{workspace_id}",
            **result.model_dump(),
        }

    async def record_rewrite_decision(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        rewrite_id: str,
        action: str,
        doc_name: str = "ch01_draft.md",
        original_text: str = "",
        revised_text: str = "",
        expected_doc_content: str | None = None,
        updated_doc_content: str | None = None,
        apply_to_doc: bool = True,
        deep_review: bool = False,
        session_id: str = "main_desktop",
    ) -> dict[str, Any]:
        if action not in ("accept", "reject"):
            raise ValueError(f"Unsupported rewrite decision action: {action!r}")

        scope = f"workspace:{workspace_id}"
        self.bundle.resolve_workspace_file(companion_id, workspace_id, doc_name)

        saved_doc = False
        new_doc_content: str | None = None
        if action == "accept" and apply_to_doc:
            if updated_doc_content is not None and expected_doc_content is not None:
                new_doc_content = updated_doc_content
            else:
                # Older clients can safely replace one unambiguous passage on the latest draft.
                current = await asyncio.to_thread(
                    self.bundle.read_workspace_doc, companion_id, workspace_id, doc_name
                )
                if expected_doc_content is None:
                    expected_doc_content = current
                if original_text and current.count(original_text) == 1:
                    new_doc_content = current.replace(original_text, revised_text, 1)
                elif not current and not original_text:
                    new_doc_content = revised_text
                else:
                    raise WorkspaceConflictError("原选段已变化或不唯一，请重新选择。")
                if updated_doc_content is not None and updated_doc_content != new_doc_content:
                    raise WorkspaceConflictError("整篇写回需要与磁盘稿件匹配的基准版本。")
            await asyncio.to_thread(
                self.bundle.write_workspace_doc,
                companion_id,
                workspace_id,
                doc_name,
                new_doc_content,
                expected_content=expected_doc_content,
            )
            saved_doc = True

        event_type = "rewrite_accepted" if action == "accept" else "rewrite_rejected"
        now_iso = self.clock.now_iso(companion_id)
        ev = await self.memory.record_user_action_event(
            companion_id,
            UserActionEvent(
                event_id=f"uae_{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                scope=scope,
                event_type=event_type,
                target_id=rewrite_id,
                payload={
                    "workspace_id": workspace_id,
                    "doc_name": doc_name,
                    "deep_review": deep_review,
                    "saved_doc": saved_doc,
                    "original_len": len(original_text),
                    "revised_len": len(revised_text),
                },
                created_at=now_iso,
            ),
        )
        return {
            "companion_id": companion_id,
            "workspace_id": workspace_id,
            "scope": scope,
            "action": action,
            "rewrite_id": rewrite_id,
            "saved_doc": saved_doc,
            "doc_name": doc_name,
            "doc_content": new_doc_content,
            "event": ev.model_dump(),
        }

    async def sync_workspace_canon(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        action: str = "propose",
        doc_name: str | None = None,
        source_text: str = "",
        session_id: str = "main_desktop",
        include_recent_chat: bool = True,
        proposals: list[CanonEntryProposal] | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        if action == "propose":
            res = await self.canon_sync.propose(
                companion_id,
                workspace_id,
                doc_name=doc_name,
                source_text=source_text,
                session_id=session_id,
                include_recent_chat=include_recent_chat,
            )
            return {"companion_id": companion_id, **res.model_dump()}
        if action == "confirm":
            applied = await self.canon_sync.confirm_and_apply(
                companion_id,
                workspace_id,
                list(proposals or []),
                confirmed=confirmed,
            )
            return {"companion_id": companion_id, **applied.model_dump()}
        raise ValueError(f"Unsupported sync-canon action: {action!r}")

    async def check_workspace_consistency(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        doc_name: str = "ch01_draft.md",
        draft_text: str | None = None,
    ) -> dict[str, Any]:
        self.bundle.resolve_workspace_file(companion_id, workspace_id, doc_name)
        report = await self.consistency.check(
            companion_id,
            workspace_id,
            doc_name=doc_name,
            draft_text=draft_text,
        )
        return {
            "companion_id": companion_id,
            "scope": f"workspace:{workspace_id}",
            **report.model_dump(),
        }

    async def activate_branch(
        self,
        companion_id: str,
        node_id: str,
        *,
        make_leaf: bool | None = None,
    ) -> dict[str, Any]:
        """Switch active branch to `node_id` and sync-rollback `state.json` via StateManager."""
        store = self.memory.get_store(companion_id)
        target = await asyncio.to_thread(store.get_conversation_node, node_id)
        if target is None:
            raise KeyError(f"Conversation node '{node_id}' not found.")

        lock_key = f"{companion_id}:{target.session_id}"
        async with self._get_session_lock(lock_key):
            new_path = await asyncio.to_thread(
                store.activate_node_branch,
                target.session_id,
                target.scope,
                node_id,
                make_leaf=make_leaf,
            )
            await self._archive_branch_activation(
                companion_id, target.session_id, target.scope, node_id, make_leaf=make_leaf
            )
            target_state_version = next(
                (n.state_version for n in reversed(new_path) if n.state_version is not None),
                None,
            )
            if target_state_version is not None:
                restored_state = await self.state_manager.rollback(
                    companion_id, target_state_version, scope=target.scope
                )
            else:
                restored_state = await self.state_manager.get_current(companion_id)

            tree = await self._build_tree_payload(
                companion_id, target.session_id, target.scope
            )
            return {
                "activated_node_id": node_id,
                "restored_from_version": target_state_version,
                "state": restored_state.model_dump(),
                "tree": tree,
            }

    async def swipe_node(
        self,
        companion_id: str,
        node_id: str,
        *,
        action: str = "switch",
        swipe_index: int | None = None,
        mode: InteractionMode | None = None,
        state_proposal: StateChangeProposal | None = None,
    ) -> dict[str, Any]:
        """Switch to a sibling swipe (with state rollback) or regenerate a new assistant swipe."""
        store = self.memory.get_store(companion_id)
        target = await asyncio.to_thread(store.get_conversation_node, node_id)
        if target is None:
            raise KeyError(f"Conversation node '{node_id}' not found.")

        if mode is None:
            mode = InteractionMode.CHAT if target.scope == "character" else InteractionMode.RP
        lock_key = f"{companion_id}:{target.session_id}"
        async with self._get_session_lock(lock_key), self._track_turn(companion_id):
            if action == "switch":
                siblings = await asyncio.to_thread(store.list_swipe_siblings, target.swipe_group_id)
                if not siblings:
                    raise KeyError(f"No swipe siblings found for node '{node_id}'.")
                if swipe_index is None:
                    cur_pos = next(
                        (i for i, n in enumerate(siblings) if n.node_id == target.node_id), 0
                    )
                    chosen = siblings[(cur_pos + 1) % len(siblings)]
                else:
                    chosen = next((n for n in siblings if n.swipe_index == swipe_index), None)
                    if chosen is None:
                        raise KeyError(
                            f"Swipe index {swipe_index} not found in group "
                            f"'{target.swipe_group_id}'."
                        )

                new_path = await asyncio.to_thread(
                    store.activate_node_branch,
                    target.session_id,
                    target.scope,
                    chosen.node_id,
                    make_leaf=False,
                )
                await self._archive_branch_activation(
                    companion_id,
                    target.session_id,
                    target.scope,
                    chosen.node_id,
                    make_leaf=False,
                )
                target_ver = next(
                    (n.state_version for n in reversed(new_path) if n.state_version is not None),
                    None,
                )
                if target_ver is not None:
                    restored_state = await self.state_manager.rollback(
                        companion_id, target_ver, scope=target.scope
                    )
                else:
                    restored_state = await self.state_manager.get_current(companion_id)

                now_iso = self.clock.now_iso(companion_id)
                if chosen.node_id != target.node_id:
                    await self.memory.record_user_action_event(
                        companion_id,
                        UserActionEvent(
                            event_id=f"uae_{uuid.uuid4().hex[:12]}",
                            session_id=target.session_id,
                            scope=target.scope,
                            event_type="swipe_switched",
                            target_id=chosen.node_id,
                            payload={
                                "swipe_group_id": chosen.swipe_group_id,
                                "from_node_id": target.node_id,
                                "to_node_id": chosen.node_id,
                                "swipe_index": chosen.swipe_index,
                                "restored_from_version": target_ver,
                            },
                            created_at=now_iso,
                        ),
                    )
                tree = await self._build_tree_payload(
                    companion_id, target.session_id, target.scope
                )
                return {
                    "action": "switch",
                    "node": chosen.model_dump(),
                    "restored_from_version": target_ver,
                    "state": restored_state.model_dump(),
                    "tree": tree,
                }

            if action != "regenerate":
                raise ValueError(f"Unsupported swipe action: {action!r}")
            if target.scope == "character" and mode != InteractionMode.CHAT:
                raise ValueError("RP and writing require a workspace branch.")
            if target.role != "assistant" or target.parent_node_id is None:
                raise ValueError(
                    "Only assistant reply nodes with a user parent can be regenerated."
                )

            parent_user = await asyncio.to_thread(
                store.get_conversation_node, target.parent_node_id
            )
            if parent_user is None:
                raise KeyError(f"Parent user node '{target.parent_node_id}' not found.")

            # Roll back state to the exact pre-turn state version bound to parent_user
            if parent_user.state_version is not None:
                await self.state_manager.rollback(
                    companion_id, parent_user.state_version, scope=target.scope
                )

            ancestors = await asyncio.to_thread(store.get_path_to_node, parent_user.node_id)
            history_before_user = await self._branch_history(
                companion_id, target.session_id, target.scope, ancestors[:-1]
            )

            t0 = time.perf_counter()
            now = self.clock.now(companion_id)
            now_iso = now.isoformat(timespec="seconds")
            tid = f"turn_{uuid.uuid4().hex[:12]}"
            turn = CoalescedTurn(
                turn_id=tid,
                companion_id=companion_id,
                session_id=target.session_id,
                scope=target.scope,
                mode=mode,
                merged_content=parent_user.content,
                raw_msg_ids=[tid],
                current_time=now,
                elapsed_since_last_sec=0.0,
            )
            ctx = await self.pipeline.process_turn(
                turn,
                state_proposal=state_proposal,
                recent_messages_override=history_before_user,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            post_ver = (
                ctx.state_commit_result.new_version
                if ctx.state_commit_result is not None
                else await self.state_manager.ensure_snapshot(companion_id, reason="swipe_snapshot")
            )

            next_idx = await asyncio.to_thread(store.next_swipe_index, target.swipe_group_id)
            new_node = ConversationNode(
                node_id=f"node_asst_{uuid.uuid4().hex[:10]}",
                parent_node_id=parent_user.node_id,
                session_id=target.session_id,
                scope=target.scope,
                role="assistant",
                content=ctx.raw_assistant_text,
                swipe_group_id=target.swipe_group_id,
                swipe_index=next_idx,
                is_active=True,
                state_version=post_ver,
                turn_id=tid,
                created_at=now_iso,
            )
            await self._persist_tree_node(companion_id, new_node, deactivate_siblings=True)
            ctx.metadata["tree"] = {
                "user_node_id": parent_user.node_id,
                "assistant_node_id": new_node.node_id,
                "swipe_group_id": new_node.swipe_group_id,
                "swipe_index": new_node.swipe_index,
                "state_version": post_ver,
            }
            trace = self._build_trace(ctx, latency_ms=latency_ms)
            self._save_trace(companion_id, tid, trace)
            cur_state = await self.state_manager.get_current(companion_id)
            tree = await self._build_tree_payload(companion_id, target.session_id, target.scope)
            return {
                "action": "regenerate",
                "node": self._serialize_tree_node(companion_id, new_node),
                "reply": ctx.raw_assistant_text,
                "display_reply": ctx.display_assistant_text or ctx.raw_assistant_text,
                "quick_actions": ctx.quick_actions,
                "bubbles": [b.model_dump() for b in ctx.output_bubbles],
                "state": cur_state.model_dump(),
                "tree": tree,
                "trace_summary": {
                    "turn_id": trace["turn_id"],
                    "latency_ms": trace["latency_ms"],
                    "llm_usage": trace["llm_usage"],
                },
            }

    async def edit_node(
        self,
        companion_id: str,
        node_id: str,
        new_content: str,
        *,
        mode: InteractionMode | None = None,
        regenerate: bool = True,
        state_proposal: StateChangeProposal | None = None,
    ) -> dict[str, Any]:
        """Edit any floor by creating an Append-Only sibling branch (preserving old branch)."""
        cleaned = new_content.strip()
        if not cleaned:
            raise ValueError("Edited message content cannot be empty.")

        store = self.memory.get_store(companion_id)
        orig = await asyncio.to_thread(store.get_conversation_node, node_id)
        if orig is None:
            raise KeyError(f"Conversation node '{node_id}' not found.")

        if mode is None:
            mode = InteractionMode.CHAT if orig.scope == "character" else InteractionMode.RP
        if orig.scope == "character" and mode != InteractionMode.CHAT:
            raise ValueError("RP and writing require a workspace branch.")
        lock_key = f"{companion_id}:{orig.session_id}"
        async with self._get_session_lock(lock_key), self._track_turn(companion_id):
            now = self.clock.now(companion_id)
            now_iso = now.isoformat(timespec="seconds")
            next_idx = await asyncio.to_thread(store.next_swipe_index, orig.swipe_group_id)

            if orig.role == "user":
                parent_state_ver: int | None = None
                if orig.parent_node_id is not None:
                    parent_node = await asyncio.to_thread(
                        store.get_conversation_node, orig.parent_node_id
                    )
                    if parent_node is not None:
                        parent_state_ver = parent_node.state_version
                if parent_state_ver is None:
                    parent_state_ver = orig.state_version
                if parent_state_ver is not None:
                    await self.state_manager.rollback(
                        companion_id, parent_state_ver, scope=orig.scope
                    )
                pre_ver = await self.state_manager.ensure_snapshot(
                    companion_id, reason="edit_user_pre_snapshot"
                )

                edited_user = ConversationNode(
                    node_id=f"node_user_{uuid.uuid4().hex[:10]}",
                    parent_node_id=orig.parent_node_id,
                    session_id=orig.session_id,
                    scope=orig.scope,
                    role="user",
                    content=cleaned,
                    swipe_group_id=orig.swipe_group_id,
                    swipe_index=next_idx,
                    is_active=True,
                    state_version=pre_ver,
                    turn_id=None,
                    created_at=now_iso,
                )
                await self._persist_tree_node(
                    companion_id, edited_user, deactivate_siblings=True
                )

                assistant_node: ConversationNode | None = None
                trace_summary: dict[str, Any] | None = None
                if regenerate:
                    ancestors = (
                        await asyncio.to_thread(store.get_path_to_node, orig.parent_node_id)
                        if orig.parent_node_id is not None
                        else []
                    )
                    history_before = await self._branch_history(
                        companion_id, orig.session_id, orig.scope, ancestors
                    )
                    t0 = time.perf_counter()
                    tid = f"turn_{uuid.uuid4().hex[:12]}"
                    turn = CoalescedTurn(
                        turn_id=tid,
                        companion_id=companion_id,
                        session_id=orig.session_id,
                        scope=orig.scope,
                        mode=mode,
                        merged_content=cleaned,
                        raw_msg_ids=[tid],
                        current_time=now,
                        elapsed_since_last_sec=0.0,
                    )
                    ctx = await self.pipeline.process_turn(
                        turn,
                        state_proposal=state_proposal,
                        recent_messages_override=history_before,
                    )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    post_ver = (
                        ctx.state_commit_result.new_version
                        if ctx.state_commit_result is not None
                        else pre_ver
                    )
                    asst_id = f"node_asst_{uuid.uuid4().hex[:10]}"
                    assistant_node = ConversationNode(
                        node_id=asst_id,
                        parent_node_id=edited_user.node_id,
                        session_id=orig.session_id,
                        scope=orig.scope,
                        role="assistant",
                        content=ctx.raw_assistant_text,
                        swipe_group_id=f"sg_{asst_id}",
                        swipe_index=0,
                        is_active=True,
                        state_version=post_ver,
                        turn_id=tid,
                        created_at=now_iso,
                    )
                    await self._persist_tree_node(
                        companion_id, assistant_node, deactivate_siblings=True
                    )
                    ctx.metadata["tree"] = {
                        "user_node_id": edited_user.node_id,
                        "assistant_node_id": assistant_node.node_id,
                        "swipe_group_id": assistant_node.swipe_group_id,
                        "swipe_index": 0,
                        "state_version": post_ver,
                    }
                    trace = self._build_trace(ctx, latency_ms=latency_ms)
                    self._save_trace(companion_id, tid, trace)
                    trace_summary = {
                        "turn_id": trace["turn_id"],
                        "latency_ms": trace["latency_ms"],
                        "llm_usage": trace["llm_usage"],
                    }

                cur_state = await self.state_manager.get_current(companion_id)
                tree = await self._build_tree_payload(companion_id, orig.session_id, orig.scope)
                return {
                    "edited_node": edited_user.model_dump(),
                    "assistant_node": assistant_node.model_dump() if assistant_node else None,
                    "state": cur_state.model_dump(),
                    "tree": tree,
                    "trace_summary": trace_summary,
                }

            # Assistant or system node edit -> create sibling swipe preserving original
            edited_node = ConversationNode(
                node_id=f"node_{orig.role}_{uuid.uuid4().hex[:10]}",
                parent_node_id=orig.parent_node_id,
                session_id=orig.session_id,
                scope=orig.scope,
                role=orig.role,
                content=cleaned,
                swipe_group_id=orig.swipe_group_id,
                swipe_index=next_idx,
                is_active=True,
                state_version=orig.state_version,
                turn_id=orig.turn_id,
                created_at=now_iso,
            )
            await self._persist_tree_node(companion_id, edited_node, deactivate_siblings=True)
            cur_state = await self.state_manager.get_current(companion_id)
            if orig.state_version is not None and cur_state.version != orig.state_version:
                cur_state = await self.state_manager.rollback(
                    companion_id, orig.state_version, scope=orig.scope
                )
            tree = await self._build_tree_payload(companion_id, orig.session_id, orig.scope)
            return {
                "edited_node": edited_node.model_dump(),
                "assistant_node": None,
                "state": cur_state.model_dump(),
                "tree": tree,
                "trace_summary": None,
            }

    async def _branch_history(
        self,
        companion_id: str,
        session_id: str,
        scope: str,
        path: list[ConversationNode],
    ) -> list[ChatMessage]:
        limit = self.config.memory.recent_window_turns * 2
        recent = [
            ChatMessage(role=n.role, content=n.content, turn_id=n.turn_id) for n in path[-limit:]
        ]
        if len(recent) < limit:
            store = self.memory.get_store(companion_id)
            legacy = await asyncio.to_thread(
                store.get_legacy_window, session_id, scope, limit - len(recent)
            )
            recent = legacy + recent

        if self.config.features.character_lorebook:
            last_turn = next(
                (n.turn_id for n in reversed(path) if n.role == "assistant" and n.turn_id), None
            )
            trace = self.get_trace(companion_id, last_turn) if last_turn else None
            diagnostics = (trace or {}).get("metadata", {}).get("lore_diagnostics", {})
            scheduler = diagnostics.get("scheduler")
            self.character.lorebook.restore_session(
                companion_id, f"{session_id}:{scope}", scheduler
            )
        return recent

    async def run_turn(
        self,
        *,
        companion_id: str,
        session_id: str,
        content: str,
        mode: InteractionMode = InteractionMode.CHAT,
        workspace_id: str | None = None,
        raw_msg_ids: list[str] | None = None,
        turn_id: str | None = None,
        state_proposal: StateChangeProposal | None = None,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        on_tool_event: ToolEventCallback | None = None,
        on_text_delta: TextDeltaCallback | None = None,
    ) -> tuple[TurnContext, dict[str, Any]]:
        """Execute a serialized companion turn, update Conversation Tree, and save X-Ray trace."""
        lock_key = f"{companion_id}:{session_id}"
        async with self._get_session_lock(lock_key), self._track_turn(companion_id):
            t0 = time.perf_counter()
            now = self.clock.now(companion_id)
            now_iso = now.isoformat(timespec="seconds")
            prev_iso = self._last_turn_time.get(lock_key)
            if prev_iso is None:
                cur_state = await self.state_manager.get_current(companion_id)
                prev_iso = cur_state.last_interaction_at
            elapsed = self.clock.elapsed_seconds(prev_iso, now)

            scope = conversation_scope(workspace_id, mode)
            store = self.memory.get_store(companion_id)
            active_path = await asyncio.to_thread(store.get_active_path, session_id, scope)
            recent_override = await self._branch_history(
                companion_id, session_id, scope, active_path
            )

            pre_state_version = await self.state_manager.ensure_snapshot(
                companion_id, reason="turn_pre_snapshot"
            )

            tid = turn_id or f"turn_{uuid.uuid4().hex[:12]}"
            turn = CoalescedTurn(
                turn_id=tid,
                companion_id=companion_id,
                session_id=session_id,
                scope=scope,
                mode=mode,
                merged_content=content,
                raw_msg_ids=list(raw_msg_ids or [tid]),
                current_time=now,
                elapsed_since_last_sec=elapsed,
            )

            ctx = await self.pipeline.process_turn(
                turn,
                state_proposal=state_proposal,
                confirm_cb=confirm_cb,
                on_tool_event=on_tool_event,
                on_text_delta=on_text_delta,
                recent_messages_override=recent_override,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._last_turn_time[lock_key] = now_iso

            post_state_version = (
                ctx.state_commit_result.new_version
                if ctx.state_commit_result is not None
                else pre_state_version
            )

            # Append user -> assistant pair to the Conversation Tree (DAG)
            parent_leaf_id = active_path[-1].node_id if active_path else None
            user_node_id = f"node_user_{uuid.uuid4().hex[:10]}"
            user_node = ConversationNode(
                node_id=user_node_id,
                parent_node_id=parent_leaf_id,
                session_id=session_id,
                scope=scope,
                role="user",
                content=content,
                swipe_group_id=f"sg_{user_node_id}",
                swipe_index=0,
                is_active=True,
                state_version=pre_state_version,
                turn_id=tid,
                created_at=now_iso,
            )
            await self._persist_tree_node(companion_id, user_node, deactivate_siblings=True)

            asst_node_id = f"node_asst_{uuid.uuid4().hex[:10]}"
            asst_node = ConversationNode(
                node_id=asst_node_id,
                parent_node_id=user_node_id,
                session_id=session_id,
                scope=scope,
                role="assistant",
                content=ctx.raw_assistant_text,
                swipe_group_id=f"sg_{asst_node_id}",
                swipe_index=0,
                is_active=True,
                state_version=post_state_version,
                turn_id=tid,
                created_at=now_iso,
            )
            await self._persist_tree_node(companion_id, asst_node, deactivate_siblings=True)

            ctx.metadata["tree"] = {
                "user_node_id": user_node_id,
                "assistant_node_id": asst_node_id,
                "swipe_group_id": asst_node.swipe_group_id,
                "swipe_index": 0,
                "state_version": post_state_version,
            }

            trace = self._build_trace(ctx, latency_ms=latency_ms)
            self._save_trace(companion_id, tid, trace)
            return ctx, trace

    def _build_trace(self, ctx: TurnContext, *, latency_ms: float) -> dict[str, Any]:
        bundle = ctx.context_bundle
        return {
            "turn_id": ctx.turn.turn_id,
            "companion_id": ctx.turn.companion_id,
            "session_id": ctx.turn.session_id,
            "scope": ctx.turn.scope,
            "mode": ctx.turn.mode.value,
            "timestamp": ctx.turn.current_time.isoformat(timespec="seconds"),
            "elapsed_since_last_sec": ctx.turn.elapsed_since_last_sec,
            "latency_ms": latency_ms,
            "crisis_triggered": ctx.crisis_triggered,
            "active_preset_id": bundle.active_preset_id if bundle else None,
            "depth_injections_count": len(bundle.depth_injections) if bundle else 0,
            "depth_injections": (
                [d.model_dump() for d in bundle.depth_injections] if bundle else []
            ),
            "display_assistant_text": ctx.display_assistant_text,
            "quick_actions": list(ctx.quick_actions),
            "llm_usage": ctx.llm_usage,
            "token_report": bundle.token_report.model_dump() if bundle else None,
            "segments": (
                {
                    "static_prefix_len": len(bundle.static_prefix),
                    "semi_static_hot_len": len(bundle.semi_static_hot),
                    "dynamic_inject_len": len(bundle.dynamic_inject),
                    "recent_window_count": len(bundle.recent_window),
                    "static_prefix": bundle.static_prefix,
                    "semi_static_hot": bundle.semi_static_hot,
                    "dynamic_inject": bundle.dynamic_inject,
                }
                if bundle
                else None
            ),
            "prefix_digests": (
                [d.model_dump() for d in bundle.prefix_digests] if bundle else []
            ),
            "prefix_diff": ctx.metadata.get("prefix_diff"),
            "tree": ctx.metadata.get("tree"),
            "recalled_memories": [r.model_dump() for r in ctx.recalled_memories],
            "triggered_lore": [e.model_dump() for e in ctx.triggered_lore],
            "tool_results": [t.model_dump() for t in ctx.tool_results],
            "bubbles": [b.model_dump() for b in ctx.output_bubbles],
            "commit_receipt": ctx.commit_receipt.model_dump() if ctx.commit_receipt else None,
            "state_commit": (
                ctx.state_commit_result.model_dump() if ctx.state_commit_result else None
            ),
            "hook_trace": list(ctx.hook_trace),
            "metadata": dict(ctx.metadata),
        }

    def _save_trace(self, companion_id: str, turn_id: str, trace: dict[str, Any]) -> None:
        self._traces[(companion_id, turn_id)] = trace
        # Persist locally under companion's memory/traces.jsonl (stripped on export!)
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(trace, ensure_ascii=False) + "\n")

    def get_trace(self, companion_id: str, turn_id: str) -> dict[str, Any] | None:
        cached = self._traces.get((companion_id, turn_id))
        if cached is not None:
            return cached
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        if not trace_path.exists():
            return None
        for raw in reversed(trace_path.read_text(encoding="utf-8").splitlines()):
            line = raw.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("turn_id") == turn_id:
                self._traces[(companion_id, turn_id)] = parsed
                return parsed
        return None

    def list_traces(self, companion_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return newest-first lightweight trace summaries for the Context X-Ray sidebar."""
        trace_path = self.bundle.resolve_companion_file(companion_id, "memory", "traces.jsonl")
        summaries: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        if trace_path.exists():
            lines = trace_path.read_text(encoding="utf-8").splitlines()
            for raw in reversed(lines):
                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                tid = str(parsed.get("turn_id") or "")
                if not tid or tid in seen_ids:
                    continue
                seen_ids.add(tid)
                receipt = parsed.get("commit_receipt") or {}
                summaries.append(
                    {
                        "turn_id": tid,
                        "timestamp": parsed.get("timestamp"),
                        "mode": parsed.get("mode"),
                        "scope": parsed.get("scope"),
                        "latency_ms": parsed.get("latency_ms"),
                        "crisis_triggered": bool(parsed.get("crisis_triggered", False)),
                        "llm_usage": parsed.get("llm_usage") or {},
                        "recalled_count": len(parsed.get("recalled_memories") or []),
                        "committed_count": len(receipt.get("committed_memory_ids") or []),
                        "conflict_count": len(receipt.get("conflict_memory_ids") or []),
                        "anti_junk_blocked": bool(receipt.get("anti_junk_blocked", False)),
                    }
                )
                if len(summaries) >= limit:
                    break
        return summaries

    def set_time_travel(
        self,
        companion_id: str,
        *,
        offset_seconds: float | None = None,
        fixed_time: datetime | None = None,
        reset: bool = False,
    ) -> str:
        if reset:
            self.clock.reset(session_key=companion_id)
        elif fixed_time is not None:
            self.clock.set_time(fixed_time, session_key=companion_id)
        elif offset_seconds is not None:
            self.clock.advance(offset_seconds, session_key=companion_id)
        self._dream_wakeup.set()
        return self.clock.now_iso(companion_id)

    async def shutdown(self) -> None:
        self._stopping = True
        self._dream_wakeup.set()
        if self._dream_task is not None:
            await self._dream_task
            self._dream_task = None
        if isinstance(self.mcp_bridge, StandardMCPBridge):
            await self.mcp_bridge.close()
