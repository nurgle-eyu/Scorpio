"""Single Write Entry StateManager with session locks, snapshots, and rollback."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.mvu import (
    apply_var_patches,
    extract_initial_vars_from_schema,
    normalize_var_schema,
    validate_workspace_scope,
)
from companion_core.core.types import (
    CompanionState,
    StateChangeProposal,
    StateCommitResult,
)
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


class LocalStateManager:
    """Single formal write entry (Single Write Entry) for companion state."""

    MAX_POSITIVE_TRUST_DELTA_WITH_FRICTION = 0.08

    def __init__(
        self,
        config: AppConfig,
        memory_engine: LocalMemoryEngine,
        bundle_manager: SoulBundleManager | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self.config = config
        self.memory = memory_engine
        self.bundle = bundle_manager or memory_engine.bundle
        self.clock = clock or memory_engine.clock
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, companion_id: str) -> asyncio.Lock:
        lock = self._locks.get(companion_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[companion_id] = lock
        return lock

    def _read_state_sync(self, companion_id: str) -> CompanionState:
        state_path = self.bundle.state_file_path(companion_id)
        if state_path.exists():
            raw = state_path.read_text(encoding="utf-8").strip()
            if raw:
                return CompanionState.model_validate_json(raw)
        return CompanionState()

    async def get_current(self, companion_id: str) -> CompanionState:
        """Read current CompanionState snapshot."""
        return await asyncio.to_thread(self._read_state_sync, companion_id)

    async def list_versions(self, companion_id: str) -> list[dict[str, object]]:
        """List all persisted snapshot versions from SQLite."""
        store = self.memory.get_store(companion_id)
        return await asyncio.to_thread(store.list_state_snapshots)

    async def ensure_snapshot(
        self, companion_id: str, reason: str = "baseline_snapshot"
    ) -> int:
        """Ensure a persisted snapshot exists for the current state and return its version."""
        async with self._get_lock(companion_id):
            current = await asyncio.to_thread(self._read_state_sync, companion_id)
            store = self.memory.get_store(companion_id)
            if current.version > 0:
                existing = await asyncio.to_thread(store.get_state_snapshot, current.version)
                if existing is not None:
                    return current.version

            now_iso = self.clock.now_iso(companion_id)
            updated = current.model_copy(deep=True)
            updated.updated_at = updated.updated_at or now_iso
            provisional_json = updated.model_dump_json(indent=2)
            new_version = await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=provisional_json,
                trigger_turn_id=None,
                reason=reason,
                created_at=now_iso,
            )
            updated.version = new_version
            final_json = updated.model_dump_json(indent=2)
            await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=final_json,
                trigger_turn_id=None,
                reason=reason,
                created_at=now_iso,
                explicit_version=new_version,
            )
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "state_snapshots",
                {
                    "version": new_version,
                    "state_json": final_json,
                    "trigger_turn_id": None,
                    "reason": reason,
                    "created_at": now_iso,
                },
            )
            state_path = self.bundle.state_file_path(companion_id)
            await asyncio.to_thread(_atomic_write_text, state_path, final_json)
            return new_version

    async def propose_and_commit(
        self,
        companion_id: str,
        turn_id: str,
        proposal: StateChangeProposal,
    ) -> StateCommitResult:
        """Atomically validate, apply, snapshot, archive, and write state.json under lock."""
        async with self._get_lock(companion_id):
            current = await asyncio.to_thread(self._read_state_sync, companion_id)
            prev_version = current.version
            updated = current.model_copy(deep=True)
            friction_clamped = False
            notes: list[str] = []

            if proposal.mood is not None:
                updated.mood = proposal.mood
            if proposal.mood_intensity is not None:
                updated.mood_intensity = proposal.mood_intensity
            if proposal.mood_evidence is not None:
                updated.mood_evidence = proposal.mood_evidence

            # Promises management
            if proposal.resolve_promise_ids:
                resolve_set = set(proposal.resolve_promise_ids)
                for p in updated.active_promises:
                    if p.promise_id in resolve_set:
                        p.status = "fulfilled"
                updated.active_promises = [
                    p for p in updated.active_promises if p.status == "active"
                ]
            if proposal.add_promises:
                existing_ids = {p.promise_id for p in updated.active_promises}
                for p in proposal.add_promises:
                    if p.promise_id not in existing_ids:
                        updated.active_promises.append(p)
                        existing_ids.add(p.promise_id)

            # Conflicts management
            if proposal.resolve_conflict_ids:
                resolve_c = set(proposal.resolve_conflict_ids)
                for c in updated.open_conflicts:
                    if c.conflict_id in resolve_c:
                        c.status = "resolved"
                updated.open_conflicts = [
                    c for c in updated.open_conflicts if c.status != "resolved"
                ]
            if proposal.add_conflicts:
                existing_c = {c.conflict_id for c in updated.open_conflicts}
                for c in proposal.add_conflicts:
                    if c.conflict_id not in existing_c:
                        updated.open_conflicts.append(c)
                        existing_c.add(c.conflict_id)

            # Trust delta & relationship stage with optional asymmetric friction
            delta = proposal.trust_delta
            if self.config.features.relationship_friction and delta > 0:
                if updated.open_conflicts:
                    delta = min(delta, 0.02)
                    friction_clamped = True
                    notes.append("Positive trust clamped while open conflicts remain.")
                elif delta > self.MAX_POSITIVE_TRUST_DELTA_WITH_FRICTION:
                    delta = self.MAX_POSITIVE_TRUST_DELTA_WITH_FRICTION
                    friction_clamped = True
                    notes.append("Asymmetric relationship friction clamped rapid trust jump.")
            updated.trust_level = round(max(0.0, min(1.0, updated.trust_level + delta)), 4)

            if proposal.relationship_stage is not None:
                if (
                    self.config.features.relationship_friction
                    and updated.open_conflicts
                    and proposal.relationship_stage != updated.relationship_stage
                ):
                    friction_clamped = True
                    notes.append("Stage advancement blocked while open conflicts exist.")
                else:
                    updated.relationship_stage = proposal.relationship_stage

            # Dual-track MVU workspace_vars & var_schemas (strictly workspace-isolated, atomic)
            if proposal.var_schemas is not None:
                for raw_scope, raw_schema in proposal.var_schemas.items():
                    schema_key = (
                        "default"
                        if raw_scope == "default"
                        else validate_workspace_scope(raw_scope)
                    )
                    norm_schema = normalize_var_schema(raw_schema)
                    updated.var_schemas[schema_key] = norm_schema
                    if schema_key != "default":
                        ws_bucket = updated.workspace_vars.setdefault(schema_key, {})
                        for var_name, default_val in extract_initial_vars_from_schema(
                            norm_schema
                        ).items():
                            ws_bucket.setdefault(var_name, default_val)
                notes.append("Updated MVU var_schemas.")

            if proposal.var_patches:
                next_ws_vars, patch_notes = apply_var_patches(
                    updated.workspace_vars,
                    updated.var_schemas,
                    proposal.var_patches,
                )
                updated.workspace_vars = next_ws_vars
                notes.extend(patch_notes)

            now_iso = self.clock.now_iso(companion_id)
            if proposal.last_interaction_at is not None:
                updated.last_interaction_at = proposal.last_interaction_at
            updated.updated_at = now_iso

            store = self.memory.get_store(companion_id)
            # Determine next version via SQLite AUTOINCREMENT
            provisional_json = updated.model_dump_json(indent=2)
            new_version = await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=provisional_json,
                trigger_turn_id=turn_id,
                reason=proposal.reason,
                created_at=now_iso,
            )
            updated.version = new_version
            final_json = updated.model_dump_json(indent=2)

            # Update snapshot row with finalized version number inside JSON payload
            await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=final_json,
                trigger_turn_id=turn_id,
                reason=proposal.reason,
                created_at=now_iso,
                explicit_version=new_version,
            )

            # Mirror to Append-Only archive so G6 rebuild restores every version
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "state_snapshots",
                {
                    "version": new_version,
                    "state_json": final_json,
                    "trigger_turn_id": turn_id,
                    "reason": proposal.reason,
                    "created_at": now_iso,
                },
            )

            state_path = self.bundle.state_file_path(companion_id)
            await asyncio.to_thread(_atomic_write_text, state_path, final_json)

            return StateCommitResult(
                committed=True,
                previous_version=prev_version,
                new_version=new_version,
                state=updated,
                friction_clamped=friction_clamped,
                notes="; ".join(notes),
            )

    async def rollback(
        self, companion_id: str, version: int, *, scope: str | None = None
    ) -> CompanionState:
        """Roll back companion state to a historical snapshot version (Append-Only)."""
        async with self._get_lock(companion_id):
            store = self.memory.get_store(companion_id)
            snap = await asyncio.to_thread(store.get_state_snapshot, version)
            if snap is None:
                # Fallback to archive if SQLite was not yet rebuilt
                records = await asyncio.to_thread(
                    self.bundle.read_archive_records, companion_id, "state_snapshots"
                )
                snap = next((r for r in records if int(r["version"]) == version), None)
            if snap is None:
                raise KeyError(f"State snapshot version {version} not found for {companion_id!r}")

            raw_json = snap["state_json"]
            restored = CompanionState.model_validate(json.loads(raw_json))
            if scope is not None:
                current = await asyncio.to_thread(self._read_state_sync, companion_id)
                for historical, live in (
                    (restored.workspace_vars, current.workspace_vars),
                    (restored.var_schemas, current.var_schemas),
                ):
                    if scope in historical:
                        live[scope] = historical[scope]
                    else:
                        live.pop(scope, None)
                restored.workspace_vars = current.workspace_vars
                restored.var_schemas = current.var_schemas
            now_iso = self.clock.now_iso(companion_id)
            restored.updated_at = now_iso

            new_version = await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=restored.model_dump_json(indent=2),
                trigger_turn_id=None,
                reason=f"rollback_to_v{version}",
                created_at=now_iso,
            )
            restored.version = new_version
            final_json = restored.model_dump_json(indent=2)

            await asyncio.to_thread(
                store.insert_state_snapshot,
                state_json=final_json,
                trigger_turn_id=None,
                reason=f"rollback_to_v{version}",
                created_at=now_iso,
                explicit_version=new_version,
            )
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "state_snapshots",
                {
                    "version": new_version,
                    "state_json": final_json,
                    "trigger_turn_id": None,
                    "reason": f"rollback_to_v{version}",
                    "created_at": now_iso,
                },
            )
            state_path = self.bundle.state_file_path(companion_id)
            await asyncio.to_thread(_atomic_write_text, state_path, final_json)
            return restored
