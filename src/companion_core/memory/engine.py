"""Local three-tier MemoryBackend implementation coordinating Soul Bundle, SQLite, and Lifecycle."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.protocols import ModelRouter
from companion_core.core.types import (
    CommitReceipt,
    ConversationNode,
    DreamReport,
    FlushReport,
    HotMemorySnapshot,
    MemoryEdgeRecord,
    MemoryItemRecord,
    RawMessage,
    RebuildReport,
    RecalledMemory,
    TurnCommitPayload,
    UserActionEvent,
)
from companion_core.memory.anti_junk import AntiJunkGate, text_similarity
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.lifecycle import (
    MemoryExtractor,
    compute_target_clarity,
    detect_memory_conflict,
    normalize_relative_dates,
    render_clarity_text,
)
from companion_core.memory.sqlite_store import SQLiteMemoryStore
from companion_core.memory.tokenizer import ChineseTokenizer

logger = logging.getLogger(__name__)


class LocalMemoryEngine:
    """Default zero-ops local-first implementation of the MemoryBackend protocol."""

    def __init__(
        self,
        config: AppConfig,
        bundle_manager: SoulBundleManager | None = None,
        clock: VirtualClock | None = None,
        anti_junk: AntiJunkGate | None = None,
        model_router: ModelRouter | None = None,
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
        self.model_router = model_router
        self.extractor = MemoryExtractor(
            model_router,
            use_llm=model_router is not None,
        )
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

    async def _try_embed(self, texts: list[str]) -> list[list[float]] | None:
        if (
            not texts
            or not self.config.models.embedding.enabled
            or self.model_router is None
        ):
            return None
        try:
            return await self.model_router.embed(texts)
        except Exception as exc:
            logger.warning("Embedding lookup failed (%s); degrading to FTS5 + edges.", exc)
            return None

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
        emb = query_embedding
        if emb is None and store.vec_enabled:
            vecs = await self._try_embed([query])
            if vecs:
                emb = vecs[0]

        recalled = await asyncio.to_thread(
            store.retrieve_hybrid,
            query,
            scope=scope,
            now=now,
            top_k=top_k,
            hop_depth=hop_depth,
            query_embedding=emb,
        )
        return recalled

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

            candidates = list(record.candidates)

            # 2. Evaluate Anti-Junk Gate at turn level BEFORE invoking background extraction
            if not record.skip_anti_junk and not candidates:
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

                if self.config.memory.auto_extract_enabled:
                    try:
                        ref_dt = datetime.fromisoformat(record.created_at)
                    except ValueError:
                        ref_dt = self.clock.now(companion_id)
                    candidates = await self.extractor.extract_from_texts(
                        [("user", record.user_content), ("assistant", record.assistant_content)],
                        persona_note_enabled=self.config.memory.persona_note_enabled,
                        reference_time=ref_dt,
                    )

            existing_active = await asyncio.to_thread(
                store.list_memories, scope=record.scope, active_only=True
            )

            committed_ids: list[str] = []
            superseded_ids: list[str] = []
            conflict_ids: list[str] = []
            edge_ids: list[str] = []
            blocked_all = bool(candidates)
            last_block_reason: str | None = None

            embeddings: list[list[float]] | None = None
            if candidates and store.vec_enabled:
                embeddings = await self._try_embed([c.content for c in candidates])

            for idx, cand in enumerate(candidates):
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
                persona_note = (
                    cand.persona_note if self.config.memory.persona_note_enabled else None
                )
                segmented = tokenizer.segment_for_index(
                    f"{cand.content} {persona_note or ''}".strip()
                )

                # Conflict detection when not explicitly superseding an existing item
                conflicting_item = (
                    None
                    if cand.supersedes_memory_id
                    else detect_memory_conflict(cand.content, existing_active)
                )
                initial_status: Any = "conflict" if conflicting_item is not None else "active"

                item = MemoryItemRecord(
                    id=mem_id,
                    scope=record.scope,
                    category=cand.category,
                    content=cand.content,
                    persona_note=persona_note,
                    segmented_text=segmented,
                    clarity_level="detail",
                    confidence=cand.confidence,
                    emotional_salience=cand.emotional_salience,
                    status=initial_status,
                    source_turn_ids=[record.turn_id],
                    event_time=cand.event_time,
                    recorded_at=record.created_at,
                )
                item_emb = embeddings[idx] if embeddings and idx < len(embeddings) else None
                await asyncio.to_thread(store.insert_memory_item, item, embedding=item_emb)
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "memory_items",
                    {"op": "upsert", "item": item.model_dump()},
                )
                if initial_status == "active":
                    existing_active.append(item)
                    committed_ids.append(mem_id)
                else:
                    conflict_ids.append(mem_id)
                    if conflicting_item is not None:
                        conflict_edge = MemoryEdgeRecord(
                            id=f"edge_{uuid.uuid4().hex[:12]}",
                            src_memory_id=mem_id,
                            dst_memory_id=conflicting_item.id,
                            relation_type="contradicts",
                            weight=1.0,
                            created_at=record.created_at,
                        )
                        await asyncio.to_thread(store.insert_edge, conflict_edge)
                        await asyncio.to_thread(
                            self.bundle.append_archive_record,
                            companion_id,
                            "memory_edges",
                            conflict_edge.model_dump(),
                        )
                        edge_ids.append(conflict_edge.id)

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

            # R1 Observational Strategy: maintain rolling chronological observation stream
            # strictly isolated to character scope (never workspace:*!)
            if (
                self.config.memory.strategy == "r1_observational"
                and record.scope == "character"
                and (committed_ids or conflict_ids)
            ):
                date_tag = record.created_at[:10]
                obs_texts: list[str] = []
                for cand in candidates:
                    line = f"[{date_tag} | turn={record.turn_id}] {cand.content}"
                    if self.config.memory.persona_note_enabled and cand.persona_note:
                        line += f" (印象: {cand.persona_note})"
                    obs_texts.append(line)
                for obs_line in obs_texts:
                    await asyncio.to_thread(
                        self.bundle.append_observation,
                        companion_id,
                        obs_line,
                        max_entries=self.config.memory.r1_max_observations,
                    )

            return CommitReceipt(
                turn_id=record.turn_id,
                raw_saved=True,
                anti_junk_blocked=bool(candidates) and blocked_all,
                anti_junk_reason=last_block_reason if blocked_all else None,
                committed_memory_ids=committed_ids,
                superseded_memory_ids=superseded_ids,
                conflict_memory_ids=conflict_ids,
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
                retract_ev = UserActionEvent(
                    event_id=f"uae_{uuid.uuid4().hex[:12]}",
                    session_id="global",
                    scope="character",
                    event_type="memory_retracted",
                    target_id=memory_id,
                    payload={"reason": reason},
                    created_at=now_iso,
                )
                await asyncio.to_thread(store.insert_user_action_event, retract_ev)
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "user_action_events",
                    retract_ev.model_dump(),
                )
            return ok

    async def record_user_action_event(
        self, companion_id: str, event: UserActionEvent
    ) -> UserActionEvent:
        """Persist an objective user interaction event to SQLite + Append-Only archive."""
        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            await asyncio.to_thread(store.insert_user_action_event, event)
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "user_action_events",
                event.model_dump(),
            )
            return event

    async def supersede_memory(
        self,
        companion_id: str,
        memory_id: str,
        *,
        new_content: str,
        new_persona_note: str | None = None,
        reason: str = "user_manual_edit",
    ) -> MemoryItemRecord | None:
        """Append-Only edit: supersede an existing memory item with updated content."""
        cleaned = new_content.strip()
        if not cleaned:
            raise ValueError("Updated memory content cannot be empty.")

        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            tokenizer = self.get_tokenizer(companion_id)
            existing = await asyncio.to_thread(store.get_memory_item, memory_id)
            if existing is None:
                return None

            now_iso = self.clock.now_iso(companion_id)
            new_id = f"mem_{uuid.uuid4().hex[:12]}"
            persona_note = (
                new_persona_note
                if new_persona_note is not None
                else existing.persona_note
            )
            if not self.config.memory.persona_note_enabled:
                persona_note = None
            segmented = tokenizer.segment_for_index(f"{cleaned} {persona_note or ''}".strip())

            replacement = MemoryItemRecord(
                id=new_id,
                scope=existing.scope,
                category=existing.category,
                content=cleaned,
                persona_note=persona_note,
                segmented_text=segmented,
                clarity_level=existing.clarity_level,
                confidence=existing.confidence,
                emotional_salience=existing.emotional_salience,
                status="active",
                source_turn_ids=list(existing.source_turn_ids),
                event_time=existing.event_time,
                recorded_at=now_iso,
            )

            emb_vec: list[float] | None = None
            if store.vec_enabled:
                vecs = await self._try_embed([cleaned])
                if vecs:
                    emb_vec = vecs[0]

            await asyncio.to_thread(store.insert_memory_item, replacement, embedding=emb_vec)
            await asyncio.to_thread(
                store.invalidate_memory_item,
                memory_id,
                status="superseded",
                valid_until=now_iso,
                superseded_by=new_id,
            )
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "memory_items",
                {"op": "upsert", "item": replacement.model_dump()},
            )
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "memory_items",
                {
                    "op": "invalidate",
                    "memory_id": memory_id,
                    "status": "superseded",
                    "valid_until": now_iso,
                    "superseded_by": new_id,
                    "reason": reason,
                },
            )
            return replacement

    def should_pre_compaction_flush(self, current_tokens: int) -> bool:
        """Return True when context token usage approaches the pre-compaction threshold."""
        if not self.config.memory.pre_compaction_flush:
            return False
        threshold = int(
            self.config.memory.max_context_tokens
            * self.config.memory.pre_compaction_threshold_ratio
        )
        return current_tokens >= threshold

    async def should_run_auto_dream(self, companion_id: str, idle_seconds: float) -> bool:
        """Check whether idle duration and new turn count satisfy Auto Dream thresholds."""
        if idle_seconds < self.config.memory.auto_dream_idle_hours * 3600.0:
            return False
        store = self.get_store(companion_id)
        last_dream = await asyncio.to_thread(store.get_last_maintenance_run, "auto_dream")
        since_iso = str(last_dream["created_at"]) if last_dream else None
        turns = await asyncio.to_thread(store.count_user_turns_since, "character", since_iso)
        return turns >= self.config.memory.auto_dream_min_turns

    async def pre_compaction_flush(
        self, companion_id: str, messages: list[RawMessage]
    ) -> FlushReport:
        """Silent Pre-Compaction Memory Flush: extract & persist window facts before compaction."""
        run_id = f"flush_{uuid.uuid4().hex[:10]}"
        now = self.clock.now(companion_id)
        now_iso = now.isoformat(timespec="seconds")
        date_str = now.strftime("%Y-%m-%d")

        if not self.config.memory.pre_compaction_flush:
            return FlushReport(
                run_id=run_id,
                flushed_items=0,
                status="skipped",
                notes="pre_compaction_flush is disabled in config.",
            )

        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            tokenizer = self.get_tokenizer(companion_id)
            try:
                # Filter to character-scope messages only (never leak workspace drafts into journal)
                char_msgs = [m for m in messages if m.scope == "character"]
                if not char_msgs:
                    report = FlushReport(
                        run_id=run_id,
                        flushed_items=0,
                        status="skipped",
                        notes="No character-scope window messages to flush.",
                    )
                    await asyncio.to_thread(
                        store.record_maintenance_run,
                        run_id=run_id,
                        run_type="pre_compaction_flush",
                        summary=report.model_dump(),
                        created_at=now_iso,
                    )
                    return report

                # Filter out pure fillers before calling memory_model
                filtered_pairs: list[tuple[str, str]] = []
                source_turn_ids: list[str] = []
                for msg in char_msgs:
                    if msg.role == "user":
                        dec = self.anti_junk.evaluate_turn(msg.content)
                        if not dec.allowed:
                            continue
                    filtered_pairs.append((msg.role, msg.content))
                    base_tid = msg.turn_id.split(":", 1)[0]
                    if base_tid not in source_turn_ids:
                        source_turn_ids.append(base_tid)

                extracted = await self.extractor.extract_from_texts(
                    filtered_pairs,
                    persona_note_enabled=self.config.memory.persona_note_enabled,
                    reference_time=now,
                )

                existing_active = await asyncio.to_thread(
                    store.list_memories, scope="character", active_only=True
                )
                flushed_lines: list[str] = []
                flushed_count = 0

                for cand in extracted:
                    cand_dec = self.anti_junk.evaluate_candidate(cand.content, existing_active)
                    if not cand_dec.allowed:
                        continue
                    normalized_content, _ = normalize_relative_dates(cand.content, now)
                    mem_id = f"mem_{uuid.uuid4().hex[:12]}"
                    note = cand.persona_note if self.config.memory.persona_note_enabled else None
                    item = MemoryItemRecord(
                        id=mem_id,
                        scope="character",
                        category=cand.category,
                        content=normalized_content,
                        persona_note=note,
                        segmented_text=tokenizer.segment_for_index(
                            f"{normalized_content} {note or ''}".strip()
                        ),
                        clarity_level="detail",
                        confidence=cand.confidence,
                        emotional_salience=cand.emotional_salience,
                        status="active",
                        source_turn_ids=source_turn_ids[:6] or [run_id],
                        event_time=cand.event_time,
                        recorded_at=now_iso,
                    )
                    await asyncio.to_thread(store.insert_memory_item, item)
                    await asyncio.to_thread(
                        self.bundle.append_archive_record,
                        companion_id,
                        "memory_items",
                        {"op": "upsert", "item": item.model_dump()},
                    )
                    existing_active.append(item)
                    flushed_count += 1
                    bullet = f"- [{item.category}] {item.content}"
                    if note:
                        bullet += f" （印象：{note}）"
                    flushed_lines.append(bullet)

                journal_path_str: str | None = None
                if flushed_lines:
                    section = (
                        f"## Pre-Compaction Flush ({now.strftime('%H:%M:%S')})\n"
                        + "\n".join(flushed_lines)
                        + "\n"
                    )
                    jpath = await asyncio.to_thread(
                        self.bundle.append_journal, companion_id, date_str, section
                    )
                    journal_path_str = str(jpath)

                report = FlushReport(
                    run_id=run_id,
                    flushed_items=flushed_count,
                    journal_path=journal_path_str,
                    status="ok",
                    notes=f"Flushed {flushed_count} items from {len(char_msgs)} messages.",
                )
            except Exception as exc:
                logger.warning("Pre-Compaction Flush failed for %s: %s", companion_id, exc)
                report = FlushReport(
                    run_id=run_id,
                    flushed_items=0,
                    status="failed",
                    notes=f"Flush error: {exc}",
                )

            await asyncio.to_thread(
                store.record_maintenance_run,
                run_id=run_id,
                run_type="pre_compaction_flush",
                summary=report.model_dump(),
                created_at=now_iso,
            )
            return report

    async def run_auto_dream(self, companion_id: str, trigger: str = "manual") -> DreamReport:
        """Execute 4-step offline Auto Dream consolidation (docs/01 section 5.3.3).

        Steps:
          1. Orientation: Load USER.md, MEMORY.md, active and conflict memories.
          2. Gather: Read recent journal entries and audit invalidated items (G3 guard).
          3. Consolidation: Resolve conflicts, merge duplicates, convert relative dates.
          4. Prune & Decay: Apply 3-level clarity decay and rebuild thin MEMORY.md (<= 180 lines).
        """
        run_id = f"dream_{uuid.uuid4().hex[:10]}"
        now = self.clock.now(companion_id)
        now_iso = now.isoformat(timespec="seconds")

        async with self._get_lock(companion_id):
            store = self.get_store(companion_id)
            try:
                # --- Step 1: Orientation ---
                _ = await asyncio.to_thread(self.bundle.read_user, companion_id)
                _ = await asyncio.to_thread(self.bundle.read_memory_md, companion_id)
                all_char_items = await asyncio.to_thread(
                    store.list_memories, scope="character"
                )
                active_items = [
                    it for it in all_char_items if it.status == "active" and it.valid_until is None
                ]
                conflict_items = [
                    it
                    for it in all_char_items
                    if it.status == "conflict" and it.valid_until is None
                ]
                invalidated_contents = {
                    it.content.strip()
                    for it in all_char_items
                    if it.status in ("retracted", "superseded") or it.valid_until is not None
                }

                # --- Step 2: Gather ---
                journals = await asyncio.to_thread(
                    self.bundle.list_journal_entries, companion_id, limit_files=14
                )

                conflicts_resolved = 0
                merged_count = 0
                normalized_dates = 0
                decayed_count = 0

                # --- Step 3A: Resolve Conflicts (Append-Only; never resurrect retracted items) ---
                active_by_id = {it.id: it for it in active_items}
                for c_item in conflict_items:
                    edges = await asyncio.to_thread(
                        store.list_edges_for_memory, c_item.id, relation_type="contradicts"
                    )
                    target_ids = [
                        (e.dst_memory_id if e.src_memory_id == c_item.id else e.src_memory_id)
                        for e in edges
                    ]
                    # Promote newer conflict record to active and supersede older active record(s)
                    promoted = await asyncio.to_thread(
                        store.update_memory_fields,
                        c_item.id,
                        status="active",
                    )
                    if promoted is not None:
                        await asyncio.to_thread(
                            self.bundle.append_archive_record,
                            companion_id,
                            "memory_items",
                            {
                                "op": "update",
                                "memory_id": c_item.id,
                                "status": "active",
                            },
                        )
                        active_by_id[promoted.id] = promoted

                    for tid in target_ids:
                        if tid in active_by_id:
                            ok = await asyncio.to_thread(
                                store.invalidate_memory_item,
                                tid,
                                status="superseded",
                                valid_until=now_iso,
                                superseded_by=c_item.id,
                            )
                            if ok:
                                active_by_id.pop(tid, None)
                                await asyncio.to_thread(
                                    self.bundle.append_archive_record,
                                    companion_id,
                                    "memory_items",
                                    {
                                        "op": "invalidate",
                                        "memory_id": tid,
                                        "status": "superseded",
                                        "valid_until": now_iso,
                                        "superseded_by": c_item.id,
                                    },
                                )
                    conflicts_resolved += 1

                # --- Step 3B: Normalize relative dates to absolute YYYY-MM-DD ---
                working_active = list(active_by_id.values())
                for idx, item in enumerate(working_active):
                    try:
                        ref_dt = datetime.fromisoformat(item.recorded_at)
                        if ref_dt.tzinfo is None:
                            ref_dt = ref_dt.replace(tzinfo=now.tzinfo or UTC)
                    except ValueError:
                        ref_dt = now
                    new_content, rep_count = normalize_relative_dates(item.content, ref_dt)
                    if rep_count > 0 and new_content != item.content:
                        updated = await asyncio.to_thread(
                            store.update_memory_fields,
                            item.id,
                            content=new_content,
                        )
                        if updated is not None:
                            working_active[idx] = updated
                            normalized_dates += rep_count
                            await asyncio.to_thread(
                                self.bundle.append_archive_record,
                                companion_id,
                                "memory_items",
                                {
                                    "op": "update",
                                    "memory_id": item.id,
                                    "content": new_content,
                                },
                            )

                # --- Step 3C: Deduplicate / merge near-duplicate active items ---
                kept_items: list[MemoryItemRecord] = []
                # Prefer newest/highest salience first
                sorted_active = sorted(
                    working_active,
                    key=lambda x: (x.emotional_salience, x.recorded_at),
                    reverse=True,
                )
                for item in sorted_active:
                    if item.content.strip() in invalidated_contents:
                        continue
                    dup_target: MemoryItemRecord | None = None
                    for kept in kept_items:
                        if text_similarity(item.content, kept.content) >= 0.80:
                            dup_target = kept
                            break
                    if dup_target is not None:
                        merged_sources = list(
                            dict.fromkeys([*dup_target.source_turn_ids, *item.source_turn_ids])
                        )
                        new_salience = max(dup_target.emotional_salience, item.emotional_salience)
                        new_conf = max(dup_target.confidence, item.confidence)
                        updated_kept = await asyncio.to_thread(
                            store.update_memory_fields,
                            dup_target.id,
                            source_turn_ids=merged_sources,
                            emotional_salience=new_salience,
                            confidence=new_conf,
                        )
                        if updated_kept is not None:
                            kept_items[kept_items.index(dup_target)] = updated_kept
                            await asyncio.to_thread(
                                self.bundle.append_archive_record,
                                companion_id,
                                "memory_items",
                                {
                                    "op": "update",
                                    "memory_id": dup_target.id,
                                    "source_turn_ids": merged_sources,
                                    "emotional_salience": new_salience,
                                    "confidence": new_conf,
                                },
                            )
                        await asyncio.to_thread(
                            store.invalidate_memory_item,
                            item.id,
                            status="superseded",
                            valid_until=now_iso,
                            superseded_by=dup_target.id,
                        )
                        await asyncio.to_thread(
                            self.bundle.append_archive_record,
                            companion_id,
                            "memory_items",
                            {
                                "op": "invalidate",
                                "memory_id": item.id,
                                "status": "superseded",
                                "valid_until": now_iso,
                                "superseded_by": dup_target.id,
                            },
                        )
                        merged_count += 1
                    else:
                        kept_items.append(item)

                # --- Step 4A: 3-Level Clarity Degradation ---
                clarity_order = {"detail": 0, "summary": 1, "impression": 2}
                for idx, item in enumerate(kept_items):
                    target_clarity = compute_target_clarity(
                        item,
                        now,
                        summary_days=self.config.memory.clarity_summary_days,
                        impression_days=self.config.memory.clarity_impression_days,
                    )
                    if clarity_order[target_clarity] > clarity_order[item.clarity_level]:
                        updated = await asyncio.to_thread(
                            store.update_memory_fields,
                            item.id,
                            clarity_level=target_clarity,
                        )
                        if updated is not None:
                            kept_items[idx] = updated
                            decayed_count += 1
                            await asyncio.to_thread(
                                self.bundle.append_archive_record,
                                companion_id,
                                "memory_items",
                                {
                                    "op": "update",
                                    "memory_id": item.id,
                                    "clarity_level": target_clarity,
                                },
                            )

                # --- Step 4B: Rebuild thin MEMORY.md (strictly <= memory_md_max_lines) ---
                max_lines = self.config.memory.memory_md_max_lines
                md_lines: list[str] = [
                    "# MEMORY — 长期记忆薄索引（硬上限 <= 180 行）",
                    "",
                    f"<!-- Auto Dream updated at {now_iso} "
                    f"(trigger={trigger}, journals={len(journals)}) -->",
                ]

                sections: list[tuple[str, list[MemoryItemRecord]]] = [
                    (
                        "## 活跃承诺（豁免遗忘）",
                        [it for it in kept_items if it.category == "promise"],
                    ),
                    (
                        "## 核心事实与偏好",
                        [it for it in kept_items if it.category in ("fact", "preference")],
                    ),
                    (
                        "## 共同经历与印象",
                        [it for it in kept_items if it.category in ("episode", "inference")],
                    ),
                ]

                for heading, group in sections:
                    if not group:
                        continue
                    if len(md_lines) + 2 >= max_lines:
                        break
                    md_lines.append("")
                    md_lines.append(heading)
                    ordered = sorted(
                        group,
                        key=lambda x: (x.emotional_salience, x.recall_count, x.recorded_at),
                        reverse=True,
                    )
                    for item in ordered:
                        if len(md_lines) >= max_lines:
                            break
                        date_prefix = item.recorded_at[:10]
                        body = render_clarity_text(item).replace("\n", " ").strip()
                        if (
                            self.config.memory.persona_note_enabled
                            and item.persona_note
                            and item.clarity_level == "detail"
                        ):
                            body += f"（印象：{item.persona_note.strip()}）"
                        md_lines.append(f"- [{date_prefix}] {body}")

                md_content = "\n".join(md_lines[:max_lines]) + "\n"
                await asyncio.to_thread(self.bundle.write_memory_md, companion_id, md_content)
                saved_md = await asyncio.to_thread(self.bundle.read_memory_md, companion_id)
                final_line_count = len(saved_md.splitlines())

                report = DreamReport(
                    run_id=run_id,
                    trigger=trigger,
                    conflicts_resolved=conflicts_resolved,
                    merged_count=merged_count,
                    decayed_count=decayed_count,
                    normalized_dates_count=normalized_dates,
                    memory_md_lines=final_line_count,
                    status="ok",
                    notes=(
                        f"Auto Dream completed: conflicts={conflicts_resolved}, "
                        f"merged={merged_count}, dates={normalized_dates}, "
                        f"decayed={decayed_count}, lines={final_line_count}."
                    ),
                )
            except Exception as exc:
                logger.warning("Auto Dream failed for %s: %s", companion_id, exc)
                report = DreamReport(
                    run_id=run_id,
                    trigger=trigger,
                    status="failed",
                    notes=f"Auto Dream error: {exc}",
                )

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

            # 2. Replay memory_items append-only log (retractions, supersedes, & updates)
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
                elif op == "update":
                    mid = ev.get("memory_id")
                    if mid in reconstructed:
                        for field_name in (
                            "content",
                            "clarity_level",
                            "status",
                            "source_turn_ids",
                            "emotional_salience",
                            "confidence",
                        ):
                            if field_name in ev:
                                reconstructed[mid][field_name] = ev[field_name]

            indexed_contents: set[str] = set()
            invalidated_contents: set[str] = set()
            for item_dict in reconstructed.values():
                item = MemoryItemRecord.model_validate(item_dict)
                item.segmented_text = tokenizer.segment_for_index(
                    f"{item.content} {item.persona_note or ''}".strip()
                )
                await asyncio.to_thread(store.insert_memory_item, item)
                if item.status == "active" and item.valid_until is None:
                    indexed_contents.add(item.content.strip())
                else:
                    invalidated_contents.add(item.content.strip())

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

            # 4b. Replay conversation_nodes & user_action_events archives (v0.3 DAG + events)
            node_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "conversation_nodes"
            )
            for rec in node_records:
                op = rec.get("op")
                if op == "activate" and rec.get("node_id"):
                    try:
                        await asyncio.to_thread(
                            store.activate_node_branch,
                            str(rec["session_id"]),
                            str(rec.get("scope") or "character"),
                            str(rec["node_id"]),
                            make_leaf=rec.get("make_leaf"),
                        )
                    except KeyError:
                        continue
                elif "node_id" in rec and "role" in rec:
                    await asyncio.to_thread(
                        store.insert_conversation_node,
                        ConversationNode.model_validate(rec),
                        deactivate_siblings=bool(rec.get("deactivate_siblings", False)),
                    )

            action_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "user_action_events"
            )
            for rec in action_records:
                await asyncio.to_thread(
                    store.insert_user_action_event,
                    UserActionEvent.model_validate(rec),
                )

            # 5. Index manually added MEMORY.md bullets not already present or invalidated
            md_bullets = await asyncio.to_thread(self.bundle.parse_memory_md_bullets, companion_id)
            now_iso = self.clock.now_iso(companion_id)
            md_indexed = 0
            for bullet in md_bullets:
                stripped = bullet.strip()
                if stripped in indexed_contents or stripped in invalidated_contents:
                    continue
                # Also skip Auto Dream bullets formatted as "[YYYY-MM-DD] <existing>"
                if stripped.startswith("[") and "] " in stripped:
                    inner = stripped.split("] ", 1)[1].strip()
                    if any(inner.startswith(c) or c.startswith(inner) for c in indexed_contents):
                        continue
                stable_id = "md_" + hashlib.sha1(stripped.encode("utf-8")).hexdigest()[:12]
                md_item = MemoryItemRecord(
                    id=stable_id,
                    scope="character",
                    category="fact",
                    content=stripped,
                    segmented_text=tokenizer.segment_for_index(stripped),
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
