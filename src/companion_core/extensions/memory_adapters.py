"""Optional external MemoryBackend adapters (Mem0 & Letta) preserving G2/G3 invariants."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

import httpx

from companion_core.config import AntiJunkConfig, MemoryConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.types import (
    CommitReceipt,
    DreamReport,
    FlushReport,
    HotMemorySnapshot,
    MemoryItemRecord,
    RawMessage,
    RebuildReport,
    RecalledMemory,
    TurnCommitPayload,
)
from companion_core.extensions.channels.base import resolve_env_secret
from companion_core.extensions.config import ExtensionDisabledError, ExternalMemoryConfig
from companion_core.memory.anti_junk import AntiJunkGate
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.lifecycle import normalize_relative_dates
from companion_core.memory.sqlite_store import SQLiteMemoryStore
from companion_core.memory.tokenizer import ChineseTokenizer

_DREAM_START = "<!-- companion-core:external-memory:start -->"
_DREAM_END = "<!-- companion-core:external-memory:end -->"
_LEGACY_DREAM_HEADER = "# MEMORY — 长期记忆薄索引（外部记忆适配器同步）"


def _scoped_user_key(companion_id: str, scope: str) -> str:
    """Create an unambiguous G2 isolation key partitioning companion & scope."""
    return f"{companion_id}::{scope}"


def _scoped_agent_key(prefix: str, companion_id: str, scope: str) -> str:
    """Create a deterministic, sandbox-safe Letta agent identifier per (companion, scope)."""
    digest = hashlib.sha256(f"{companion_id}::{scope}".encode()).hexdigest()[:12]
    safe_prefix = "".join(ch for ch in prefix if ch.isalnum() or ch in "_-") or "companion"
    safe_cid = "".join(ch for ch in companion_id if ch.isalnum() or ch in "_-")[:24] or "c"
    return f"{safe_prefix}_{safe_cid}_{digest}"


def _tokenize_overlap_score(query: str, text: str) -> float:
    q = query.strip().lower()
    t = text.strip().lower()
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    q_chars = set(q)
    t_chars = set(t)
    overlap = len(q_chars & t_chars)
    return overlap / max(len(q_chars), 1)


@runtime_checkable
class Mem0Transport(Protocol):
    """Transport abstraction for Mem0 v1 REST API or offline mock backend."""

    async def add_memories(
        self,
        *,
        user_id: str,
        messages: list[dict[str, str]],
        metadata: dict[str, Any],
    ) -> list[dict[str, Any]]: ...

    async def search_memories(
        self,
        *,
        user_id: str,
        query: str,
        limit: int,
    ) -> list[dict[str, Any]]: ...

    async def list_memories(self, *, user_id: str) -> list[dict[str, Any]]: ...

    async def delete_memory(self, memory_id: str) -> bool: ...

    async def close(self) -> None: ...


class HTTPMem0Transport:
    """Standard Mem0 REST v1 transport using `httpx.AsyncClient`."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.mem0.ai",
        api_key_env: str = "COMPANION_MEM0_API_KEY",
        org_id: str = "",
        project_id: str = "",
        timeout_sec: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.org_id = org_id
        self.project_id = project_id
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(timeout=timeout_sec)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key := resolve_env_secret(self.api_key_env):
            headers["Authorization"] = f"Token {api_key}"
        return headers

    def _base_scope_params(self, user_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {"user_id": user_id}
        if self.org_id:
            payload["org_id"] = self.org_id
        if self.project_id:
            payload["project_id"] = self.project_id
        return payload

    async def add_memories(
        self,
        *,
        user_id: str,
        messages: list[dict[str, str]],
        metadata: dict[str, Any],
    ) -> list[dict[str, Any]]:
        body = {
            **self._base_scope_params(user_id),
            "messages": messages,
            "metadata": metadata,
        }
        resp = await self._client.post(
            f"{self.base_url}/v1/memories/",
            json=body,
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            return [d for d in data["results"] if isinstance(d, dict)]
        return []

    async def search_memories(
        self,
        *,
        user_id: str,
        query: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        body = {
            **self._base_scope_params(user_id),
            "query": query,
            "limit": limit,
        }
        resp = await self._client.post(
            f"{self.base_url}/v1/memories/search/",
            json=body,
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            return [d for d in data["results"] if isinstance(d, dict)]
        return []

    async def list_memories(self, *, user_id: str) -> list[dict[str, Any]]:
        resp = await self._client.get(
            f"{self.base_url}/v1/memories/",
            params=self._base_scope_params(user_id),
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            return [d for d in data["results"] if isinstance(d, dict)]
        return []

    async def delete_memory(self, memory_id: str) -> bool:
        resp = await self._client.delete(
            f"{self.base_url}/v1/memories/{memory_id}/",
            headers=self._headers(),
        )
        return resp.status_code in {200, 204}

    async def close(self) -> None:
        if not self._external_client:
            await self._client.aclose()


class InMemoryMem0Transport:
    """Deterministic in-memory Mem0 transport for contract tests & offline dev."""

    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}

    async def add_memories(
        self,
        *,
        user_id: str,
        messages: list[dict[str, str]],
        metadata: dict[str, Any],
    ) -> list[dict[str, Any]]:
        created: list[dict[str, Any]] = []
        text = "\n".join(m.get("content", "") for m in messages if m.get("content")).strip()
        if not text:
            return created
        mem_id = str(metadata.get("local_memory_id") or f"mem0_{uuid.uuid4().hex[:12]}")
        entry = {
            "id": mem_id,
            "user_id": user_id,
            "memory": text,
            "metadata": dict(metadata),
            "created_at": metadata.get("recorded_at", ""),
        }
        self._records[mem_id] = entry
        created.append(dict(entry))
        return created

    async def search_memories(
        self,
        *,
        user_id: str,
        query: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        scored: list[tuple[float, dict[str, Any]]] = []
        for rec in self._records.values():
            if rec.get("user_id") != user_id:
                continue
            score = _tokenize_overlap_score(query, str(rec.get("memory") or ""))
            if score > 0:
                item = dict(rec)
                item["score"] = score
                scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    async def list_memories(self, *, user_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self._records.values() if r.get("user_id") == user_id]

    async def delete_memory(self, memory_id: str) -> bool:
        return self._records.pop(memory_id, None) is not None

    async def close(self) -> None:
        return None


@runtime_checkable
class LettaTransport(Protocol):
    """Transport abstraction for Letta (MemGPT) archival/core-memory REST API."""

    async def upsert_core_memory_block(
        self, *, agent_id: str, label: str, value: str
    ) -> dict[str, Any]: ...

    async def insert_archival_memory(
        self, *, agent_id: str, text: str, metadata: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def search_archival_memory(
        self, *, agent_id: str, query: str, limit: int
    ) -> list[dict[str, Any]]: ...

    async def delete_archival_memory(self, *, agent_id: str, passage_id: str) -> bool: ...

    async def close(self) -> None: ...


class HTTPLettaTransport:
    """Standard Letta REST transport using `httpx.AsyncClient`."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8283",
        api_key_env: str = "COMPANION_LETTA_API_KEY",
        timeout_sec: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(timeout=timeout_sec)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key := resolve_env_secret(self.api_key_env):
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def upsert_core_memory_block(
        self, *, agent_id: str, label: str, value: str
    ) -> dict[str, Any]:
        resp = await self._client.patch(
            f"{self.base_url}/v1/agents/{agent_id}/core-memory/blocks/{label}",
            json={"value": value},
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {"label": label, "value": value}

    async def insert_archival_memory(
        self, *, agent_id: str, text: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        resp = await self._client.post(
            f"{self.base_url}/v1/agents/{agent_id}/archival-memory",
            json={"text": text, "metadata": metadata},
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        if isinstance(data, dict):
            return data
        return {}

    async def search_archival_memory(
        self, *, agent_id: str, query: str, limit: int
    ) -> list[dict[str, Any]]:
        resp = await self._client.get(
            f"{self.base_url}/v1/agents/{agent_id}/archival-memory",
            params={"search": query, "limit": limit},
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict) and isinstance(data.get("passages"), list):
            return [d for d in data["passages"] if isinstance(d, dict)]
        return []

    async def delete_archival_memory(self, *, agent_id: str, passage_id: str) -> bool:
        resp = await self._client.delete(
            f"{self.base_url}/v1/agents/{agent_id}/archival-memory/{passage_id}",
            headers=self._headers(),
        )
        return resp.status_code in {200, 204}

    async def close(self) -> None:
        if not self._external_client:
            await self._client.aclose()


class InMemoryLettaTransport:
    """Deterministic in-memory Letta transport for contract tests & offline dev."""

    def __init__(self) -> None:
        self.core_blocks: dict[tuple[str, str], str] = {}
        self.passages: dict[str, dict[str, Any]] = {}

    async def upsert_core_memory_block(
        self, *, agent_id: str, label: str, value: str
    ) -> dict[str, Any]:
        self.core_blocks[(agent_id, label)] = value
        return {"agent_id": agent_id, "label": label, "value": value}

    async def insert_archival_memory(
        self, *, agent_id: str, text: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        pid = str(metadata.get("local_memory_id") or f"letta_{uuid.uuid4().hex[:12]}")
        passage = {
            "id": pid,
            "agent_id": agent_id,
            "text": text,
            "metadata": dict(metadata),
        }
        self.passages[pid] = passage
        return dict(passage)

    async def search_archival_memory(
        self, *, agent_id: str, query: str, limit: int
    ) -> list[dict[str, Any]]:
        scored: list[tuple[float, dict[str, Any]]] = []
        for passage in self.passages.values():
            if passage.get("agent_id") != agent_id:
                continue
            score = _tokenize_overlap_score(query, str(passage.get("text") or ""))
            if score > 0:
                item = dict(passage)
                item["score"] = score
                scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    async def delete_archival_memory(self, *, agent_id: str, passage_id: str) -> bool:
        existing = self.passages.get(passage_id)
        if existing and existing.get("agent_id") == agent_id:
            self.passages.pop(passage_id, None)
            return True
        return False

    async def close(self) -> None:
        return None


class _BaseExternalMemoryAdapter(ABC):
    """Shared local-first hot tier, Append-Only raw log, G2/G3 guards, and Dream helpers."""

    adapter_name: str = "external"

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        *,
        enabled: bool = True,
        memory_config: MemoryConfig | None = None,
        anti_junk_config: AntiJunkConfig | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self.bundle = bundle_manager
        self.enabled = enabled
        self.memory_config = memory_config or MemoryConfig()
        self.anti_junk = AntiJunkGate(anti_junk_config or AntiJunkConfig())
        self.clock = clock or VirtualClock()
        self._locks: dict[str, asyncio.Lock] = {}
        self._stores: dict[str, SQLiteMemoryStore] = {}
        self._tokenizers: dict[str, ChineseTokenizer] = {}

    def get_store(self, companion_id: str) -> SQLiteMemoryStore:
        """Provide local SQLite snapshot store compatibility for LocalStateManager."""
        store = self._stores.get(companion_id)
        db_path = self.bundle.index_db_path(companion_id)
        if store is None or not db_path.exists():
            tok = self._tokenizers.get(companion_id)
            if tok is None:
                tok = ChineseTokenizer(custom_terms=self.bundle.extract_custom_terms(companion_id))
                self._tokenizers[companion_id] = tok
            store = SQLiteMemoryStore(db_path, tok, enable_vec=False)
            self._stores[companion_id] = store
        return store

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise ExtensionDisabledError(
                f"External memory adapter '{self.adapter_name}' is disabled."
            )

    def _get_lock(self, companion_id: str) -> asyncio.Lock:
        lock = self._locks.get(companion_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[companion_id] = lock
        return lock

    async def load_hot(self, companion_id: str, scope: str = "character") -> HotMemorySnapshot:
        """Load disk-backed compression-immune hot memory snapshot (preserves G2 isolation)."""
        async with self._get_lock(companion_id):
            self._require_enabled()
            return await asyncio.to_thread(self.bundle.load_hot_snapshot, companion_id, scope)

    def should_pre_compaction_flush(self, total_tokens: int) -> bool:
        if not self.enabled or not self.memory_config.pre_compaction_flush:
            return False
        threshold = int(
            self.memory_config.max_context_tokens
            * self.memory_config.pre_compaction_threshold_ratio
        )
        return total_tokens >= threshold

    async def lookup_raw_turns(
        self, companion_id: str, turn_ids: list[str]
    ) -> list[RawMessage]:
        self._require_enabled()
        wanted = set(turn_ids)
        records = await asyncio.to_thread(
            self.bundle.read_archive_records, companion_id, "raw_messages"
        )
        return [
            RawMessage.model_validate(rec)
            for rec in records
            if str(rec.get("turn_id") or "") in wanted
        ]

    async def get_recent_messages(
        self,
        companion_id: str,
        scope: str = "character",
        session_id: str | None = None,
        limit: int = 24,
    ) -> list[RawMessage]:
        self._require_enabled()
        records = await asyncio.to_thread(
            self.bundle.read_archive_records, companion_id, "raw_messages"
        )
        matched = [
            RawMessage.model_validate(rec)
            for rec in records
            if rec.get("scope") == scope
            and (session_id is None or rec.get("session_id") == session_id)
        ]
        return matched[-limit:]

    async def _get_retracted_ids(self, companion_id: str) -> set[str]:
        records = await asyncio.to_thread(
            self.bundle.read_archive_records, companion_id, "external_retractions"
        )
        return {str(r.get("memory_id") or "") for r in records if r.get("memory_id")}

    async def _read_memory_archive(
        self, companion_id: str
    ) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, set[str]]]:
        records = await asyncio.to_thread(
            self.bundle.read_archive_records, companion_id, "external_memories"
        )
        mappings = await asyncio.to_thread(
            self.bundle.read_archive_records, companion_id, "external_memory_mappings"
        )
        canonical_ids: dict[str, str] = {}
        remote_ids: dict[str, set[str]] = {}
        for record in records:
            memory_id = str(record["id"])
            canonical_ids[memory_id] = memory_id
            canonical_ids[str(record.get("local_memory_id") or memory_id)] = memory_id
            remote_ids[memory_id] = {memory_id}
        for mapping in mappings:
            memory_id = str(mapping["memory_id"])
            remote_id = str(mapping["remote_id"])
            if memory_id in remote_ids:
                canonical_ids[remote_id] = memory_id
                remote_ids[memory_id].add(remote_id)
        return records, canonical_ids, remote_ids

    async def _record_retraction(
        self, companion_id: str, memory_id: str, reason: str
    ) -> None:
        await asyncio.to_thread(
            self.bundle.append_archive_record,
            companion_id,
            "external_retractions",
            {
                "memory_id": memory_id,
                "reason": reason,
                "retracted_at": self.clock.now_iso(companion_id),
            },
        )

    async def _archive_raw_turn(self, companion_id: str, record: TurnCommitPayload) -> None:
        user_msg = RawMessage(
            turn_id=f"{record.turn_id}:user",
            session_id=record.session_id,
            scope=record.scope,
            role="user",
            content=record.user_content,
            created_at=record.created_at,
        )
        assistant_msg = RawMessage(
            turn_id=f"{record.turn_id}:assistant",
            session_id=record.session_id,
            scope=record.scope,
            role="assistant",
            content=record.assistant_content,
            tool_calls_json=record.tool_calls_json,
            created_at=record.created_at,
        )
        for msg in (user_msg, assistant_msg):
            await asyncio.to_thread(
                self.bundle.append_archive_record,
                companion_id,
                "raw_messages",
                msg.model_dump(),
            )

    @abstractmethod
    async def _push_remote_memory(
        self,
        *,
        companion_id: str,
        scope: str,
        mem_id: str,
        content: str,
        metadata: dict[str, Any],
    ) -> str: ...

    @abstractmethod
    async def _search_remote_memories(
        self,
        *,
        companion_id: str,
        scope: str,
        query: str,
        top_k: int,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def _delete_remote_memory(
        self,
        *,
        companion_id: str,
        memory_id: str,
        scope: str | None = None,
    ) -> bool: ...

    async def retrieve_cold(
        self,
        companion_id: str,
        query: str,
        scope: str = "character",
        top_k: int = 6,
        hop_depth: int = 1,
    ) -> list[RecalledMemory]:
        self._require_enabled()
        raw_hits = await self._search_remote_memories(
            companion_id=companion_id,
            scope=scope,
            query=query,
            top_k=max(top_k * 2, top_k),
        )
        _, canonical_ids, _ = await self._read_memory_archive(companion_id)
        retracted_ids = {
            canonical_ids.get(memory_id, memory_id)
            for memory_id in await self._get_retracted_ids(companion_id)
        }
        self._require_enabled()
        recalled: list[RecalledMemory] = []
        seen: set[str] = set()
        now_iso = self.clock.now_iso(companion_id)
        for rank, hit in enumerate(raw_hits, start=1):
            meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
            hit_cid = str(meta.get("companion_id") or companion_id)
            hit_scope = str(meta.get("scope") or scope)
            remote_id = str(hit.get("id") or "")
            local_id = str(meta.get("local_memory_id") or "")
            mem_id = canonical_ids.get(local_id) or canonical_ids.get(remote_id)
            mem_id = mem_id or remote_id or local_id
            # Enforce G2 scope isolation and G3 zero-resurrection even if remote lags
            if hit_cid != companion_id or hit_scope != scope:
                continue
            if not mem_id or mem_id in retracted_ids or local_id in retracted_ids or mem_id in seen:
                continue
            text = str(hit.get("memory") or hit.get("text") or "").strip()
            if not text:
                continue
            item = MemoryItemRecord(
                id=mem_id,
                scope=scope,
                category=str(meta.get("category") or "fact"),  # type: ignore[arg-type]
                content=text,
                persona_note=meta.get("persona_note"),
                emotional_salience=float(meta.get("emotional_salience") or 0.5),
                confidence=float(meta.get("confidence") or 0.8),
                source_turn_ids=list(meta.get("source_turn_ids") or []),
                event_time=meta.get("event_time"),
                recorded_at=str(meta.get("recorded_at") or now_iso),
            )
            recalled.append(
                RecalledMemory(
                    item=item,
                    score=float(hit.get("score") or (1.0 / rank)),
                    vec_rank=rank,
                )
            )
            seen.add(mem_id)
            if len(recalled) >= top_k:
                break
        return recalled

    async def commit_turn(
        self, companion_id: str, record: TurnCommitPayload
    ) -> CommitReceipt:
        self._require_enabled()
        async with self._get_lock(companion_id):
            self._require_enabled()
            await self._archive_raw_turn(companion_id, record)
            if not record.skip_anti_junk and not record.candidates:
                decision = self.anti_junk.evaluate_turn(record.user_content)
                if not decision.allowed:
                    return CommitReceipt(
                        turn_id=record.turn_id,
                        raw_saved=True,
                        anti_junk_blocked=True,
                        anti_junk_reason=decision.reason,
                    )

            committed_ids: list[str] = []
            superseded_ids: list[str] = []

            for cand in record.candidates:
                mem_id = f"{self.adapter_name}_{uuid.uuid4().hex[:12]}"
                meta = {
                    "local_memory_id": mem_id,
                    "companion_id": companion_id,
                    "scope": record.scope,
                    "category": cand.category,
                    "persona_note": cand.persona_note,
                    "confidence": cand.confidence,
                    "emotional_salience": cand.emotional_salience,
                    "event_time": cand.event_time,
                    "source_turn_ids": [record.turn_id],
                    "recorded_at": record.created_at,
                }
                remote_id = await self._push_remote_memory(
                    companion_id=companion_id,
                    scope=record.scope,
                    mem_id=mem_id,
                    content=cand.content,
                    metadata=meta,
                )
                committed_ids.append(remote_id)
                await asyncio.to_thread(
                    self.bundle.append_archive_record,
                    companion_id,
                    "external_memories",
                    {
                        "id": remote_id,
                        "local_memory_id": mem_id,
                        "scope": record.scope,
                        "category": cand.category,
                        "content": cand.content,
                        "persona_note": cand.persona_note,
                        "recorded_at": record.created_at,
                        "event_time": cand.event_time,
                    },
                )
                if (
                    cand.supersedes_memory_id
                    and cand.supersedes_memory_id != remote_id
                    and await self._retract_memory(
                        companion_id,
                        cand.supersedes_memory_id,
                        "superseded_by_new_candidate",
                        expected_scope=record.scope,
                    )
                ):
                    superseded_ids.append(cand.supersedes_memory_id)

            return CommitReceipt(
                turn_id=record.turn_id,
                raw_saved=True,
                anti_junk_blocked=False,
                committed_memory_ids=committed_ids,
                superseded_memory_ids=superseded_ids,
            )

    async def retract(self, companion_id: str, memory_id: str, reason: str) -> bool:
        self._require_enabled()
        async with self._get_lock(companion_id):
            self._require_enabled()
            await self._retract_memory(companion_id, memory_id, reason)
        return True

    async def _retract_memory(
        self,
        companion_id: str,
        memory_id: str,
        reason: str,
        *,
        expected_scope: str | None = None,
    ) -> bool:
        records, canonical_ids, remote_ids = await self._read_memory_archive(companion_id)
        memory_id = canonical_ids.get(memory_id, memory_id)
        target_scope = next(
            (str(record["scope"]) for record in reversed(records) if record["id"] == memory_id),
            None,
        )
        if expected_scope is not None and target_scope != expected_scope:
            return False
        await self._record_retraction(companion_id, memory_id, reason)
        existing = await asyncio.to_thread(self.bundle.read_memory_md, companion_id)
        if _DREAM_START in existing or existing.startswith(_LEGACY_DREAM_HEADER):
            await self._update_dream_memory(companion_id, existing)
        for remote_id in sorted(remote_ids.get(memory_id, ())):
            await self._delete_remote_memory(
                companion_id=companion_id,
                memory_id=remote_id,
                scope=target_scope,
            )
        return True

    async def pre_compaction_flush(
        self, companion_id: str, messages: list[RawMessage]
    ) -> FlushReport:
        self._require_enabled()
        run_id = f"flush_{uuid.uuid4().hex[:10]}"
        if not messages:
            return FlushReport(run_id=run_id, status="skipped", notes="No messages to flush.")

        non_junk: list[str] = []
        for msg in messages:
            if msg.role == "user" and msg.scope == "character":
                dec = self.anti_junk.evaluate_turn(msg.content)
                if dec.allowed:
                    non_junk.append(msg.content.strip())
        if not non_junk:
            return FlushReport(
                run_id=run_id,
                status="skipped",
                notes="Only filler turns in window.",
            )

        today = self.clock.now(companion_id).date().isoformat()
        entry = "\n".join(f"- [Flush] {line}" for line in non_junk[-5:])
        path = await asyncio.to_thread(self.bundle.append_journal, companion_id, today, entry)
        return FlushReport(
            run_id=run_id,
            flushed_items=len(non_junk[-5:]),
            journal_path=str(path),
            status="ok",
        )

    async def run_auto_dream(self, companion_id: str, trigger: str) -> DreamReport:
        async with self._get_lock(companion_id):
            self._require_enabled()
            existing = await asyncio.to_thread(self.bundle.read_memory_md, companion_id)
            final_lines, normalized_count = await self._update_dream_memory(companion_id, existing)
        return DreamReport(
            run_id=f"dream_{uuid.uuid4().hex[:10]}",
            trigger=trigger,
            normalized_dates_count=normalized_count,
            memory_md_lines=final_lines,
            status="ok",
        )

    async def _update_dream_memory(self, companion_id: str, existing: str) -> tuple[int, int]:
        archived, canonical_ids, _ = await self._read_memory_archive(companion_id)
        retracted = {
            canonical_ids.get(memory_id, memory_id)
            for memory_id in await self._get_retracted_ids(companion_id)
        }
        original = existing.rstrip()
        before, start, after = existing.partition(_DREAM_START + "\n")
        if start and (_DREAM_END + "\n") in after:
            _, _, remainder = after.partition(_DREAM_END + "\n")
            existing = before.rstrip() + ("\n\n" + remainder.lstrip() if remainder.strip() else "")
        elif existing.startswith(_LEGACY_DREAM_HEADER + "\n\n<!-- last_dream_trigger="):
            # The old renderer owned the initial heading, metadata comment and contiguous list.
            _, _, legacy = existing.partition("-->\n\n")
            _, _, rest = legacy.partition("\n\n")
            existing = f"{_LEGACY_DREAM_HEADER}\n\n{rest}"

        now_dt: datetime = self.clock.now(companion_id)
        seen: set[str] = set()
        normalized_count = 0
        lines: list[str] = []
        for rec in archived:
            mid = str(rec.get("id") or "")
            if not mid or mid in retracted or rec.get("scope") != "character":
                continue
            raw_content = " ".join(str(rec.get("content") or "").split())
            if not raw_content:
                continue
            norm_text, changed = normalize_relative_dates(raw_content, now_dt)
            if changed:
                normalized_count += 1
            dedup_key = norm_text.lower()
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            lines.append(f"- [{rec.get('category', 'fact')}] {norm_text}")

        content = existing.rstrip()
        available = self.bundle.memory_md_max_lines - len(content.splitlines()) - 3
        if lines and available > 0:
            block = "\n".join([_DREAM_START, *lines[:available], _DREAM_END])
            content = f"{content}\n\n{block}" if content else block
        if content != original:
            await asyncio.to_thread(self.bundle.write_memory_md, companion_id, content)
        return len(content.splitlines()), normalized_count

    async def rebuild_index(self, companion_id: str) -> RebuildReport:
        async with self._get_lock(companion_id):
            self._require_enabled()
            raw_records = await asyncio.to_thread(
                self.bundle.read_archive_records, companion_id, "raw_messages"
            )
            ext_records, canonical_ids, remote_ids = await self._read_memory_archive(companion_id)
            retracted = {
                canonical_ids.get(memory_id, memory_id)
                for memory_id in await self._get_retracted_ids(companion_id)
            }
            restored = 0
            for rec in ext_records:
                memory_id = str(rec["id"])
                if memory_id in retracted:
                    continue
                local_id = str(rec.get("local_memory_id") or memory_id)
                scope = str(rec["scope"])
                remote_id = await self._push_remote_memory(
                    companion_id=companion_id,
                    scope=scope,
                    mem_id=local_id,
                    content=str(rec["content"]),
                    metadata={
                        "companion_id": companion_id,
                        "scope": scope,
                        "category": rec["category"],
                        "persona_note": rec.get("persona_note"),
                        "recorded_at": rec["recorded_at"],
                        "event_time": rec.get("event_time"),
                    },
                )
                if remote_id not in remote_ids[memory_id]:
                    await asyncio.to_thread(
                        self.bundle.append_archive_record,
                        companion_id,
                        "external_memory_mappings",
                        {"memory_id": memory_id, "remote_id": remote_id},
                    )
                restored += 1

        return RebuildReport(
            run_id=f"rebuild_{uuid.uuid4().hex[:10]}",
            raw_messages_restored=len(raw_records),
            memory_items_restored=restored,
            vec_enabled=True,
        )


class Mem0BackendAdapter(_BaseExternalMemoryAdapter):
    """Optional `MemoryBackend` adapter backed by Mem0 REST API or injectable transport."""

    adapter_name = "mem0"

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        *,
        config: ExternalMemoryConfig | None = None,
        transport: Mem0Transport | None = None,
        enabled: bool | None = None,
        memory_config: MemoryConfig | None = None,
        anti_junk_config: AntiJunkConfig | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        cfg = config or ExternalMemoryConfig()
        is_enabled = cfg.mem0_enabled if enabled is None else enabled
        super().__init__(
            bundle_manager,
            enabled=is_enabled,
            memory_config=memory_config,
            anti_junk_config=anti_junk_config,
            clock=clock,
        )
        self.config = cfg
        self.transport: Mem0Transport = transport or HTTPMem0Transport(
            base_url=cfg.mem0_base_url,
            api_key_env=cfg.mem0_api_key_env,
            org_id=cfg.mem0_org_id,
            project_id=cfg.mem0_project_id,
            timeout_sec=cfg.mem0_timeout_sec,
        )

    async def _push_remote_memory(
        self,
        *,
        companion_id: str,
        scope: str,
        mem_id: str,
        content: str,
        metadata: dict[str, Any],
    ) -> str:
        self._require_enabled()
        created = await self.transport.add_memories(
            user_id=_scoped_user_key(companion_id, scope),
            messages=[{"role": "user", "content": content}],
            metadata={**metadata, "local_memory_id": mem_id},
        )
        if created and created[0].get("id"):
            return str(created[0]["id"])
        return mem_id

    async def _search_remote_memories(
        self,
        *,
        companion_id: str,
        scope: str,
        query: str,
        top_k: int,
    ) -> list[dict[str, Any]]:
        self._require_enabled()
        return await self.transport.search_memories(
            user_id=_scoped_user_key(companion_id, scope),
            query=query,
            limit=top_k,
        )

    async def _delete_remote_memory(
        self,
        *,
        companion_id: str,
        memory_id: str,
        scope: str | None = None,
    ) -> bool:
        self._require_enabled()
        return await self.transport.delete_memory(memory_id)

    async def close(self) -> None:
        await self.transport.close()


class LettaBackendAdapter(_BaseExternalMemoryAdapter):
    """Optional `MemoryBackend` adapter backed by Letta (MemGPT) archival/core-memory API."""

    adapter_name = "letta"

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        *,
        config: ExternalMemoryConfig | None = None,
        transport: LettaTransport | None = None,
        enabled: bool | None = None,
        memory_config: MemoryConfig | None = None,
        anti_junk_config: AntiJunkConfig | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        cfg = config or ExternalMemoryConfig()
        is_enabled = cfg.letta_enabled if enabled is None else enabled
        super().__init__(
            bundle_manager,
            enabled=is_enabled,
            memory_config=memory_config,
            anti_junk_config=anti_junk_config,
            clock=clock,
        )
        self.config = cfg
        self.transport: LettaTransport = transport or HTTPLettaTransport(
            base_url=cfg.letta_base_url,
            api_key_env=cfg.letta_api_key_env,
            timeout_sec=cfg.letta_timeout_sec,
        )

    def _agent_id(self, companion_id: str, scope: str) -> str:
        return _scoped_agent_key(self.config.letta_agent_prefix, companion_id, scope)

    async def _push_remote_memory(
        self,
        *,
        companion_id: str,
        scope: str,
        mem_id: str,
        content: str,
        metadata: dict[str, Any],
    ) -> str:
        self._require_enabled()
        agent_id = self._agent_id(companion_id, scope)
        created = await self.transport.insert_archival_memory(
            agent_id=agent_id,
            text=content,
            metadata={**metadata, "local_memory_id": mem_id},
        )
        if created.get("id"):
            return str(created["id"])
        return mem_id

    async def _search_remote_memories(
        self,
        *,
        companion_id: str,
        scope: str,
        query: str,
        top_k: int,
    ) -> list[dict[str, Any]]:
        self._require_enabled()
        agent_id = self._agent_id(companion_id, scope)
        return await self.transport.search_archival_memory(
            agent_id=agent_id,
            query=query,
            limit=top_k,
        )

    async def _delete_remote_memory(
        self,
        *,
        companion_id: str,
        memory_id: str,
        scope: str | None = None,
    ) -> bool:
        self._require_enabled()
        target_scope = scope or "character"
        return await self.transport.delete_archival_memory(
            agent_id=self._agent_id(companion_id, target_scope),
            passage_id=memory_id,
        )

    async def sync_hot_to_core_blocks(
        self, companion_id: str, scope: str = "character"
    ) -> list[dict[str, Any]]:
        """Optionally mirror local Soul Bundle hot sections into Letta core-memory blocks."""
        self._require_enabled()
        hot = await self.load_hot(companion_id, scope)
        agent_id = self._agent_id(companion_id, scope)
        index_val = (
            hot.canon_sheet_md if scope.startswith("workspace:") else hot.memory_md
        )
        blocks: Sequence[tuple[str, str]] = (
            ("persona", hot.soul_md),
            ("human", hot.user_md),
            ("memory_index", index_val),
        )
        results: list[dict[str, Any]] = []
        for label, value in blocks:
            self._require_enabled()
            results.append(
                await self.transport.upsert_core_memory_block(
                    agent_id=agent_id,
                    label=label,
                    value=value,
                )
            )
        return results

    async def close(self) -> None:
        await self.transport.close()
