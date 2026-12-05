"""Local three-tier MemoryBackend implementation coordinating Soul Bundle, SQLite, and Anti-Junk."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.types import (
    CommitReceipt,
    DreamReport,
    FlushReport,
    HotMemorySnapshot,
    MemoryEdgeRecord,
    MemoryItemRecord,
    RawMessage,
    RebuildReport,
    RecalledMemory,
    TurnCommitPayload,
)
from companion_core.memory.anti_junk import AntiJunkGate
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.sqlite_store import SQLiteMemoryStore
from companion_core.memory.tokenizer import ChineseTokenizer


class LocalMemoryEngine:
    """Default zero-ops local-first implementation of the MemoryBackend protocol."""

    def __init__(
        self,
        config: AppConfig,
        bundle_manager: SoulBundleManager | None = None,
        clock: VirtualClock | None = None,
        anti_junk: AntiJunkGate | None = None,
    ) -> None:
        self.config = config
        self.bundle = bundle_manager or SoulBundleManager(
            config.data_dir,
            config.global_dir,
            memory_md_max_lines=config.memory.memory_md_max_lines,
            global_memory_shared=config.features.global_memory_shared,
        )
        self.clock = clock or VirtualClock(config.timezone)
        self.anti_junk = anti_junk or AntiJunkGate(config.anti_junk)
        self._stores: dict[str, SQLiteMemoryStore] = {}
        self._tokenizers: dict[str, ChineseTokenizer] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, companion_id: str) -> asyncio.Lock:
        lock = self._locks.get(companion_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[companion_id] = lock
        return lock

    def get_tokenizer(self, companion_id: str) -> ChineseTokenizer:
        tok = self._tokenizers.get(companion_id)
        if tok is None:
            terms = self.bundle.extract_custom_terms(companion_id)
            tok = ChineseTokenizer(custom_terms=terms)
            self._tokenizers[companion_id] = tok
        return tok

    def register_custom_terms(self, companion_id: str, terms: list[str]) -> None:
        """Dynamically add nicknames, character names, or exclusive memes to Jieba."""
        tok = self.get_tokenizer(companion_id)
        tok.add_terms(terms)

    def get_store(self, companion_id: str) -> SQLiteMemoryStore:
        store = self._stores.get(companion_id)
        db_path = self.bundle.index_db_path(companion_id)
        if store is None or not db_path.exists():
            tok = self.get_tokenizer(companion_id)
            store = SQLiteMemoryStore(
                db_path,
                tok,
                enable_vec=self.config.models.embedding.enabled,
                embedding_dim=self.config.models.embedding.dimensions,
            )
            self._stores[companion_id] = store
        return store

    async def load_hot(self, companion_id: str, scope: str = "character") -> HotMemorySnapshot:
        """Load disk-backed compression-immune hot memory snapshot."""
        return await asyncio.to_thread(self.bundle.load_hot_snapshot, companion_id, scope)

    async def retrieve_cold(
        self,
        companion_id: str,
        query: str,
        scope: str = "character",
        top_k: int = 6,
        hop_depth: int = 1,
        *,
        query_embedding: list[float] | None = None,
    ) -> list[RecalledMemory]:
        """Run hybrid FTS5(Jieba) + optional Vec + 1~2 hop edge retrieval within `scope`."""
        store = self.get_store(companion_id)
        now = self.clock.now(companion_id)
        return await asyncio.to_thread(
            store.retrieve_hybrid,
            query,
            scope=scope,
            now=now,
            top_k=top_k,
            hop_depth=hop_depth,
            query_embedding=query_embedding,
        )

    async def lookup_raw_turns(
        self, companion_id: str, turn_ids: list[str]
    ) -> list[RawMessage]:
        store = self.get_store(companion_id)
        return await asyncio.to_thread(store.lookup_raw_turns, turn_ids)

    async def get_recent_messages(
        self,
        companion_id: str,
        scope: str = "character",
        session_id: str | None = None,
        limit: int = 24,
    ) -> list[RawMessage]:
        store = self.get_store(companion_id)
        return await asyncio.to_thread(store.get_recent_raw_messages, scope, session_id, limit)

    async def list_memories(
        self,
        companion_id: str,
        *,
        scope: str | None = None,
        status: str | None = None,
        active_only: bool = False,
    ) -> list[MemoryItemRecord]:
        store = self.get_store(companion_id)
        return await asyncio.to_thread(
            store.list_memories, scope=scope, status=status, active_only=active_only
        )

    async def add_memory_edge(
        self,
        companion_id: str,
        src_memory_id: str,
        dst_memory_id: str,
        relation_type: str,
        *,
        weight: float = 1.0,
    ) -> MemoryEdgeRecord:
        """Create and archive a lightweight relation edge for 1~2 hop associative recall."""
        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            edge = MemoryEdgeRecord(
                id=f"edge_{uuid.uuid4().hex[:12]}",
                src_memory_id=src_memory_id,
                dst_memory_id=dst_memory_id,
                relation_type=relation_type,  # type: ignore[arg-type]
                weight=weight,
                created_at=self.clock.now_iso(companion_id),
            )
            await asyncio.to_thread(store.insert_edge, edge)
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "memory_edges",
                edge.model_dump(),
            )
            return edge

    async def commit_turn(
        self, companion_id: str, record: TurnCommitPayload
    ) -> CommitReceipt:
        """Commit raw messages, apply Anti-Junk Gate, store bi-temporal memories & edges."""
        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            tokenizer = self.get_tokenizer(companion_id)

            # 1. Always persist immutable Append-Only raw_messages
            user_raw = RawMessage(
                turn_id=f"{record.turn_id}:user",
                session_id=record.session_id,
                scope=record.scope,
                role="user",
                content=record.user_content,
                created_at=record.created_at,
            )
            assistant_raw = RawMessage(
                turn_id=f"{record.turn_id}:assistant",
                session_id=record.session_id,
                scope=record.scope,
                role="assistant",
                content=record.assistant_content,
                tool_calls_json=record.tool_calls_json,
                created_at=record.created_at,
            )

            recent_before = await asyncio.to_thread(
                store.get_recent_raw_messages, record.scope, record.session_id, 4
            )
            prev_assistant = next(
                (m.content for m in reversed(recent_before) if m.role == "assistant"),
                None,
            )

            for raw_msg in (user_raw, assistant_raw):
                await asyncio.to_thread(store.insert_raw_message, raw_msg)
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "raw_messages",
                    raw_msg.model_dump(),
                )

            # 2. Evaluate Anti-Junk Gate at turn level (unless explicitly skipped)
            if not record.skip_anti_junk and not record.candidates:
                turn_decision = self.anti_junk.evaluate_turn(
                    record.user_content,
                    previous_assistant_content=prev_assistant,
                )
                if not turn_decision.allowed:
                    return CommitReceipt(
                        turn_id=record.turn_id,
                        raw_saved=True,
                        anti_junk_blocked=True,
                        anti_junk_reason=turn_decision.reason,
                    )

            existing_active = await asyncio.to_thread(
                store.list_memories, scope=record.scope, active_only=True
            )

            committed_ids: list[str] = []
            superseded_ids: list[str] = []
            edge_ids: list[str] = []
            blocked_all = bool(record.candidates)
            last_block_reason: str | None = None

            for cand in record.candidates:
                if not record.skip_anti_junk:
                    cand_decision = self.anti_junk.evaluate_candidate(
                        cand.content,
                        existing_active,
                        previous_assistant_content=prev_assistant,
                    )
                    if not cand_decision.allowed:
                        last_block_reason = cand_decision.reason
                        continue

                blocked_all = False
                mem_id = f"mem_{uuid.uuid4().hex[:12]}"
                segmented = tokenizer.segment_for_index(
                    f"{cand.content} {cand.persona_note or ''}".strip()
                )
                item = MemoryItemRecord(
                    id=mem_id,
                    scope=record.scope,
                    category=cand.category,
                    content=cand.content,
                    persona_note=cand.persona_note,
                    segmented_text=segmented,
                    clarity_level="detail",
                    confidence=cand.confidence,
                    emotional_salience=cand.emotional_salience,
                    status="active",
                    source_turn_ids=[record.turn_id],
                    event_time=cand.event_time,
                    recorded_at=record.created_at,
                )
                await asyncio.to_thread(store.insert_memory_item, item)
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "memory_items",
                    {"op": "upsert", "item": item.model_dump()},
                )
                existing_active.append(item)
                committed_ids.append(mem_id)

                # Bi-temporal superseding (Append-Only invalidation of replaced memory)
                if cand.supersedes_memory_id:
                    replaced = await asyncio.to_thread(
                        store.invalidate_memory_item,
                        cand.supersedes_memory_id,
                        status="superseded",
                        valid_until=record.created_at,
                        superseded_by=mem_id,
                    )
                    if replaced:
                        superseded_ids.append(cand.supersedes_memory_id)
                        await asyncio.to_thread(
                            self.bundle.append_archive_record,
                            companion_id,
                            "memory_items",
                            {
                                "op": "invalidate",
                                "memory_id": cand.supersedes_memory_id,
                                "status": "superseded",
                                "valid_until": record.created_at,
                                "superseded_by": mem_id,
                            },
                        )

                # Create requested relation edges
                for target_id, rel_type in cand.related_memory_ids:
                    edge = MemoryEdgeRecord(
                        id=f"edge_{uuid.uuid4().hex[:12]}",
                        src_memory_id=mem_id,
                        dst_memory_id=target_id,
                        relation_type=rel_type,
                        weight=1.0,
                        created_at=record.created_at,
                    )
                    await asyncio.to_thread(store.insert_edge, edge)
                    await asyncio.to_thread(
                        self.bundle.append_archive_record,
                        companion_id,
                        "memory_edges",
                        edge.model_dump(),
                    )
                    edge_ids.append(edge.id)

            return CommitReceipt(
                turn_id=record.turn_id,
                raw_saved=True,
                anti_junk_blocked=bool(record.candidates) and blocked_all,
                anti_junk_reason=last_block_reason if blocked_all else None,
                committed_memory_ids=committed_ids,
                superseded_memory_ids=superseded_ids,
                edge_ids=edge_ids,
            )

    async def retract(self, companion_id: str, memory_id: str, reason: str) -> bool:
        """Append-Only retract a memory item so it never reappears in retrieval (G3)."""
        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            now_iso = self.clock.now_iso(companion_id)
            ok = await asyncio.to_thread(
                store.invalidate_memory_item,
                memory_id,
                status="retracted",
                valid_until=now_iso,
            )
            if ok:
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "memory_items",
                    {
                        "op": "invalidate",
                        "memory_id": memory_id,
                        "status": "retracted",
                        "valid_until": now_iso,
                        "reason": reason,
                    },
                )
            return ok

    async def pre_compaction_flush(
        self, companion_id: str, messages: list[RawMessage]
    ) -> FlushReport:
        """Phase 0 scheduling stub (full LLM-assisted flush implemented in Phase 1)."""
        run_id = f"flush_{uuid.uuid4().hex[:10]}"
        now_iso = self.clock.now_iso(companion_id)
        report = FlushReport(
            run_id=run_id,
            flushed_items=0,
            status="stub",
            notes=f"Phase 0 stub recorded {len(messages)} window messages for future flush.",
        )
        store = self.get_store(companion_id)
        await asyncio.to_thread(
            store.record_maintenance_run,
            run_id=run_id,
            run_type="pre_compaction_flush",
            summary=report.model_dump(),
            created_at=now_iso,
        )
        return report

    async def run_auto_dream(self, companion_id: str, trigger: str) -> DreamReport:
        """Phase 0 scheduling stub (full 4-step Auto Dream consolidation implemented in Phase 1)."""
        run_id = f"dream_{uuid.uuid4().hex[:10]}"
        now_iso = self.clock.now_iso(companion_id)
        memory_md = await asyncio.to_thread(self.bundle.read_memory_md, companion_id)
        report = DreamReport(
            run_id=run_id,
            trigger=trigger,
            memory_md_lines=len(memory_md.splitlines()),
            status="stub",
            notes="Phase 0 stub; full 4-step Auto Dream implemented in Phase 1.",
        )
        store = self.get_store(companion_id)
        await asyncio.to_thread(
            store.record_maintenance_run,
            run_id=run_id,
            run_type="auto_dream",
            summary=report.model_dump(),
            created_at=now_iso,
        )
        return report

    async def rebuild_index(self, companion_id: str) -> RebuildReport:
        """Full SQLite rebuild from Portable Soul Bundle Markdown + Append-Only archives (G6)."""
        async with self._get_lock(companion_id):
            db_path = self.bundle.index_db_path(companion_id)

            # Drop stale cache and remove existing SQLite + WAL/SHM sidecars cleanly
            self._stores.pop(companion_id, None)
            for suffix in ("", "-wal", "-shm"):
                sidecar = db_path.parent / f"{db_path.name}{suffix}"
                if sidecar.exists():
                    sidecar.unlink()

            # Rebuild tokenizer custom dictionary from Markdown truth sources
            terms = await asyncio.to_thread(self.bundle.extract_custom_terms, companion_id)
            existing_tok = self._tokenizers.get(companion_id)
            if existing_tok is not None:
                terms = sorted(set(terms) | existing_tok.custom_terms)
            tokenizer = ChineseTokenizer(custom_terms=terms)
            self._tokenizers[companion_id] = tokenizer

            store = SQLiteMemoryStore(
                db_path,
                tokenizer,
                enable_vec=self.config.models.embedding.enabled,
                embedding_dim=self.config.models.embedding.dimensions,
            )
            self._stores[companion_id] = store

            # 1. Replay raw_messages archive
            raw_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "raw_messages"
            )
            for rec in raw_records:
                await asyncio.to_thread(store.insert_raw_message, RawMessage.model_validate(rec))

            # 2. Replay memory_items append-only event log (preserving retractions & supersedes)
            mem_events = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "memory_items"
            )
            reconstructed: dict[str, dict[str, Any]] = {}
            for ev in mem_events:
                op = ev.get("op")
                if op == "upsert" and "item" in ev:
                    item_dict = dict(ev["item"])
                    reconstructed[item_dict["id"]] = item_dict
                elif op == "invalidate":
                    mid = ev.get("memory_id")
                    if mid in reconstructed:
                        reconstructed[mid]["status"] = ev.get("status", "retracted")
                        reconstructed[mid]["valid_until"] = ev.get("valid_until")
                        if ev.get("superseded_by"):
                            reconstructed[mid]["superseded_by"] = ev["superseded_by"]

            indexed_contents: set[str] = set()
            for item_dict in reconstructed.values():
                item = MemoryItemRecord.model_validate(item_dict)
                # Always re-segment with current custom dictionary
                item.segmented_text = tokenizer.segment_for_index(
                    f"{item.content} {item.persona_note or ''}".strip()
                )
                await asyncio.to_thread(store.insert_memory_item, item)
                if item.status == "active" and item.valid_until is None:
                    indexed_contents.add(item.content.strip())

            # 3. Replay memory_edges archive
            edge_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "memory_edges"
            )
            for rec in edge_records:
                await asyncio.to_thread(store.insert_edge, MemoryEdgeRecord.model_validate(rec))

            # 4. Replay state_snapshots archive (preserving version numbers for rollback)
            state_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "state_snapshots"
            )
            for rec in state_records:
                await asyncio.to_thread(
                    store.insert_state_snapshot,
                    state_json=rec["state_json"],
                    trigger_turn_id=rec.get("trigger_turn_id"),
                    reason=rec.get("reason", "rebuilt"),
                    created_at=rec["created_at"],
                    explicit_version=int(rec["version"]),
                )

            # 5. Index manually added bullet lines in MEMORY.md if not already present
            md_bullets = await asyncio.to_thread(self.bundle.parse_memory_md_bullets, companion_id)
            now_iso = self.clock.now_iso(companion_id)
            md_indexed = 0
            for bullet in md_bullets:
                if bullet.strip() in indexed_contents:
                    continue
                stable_id = "md_" + hashlib.sha1(bullet.encode("utf-8")).hexdigest()[:12]
                md_item = MemoryItemRecord(
                    id=stable_id,
                    scope="character",
                    category="fact",
                    content=bullet,
                    segmented_text=tokenizer.segment_for_index(bullet),
                    clarity_level="summary",
                    confidence=0.95,
                    emotional_salience=0.7,
                    status="active",
                    source_turn_ids=["memory_md"],
                    recorded_at=now_iso,
                )
                await asyncio.to_thread(store.insert_memory_item, md_item)
                md_indexed += 1

            run_id = f"rebuild_{uuid.uuid4().hex[:10]}"
            report = RebuildReport(
                run_id=run_id,
                raw_messages_restored=len(raw_records),
                memory_items_restored=len(reconstructed),
                memory_edges_restored=len(edge_records),
                state_snapshots_restored=len(state_records),
                markdown_facts_indexed=md_indexed,
                vec_enabled=store.vec_enabled,
            )
            await asyncio.to_thread(
                store.record_maintenance_run,
                run_id=run_id,
                run_type="manual_rebuild",
                summary=report.model_dump(),
                created_at=now_iso,
            )
            return report
