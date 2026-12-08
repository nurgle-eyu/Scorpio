"""SQLite local storage backend matching docs/01 section 5.5 DDL verbatim."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import sqlite3
import struct
from collections import deque
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from companion_core.core.types import (
    ChatMessage,
    ConversationNode,
    MemoryEdgeRecord,
    MemoryItemRecord,
    RawMessage,
    RecalledMemory,
    UserActionEvent,
)
from companion_core.memory.anti_junk import text_similarity
from companion_core.memory.lifecycle import reconsolidate_clarity
from companion_core.memory.tokenizer import ChineseTokenizer

logger = logging.getLogger(__name__)

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

-- 1. 不可变原始消息表 (Append-Only，审计与原文回查底座)
CREATE TABLE IF NOT EXISTS raw_messages (
    turn_id         TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    scope           TEXT NOT NULL DEFAULT 'character',
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    tool_calls_json TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_scope_time ON raw_messages(scope, created_at);

-- 2. 双时间记忆条目表 (Append-Only 演进，通过 valid_until / superseded_by 失效)
CREATE TABLE IF NOT EXISTS memory_items (
    id                  TEXT PRIMARY KEY,
    scope               TEXT NOT NULL DEFAULT 'character',
    category            TEXT NOT NULL,
    content             TEXT NOT NULL,
    persona_note        TEXT,
    segmented_text      TEXT NOT NULL,
    clarity_level       TEXT NOT NULL DEFAULT 'detail',
    confidence          REAL NOT NULL DEFAULT 0.8,
    emotional_salience  REAL NOT NULL DEFAULT 0.5,
    status              TEXT NOT NULL DEFAULT 'active',
    source_turn_ids     TEXT NOT NULL,
    event_time          TEXT,
    recorded_at         TEXT NOT NULL,
    valid_until         TEXT,
    superseded_by       TEXT,
    recall_count        INTEGER NOT NULL DEFAULT 0,
    last_recalled_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_mem_active ON memory_items(scope, status, valid_until);
CREATE INDEX IF NOT EXISTS idx_mem_event_time ON memory_items(event_time);

-- 3. 中文 FTS5 全文索引 (依赖 segmented_text)
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    memory_id UNINDEXED,
    segmented_text,
    tokenize = 'unicode61'
);

-- 5. 轻量关系边表 (替代重型图库，支持 1~2 跳局部联想)
CREATE TABLE IF NOT EXISTS memory_edges (
    id              TEXT PRIMARY KEY,
    src_memory_id   TEXT NOT NULL,
    dst_memory_id   TEXT NOT NULL,
    relation_type   TEXT NOT NULL,
    weight          REAL NOT NULL DEFAULT 1.0,
    created_at      TEXT NOT NULL,
    valid_until     TEXT
);
CREATE INDEX IF NOT EXISTS idx_edge_src ON memory_edges(src_memory_id, valid_until);
CREATE INDEX IF NOT EXISTS idx_edge_dst ON memory_edges(dst_memory_id, valid_until);

-- 6. 单一状态快照历史 (情绪依据 / 活跃承诺 / 可选关系阶段，支持版本回滚)
CREATE TABLE IF NOT EXISTS state_snapshots (
    version         INTEGER PRIMARY KEY AUTOINCREMENT,
    state_json      TEXT NOT NULL,
    trigger_turn_id TEXT,
    reason          TEXT,
    created_at      TEXT NOT NULL
);

-- 7. Auto Dream 与 Flush 运维日志 (可观测与排障)
CREATE TABLE IF NOT EXISTS maintenance_runs (
    run_id          TEXT PRIMARY KEY,
    run_type        TEXT NOT NULL,
    summary_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

-- 8. 对话树节点表 (v0.3 DAG：支持多开场白、Swipe 重生成、编辑楼层与分支状态回滚)
CREATE TABLE IF NOT EXISTS conversation_nodes (
    node_id         TEXT PRIMARY KEY,
    parent_node_id  TEXT,
    session_id      TEXT NOT NULL,
    scope           TEXT NOT NULL DEFAULT 'character',
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    swipe_group_id  TEXT NOT NULL,
    swipe_index     INTEGER NOT NULL DEFAULT 0,
    is_active       INTEGER NOT NULL DEFAULT 1,
    state_version   INTEGER,
    turn_id         TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_nodes_session_scope
    ON conversation_nodes(session_id, scope, created_at);
CREATE INDEX IF NOT EXISTS idx_conv_nodes_parent
    ON conversation_nodes(parent_node_id);
CREATE INDEX IF NOT EXISTS idx_conv_nodes_swipe_group
    ON conversation_nodes(swipe_group_id, swipe_index);

-- 9. 客观用户交互事件表 (仅客观记录，不做 Reward 解释与在线 RL)
CREATE TABLE IF NOT EXISTS user_action_events (
    event_id        TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    scope           TEXT NOT NULL DEFAULT 'character',
    event_type      TEXT NOT NULL,
    target_id       TEXT,
    payload_json    TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_user_action_events_session
    ON user_action_events(session_id, created_at);
"""


def _pack_f32(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _recency_decay(
    recorded_at_iso: str,
    now: datetime,
    salience: float,
    recall_count: int,
    category: str,
) -> float:
    """Compute human-like recency decay with exemption for high salience and active promises."""
    if salience >= 0.8 or category == "promise":
        return 1.0
    try:
        recorded = datetime.fromisoformat(recorded_at_iso)
    except ValueError:
        return 1.0
    if recorded.tzinfo is None:
        recorded = recorded.replace(tzinfo=now.tzinfo or UTC)
    age_days = max(0.0, (now - recorded).total_seconds() / 86400.0)
    # Reconsolidation slows decay as recall_count grows.
    half_life_days = 14.0 * (1.0 + 0.35 * min(recall_count, 10))
    decay = math.exp(-math.log(2.0) * age_days / half_life_days)
    return max(0.25, min(1.0, decay))


def _row_to_memory_item(row: sqlite3.Row) -> MemoryItemRecord:
    return MemoryItemRecord(
        id=row["id"],
        scope=row["scope"],
        category=row["category"],
        content=row["content"],
        persona_note=row["persona_note"],
        segmented_text=row["segmented_text"],
        clarity_level=row["clarity_level"],
        confidence=row["confidence"],
        emotional_salience=row["emotional_salience"],
        status=row["status"],
        source_turn_ids=json.loads(row["source_turn_ids"]),
        event_time=row["event_time"],
        recorded_at=row["recorded_at"],
        valid_until=row["valid_until"],
        superseded_by=row["superseded_by"],
        recall_count=row["recall_count"],
        last_recalled_at=row["last_recalled_at"],
    )


class SQLiteMemoryStore:
    """Synchronous SQLite DAL (invoked via asyncio.to_thread by LocalMemoryEngine)."""

    def __init__(
        self,
        db_path: Path,
        tokenizer: ChineseTokenizer,
        *,
        enable_vec: bool = False,
        embedding_dim: int = 1024,
    ) -> None:
        self.db_path = Path(db_path)
        self.tokenizer = tokenizer
        self.enable_vec_requested = enable_vec
        self.embedding_dim = embedding_dim
        self.vec_enabled = False
        self.initialize()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            if self.vec_enabled:
                self._try_load_vec_extension(conn)
            yield conn
        finally:
            conn.close()

    def _try_load_vec_extension(self, conn: sqlite3.Connection) -> bool:
        try:
            import sqlite_vec  # type: ignore[import-not-found]

            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            return True
        except Exception as exc:
            logger.warning(
                "sqlite-vec unavailable (%s); degrading gracefully to FTS5(Jieba) + memory_edges.",
                exc,
            )
            return False

    def initialize(self) -> None:
        """Create schema tables, indexes, FTS5 table, and optional sqlite-vec table."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        try:
            conn.executescript(_SCHEMA_SQL)
            if self.enable_vec_requested:
                if self._try_load_vec_extension(conn):
                    conn.execute(
                        f"CREATE VIRTUAL TABLE IF NOT EXISTS memory_vec USING vec0("
                        f"memory_id TEXT PRIMARY KEY, embedding FLOAT[{self.embedding_dim}])"
                    )
                    self.vec_enabled = True
                else:
                    self.vec_enabled = False
            else:
                self.vec_enabled = False
            conn.commit()
        finally:
            conn.close()

    def insert_raw_message(self, msg: RawMessage) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO raw_messages
                    (turn_id, session_id, scope, role, content, tool_calls_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg.turn_id,
                    msg.session_id,
                    msg.scope,
                    msg.role,
                    msg.content,
                    msg.tool_calls_json,
                    msg.created_at,
                ),
            )
            conn.commit()

    def lookup_raw_turns(self, turn_ids: list[str]) -> list[RawMessage]:
        if not turn_ids:
            return []
        conditions: list[str] = []
        params: list[str] = []
        for tid in turn_ids:
            conditions.append("turn_id = ? OR turn_id LIKE ?")
            params.extend([tid, f"{tid}:%"])
        where_clause = " OR ".join(f"({c})" for c in conditions)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM raw_messages WHERE {where_clause} ORDER BY created_at ASC",
                params,
            ).fetchall()
        return [
            RawMessage(
                turn_id=r["turn_id"],
                session_id=r["session_id"],
                scope=r["scope"],
                role=r["role"],
                content=r["content"],
                tool_calls_json=r["tool_calls_json"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_legacy_window(self, session_id: str, scope: str, limit: int) -> list[ChatMessage]:
        """Read the tail of raw history that predates the first tree-backed turn."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, turn_id FROM raw_messages
                WHERE session_id = ? AND scope = ?
                  AND rowid < COALESCE((
                    SELECT MIN(r.rowid) FROM conversation_nodes n
                    JOIN raw_messages r ON r.turn_id = n.turn_id || ':user'
                    WHERE n.session_id = ? AND n.scope = ?
                  ), 9223372036854775807)
                ORDER BY rowid DESC LIMIT ?
                """,
                (session_id, scope, session_id, scope, limit),
            ).fetchall()
        return [ChatMessage(**dict(row)) for row in reversed(rows)]

    def get_recent_raw_messages(
        self, scope: str, session_id: str | None = None, limit: int = 24
    ) -> list[RawMessage]:
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    """
                    SELECT * FROM raw_messages
                    WHERE scope = ? AND session_id = ?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (scope, session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM raw_messages
                    WHERE scope = ?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (scope, limit),
                ).fetchall()
        msgs = [
            RawMessage(
                turn_id=r["turn_id"],
                session_id=r["session_id"],
                scope=r["scope"],
                role=r["role"],
                content=r["content"],
                tool_calls_json=r["tool_calls_json"],
                created_at=r["created_at"],
            )
            for r in reversed(rows)
        ]
        return msgs

    def insert_memory_item(
        self,
        item: MemoryItemRecord,
        *,
        embedding: list[float] | None = None,
    ) -> None:
        segmented = item.segmented_text or self.tokenizer.segment_for_index(
            f"{item.content} {item.persona_note or ''}".strip()
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO memory_items (
                    id, scope, category, content, persona_note, segmented_text,
                    clarity_level, confidence, emotional_salience, status,
                    source_turn_ids, event_time, recorded_at, valid_until,
                    superseded_by, recall_count, last_recalled_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.scope,
                    item.category,
                    item.content,
                    item.persona_note,
                    segmented,
                    item.clarity_level,
                    item.confidence,
                    item.emotional_salience,
                    item.status,
                    json.dumps(item.source_turn_ids, ensure_ascii=False),
                    item.event_time,
                    item.recorded_at,
                    item.valid_until,
                    item.superseded_by,
                    item.recall_count,
                    item.last_recalled_at,
                ),
            )
            conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (item.id,))
            if item.status == "active" and item.valid_until is None:
                conn.execute(
                    "INSERT INTO memory_fts (memory_id, segmented_text) VALUES (?, ?)",
                    (item.id, segmented),
                )
                if self.vec_enabled and embedding is not None:
                    conn.execute("DELETE FROM memory_vec WHERE memory_id = ?", (item.id,))
                    conn.execute(
                        "INSERT INTO memory_vec (memory_id, embedding) VALUES (?, ?)",
                        (item.id, _pack_f32(embedding)),
                    )
            elif self.vec_enabled:
                conn.execute("DELETE FROM memory_vec WHERE memory_id = ?", (item.id,))
            conn.commit()

    def invalidate_memory_item(
        self,
        memory_id: str,
        *,
        status: str,
        valid_until: str,
        superseded_by: str | None = None,
    ) -> bool:
        """Bi-temporal Append-Only invalidation: marks item inactive and purges FTS/vec entries."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE memory_items
                SET status = ?, valid_until = ?, superseded_by = COALESCE(?, superseded_by)
                WHERE id = ?
                """,
                (status, valid_until, superseded_by, memory_id),
            )
            conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
            if self.vec_enabled:
                conn.execute("DELETE FROM memory_vec WHERE memory_id = ?", (memory_id,))
            conn.commit()
            return cur.rowcount > 0

    def get_memory_item(self, memory_id: str) -> MemoryItemRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM memory_items WHERE id = ?", (memory_id,)
            ).fetchone()
        return _row_to_memory_item(row) if row is not None else None

    def list_memories(
        self,
        *,
        scope: str | None = None,
        status: str | None = None,
        active_only: bool = False,
    ) -> list[MemoryItemRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if active_only:
            clauses.append("status = 'active' AND valid_until IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM memory_items {where} ORDER BY recorded_at ASC", params
            ).fetchall()
        return [_row_to_memory_item(r) for r in rows]

    def insert_edge(self, edge: MemoryEdgeRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO memory_edges (
                    id, src_memory_id, dst_memory_id,
                    relation_type, weight, created_at, valid_until
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge.id,
                    edge.src_memory_id,
                    edge.dst_memory_id,
                    edge.relation_type,
                    edge.weight,
                    edge.created_at,
                    edge.valid_until,
                ),
            )
            conn.commit()

    def _expand_edges(
        self,
        conn: sqlite3.Connection,
        seed_ids: list[str],
        scope: str,
        hop_depth: int,
    ) -> dict[str, tuple[int, str, float]]:
        """Traverse 1~2 hops along active memory_edges within the same scope."""
        if hop_depth <= 0 or not seed_ids:
            return {}
        visited: set[str] = set(seed_ids)
        discovered: dict[str, tuple[int, str, float]] = {}
        queue: deque[tuple[str, int]] = deque((sid, 0) for sid in seed_ids)

        while queue:
            current_id, depth = queue.popleft()
            if depth >= hop_depth:
                continue
            rows = conn.execute(
                """
                SELECT src_memory_id, dst_memory_id, relation_type, weight
                FROM memory_edges
                WHERE valid_until IS NULL
                  AND relation_type != 'contradicts'
                  AND (src_memory_id = ? OR dst_memory_id = ?)
                """,
                (current_id, current_id),
            ).fetchall()
            for r in rows:
                neighbor = (
                    r["dst_memory_id"] if r["src_memory_id"] == current_id else r["src_memory_id"]
                )
                if neighbor in visited:
                    continue
                target_row = conn.execute(
                    """
                    SELECT id FROM memory_items
                    WHERE id = ? AND scope = ? AND status = 'active' AND valid_until IS NULL
                    """,
                    (neighbor, scope),
                ).fetchone()
                if target_row is None:
                    continue
                visited.add(neighbor)
                next_depth = depth + 1
                hop_boost = float(r["weight"]) / (1.0 + next_depth)
                prev = discovered.get(neighbor)
                if prev is None or hop_boost > prev[2]:
                    discovered[neighbor] = (next_depth, r["relation_type"], hop_boost)
                queue.append((neighbor, next_depth))
        return discovered

    def retrieve_hybrid(
        self,
        query: str,
        *,
        scope: str,
        now: datetime,
        top_k: int = 6,
        hop_depth: int = 1,
        query_embedding: list[float] | None = None,
    ) -> list[RecalledMemory]:
        """Hybrid FTS5 + optional Vec + 1~2 hop edge diffusion + RRF + RecencyDecay + MMR."""
        fts_expr = self.tokenizer.build_fts_query(query)
        fts_ranks: dict[str, int] = {}
        vec_ranks: dict[str, int] = {}

        with self._connect() as conn:
            if fts_expr:
                fts_rows = conn.execute(
                    """
                    SELECT f.memory_id, bm25(memory_fts) AS rank_score
                    FROM memory_fts AS f
                    JOIN memory_items AS m ON m.id = f.memory_id
                    WHERE memory_fts MATCH ?
                      AND m.scope = ?
                      AND m.status = 'active'
                      AND m.valid_until IS NULL
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (fts_expr, scope, max(top_k * 4, 20)),
                ).fetchall()
                for idx, row in enumerate(fts_rows, start=1):
                    fts_ranks[row["memory_id"]] = idx

            if self.vec_enabled and query_embedding is not None:
                vec_rows = conn.execute(
                    """
                    SELECT v.memory_id, v.distance
                    FROM memory_vec AS v
                    JOIN memory_items AS m ON m.id = v.memory_id
                    WHERE v.embedding MATCH ?
                      AND k = ?
                      AND m.scope = ?
                      AND m.status = 'active'
                      AND m.valid_until IS NULL
                    ORDER BY v.distance ASC
                    """,
                    (_pack_f32(query_embedding), max(top_k * 4, 20), scope),
                ).fetchall()
                for idx, row in enumerate(vec_rows, start=1):
                    vec_ranks[row["memory_id"]] = idx

            seed_ids = list(dict.fromkeys([*fts_ranks.keys(), *vec_ranks.keys()]))
            edge_hits = self._expand_edges(conn, seed_ids[: max(top_k, 6)], scope, hop_depth)

            all_candidate_ids = list(dict.fromkeys([*seed_ids, *edge_hits.keys()]))
            if not all_candidate_ids:
                return []

            placeholders = ",".join("?" for _ in all_candidate_ids)
            item_rows = conn.execute(
                f"""
                SELECT * FROM memory_items
                WHERE id IN ({placeholders})
                  AND scope = ?
                  AND status = 'active'
                  AND valid_until IS NULL
                """,
                [*all_candidate_ids, scope],
            ).fetchall()
            items_by_id = {r["id"]: _row_to_memory_item(r) for r in item_rows}

            # Compute RRF * RecencyDecay
            rrf_k = 60.0
            scored: list[RecalledMemory] = []
            for mid, item in items_by_id.items():
                rrf = 0.0
                f_rank = fts_ranks.get(mid)
                v_rank = vec_ranks.get(mid)
                if f_rank is not None:
                    rrf += 1.0 / (rrf_k + f_rank)
                if v_rank is not None:
                    rrf += 1.0 / (rrf_k + v_rank)

                hop_dist = 0
                via_rel: str | None = None
                if mid in edge_hits:
                    hop_dist, via_rel, boost = edge_hits[mid]
                    rrf += (boost / (rrf_k + 5.0 * hop_dist))

                decay = _recency_decay(
                    item.recorded_at,
                    now,
                    item.emotional_salience,
                    item.recall_count,
                    item.category,
                )
                final_score = rrf * decay
                scored.append(
                    RecalledMemory(
                        item=item,
                        score=final_score,
                        fts_rank=f_rank,
                        vec_rank=v_rank,
                        hop_distance=hop_dist,
                        via_relation=via_rel,
                    )
                )

            scored.sort(key=lambda r: r.score, reverse=True)

            # Lightweight MMR deduplication
            selected: list[RecalledMemory] = []
            mmr_lambda = 0.78
            pool = list(scored)
            while pool and len(selected) < top_k:
                best_idx = 0
                best_mmr = -1e9
                for idx, cand in enumerate(pool):
                    max_sim = max(
                        (text_similarity(cand.item.content, s.item.content) for s in selected),
                        default=0.0,
                    )
                    mmr_score = mmr_lambda * cand.score - (1.0 - mmr_lambda) * max_sim * 0.02
                    if mmr_score > best_mmr:
                        best_mmr = mmr_score
                        best_idx = idx
                selected.append(pool.pop(best_idx))

            # Reconsolidation metadata update (refresh recall_count, last_recalled_at, & clarity)
            now_iso = now.isoformat(timespec="seconds")
            for entry in selected:
                new_clarity = reconsolidate_clarity(entry.item.clarity_level)
                conn.execute(
                    """
                    UPDATE memory_items
                    SET recall_count = recall_count + 1,
                        last_recalled_at = ?,
                        clarity_level = ?
                    WHERE id = ?
                    """,
                    (now_iso, new_clarity, entry.item.id),
                )
                entry.item.recall_count += 1
                entry.item.last_recalled_at = now_iso
                entry.item.clarity_level = new_clarity
            conn.commit()
            return selected

    def update_memory_fields(
        self,
        memory_id: str,
        *,
        content: str | None = None,
        clarity_level: str | None = None,
        status: str | None = None,
        valid_until: str | None = None,
        superseded_by: str | None = None,
        source_turn_ids: list[str] | None = None,
        emotional_salience: float | None = None,
        confidence: float | None = None,
    ) -> MemoryItemRecord | None:
        """Update lifecycle fields of an existing memory item and keep FTS5 in sync."""
        existing = self.get_memory_item(memory_id)
        if existing is None:
            return None
        new_content = content if content is not None else existing.content
        new_clarity = clarity_level if clarity_level is not None else existing.clarity_level
        new_status = status if status is not None else existing.status
        new_valid_until = valid_until if valid_until is not None else existing.valid_until
        new_superseded_by = superseded_by if superseded_by is not None else existing.superseded_by
        new_sources = source_turn_ids if source_turn_ids is not None else existing.source_turn_ids
        new_salience = (
            emotional_salience if emotional_salience is not None else existing.emotional_salience
        )
        new_conf = confidence if confidence is not None else existing.confidence
        new_seg = self.tokenizer.segment_for_index(
            f"{new_content} {existing.persona_note or ''}".strip()
        )

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE memory_items
                SET content = ?,
                    segmented_text = ?,
                    clarity_level = ?,
                    status = ?,
                    valid_until = ?,
                    superseded_by = ?,
                    source_turn_ids = ?,
                    emotional_salience = ?,
                    confidence = ?
                WHERE id = ?
                """,
                (
                    new_content,
                    new_seg,
                    new_clarity,
                    new_status,
                    new_valid_until,
                    new_superseded_by,
                    json.dumps(new_sources, ensure_ascii=False),
                    new_salience,
                    new_conf,
                    memory_id,
                ),
            )
            conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
            if new_status == "active" and new_valid_until is None:
                conn.execute(
                    "INSERT INTO memory_fts (memory_id, segmented_text) VALUES (?, ?)",
                    (memory_id, new_seg),
                )
            elif self.vec_enabled:
                conn.execute("DELETE FROM memory_vec WHERE memory_id = ?", (memory_id,))
            conn.commit()
        return self.get_memory_item(memory_id)

    def list_edges_for_memory(
        self, memory_id: str, *, relation_type: str | None = None
    ) -> list[MemoryEdgeRecord]:
        """List active edges touching `memory_id`."""
        with self._connect() as conn:
            if relation_type is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM memory_edges
                    WHERE valid_until IS NULL
                      AND relation_type = ?
                      AND (src_memory_id = ? OR dst_memory_id = ?)
                    """,
                    (relation_type, memory_id, memory_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memory_edges
                    WHERE valid_until IS NULL
                      AND (src_memory_id = ? OR dst_memory_id = ?)
                    """,
                    (memory_id, memory_id),
                ).fetchall()
        return [
            MemoryEdgeRecord(
                id=r["id"],
                src_memory_id=r["src_memory_id"],
                dst_memory_id=r["dst_memory_id"],
                relation_type=r["relation_type"],
                weight=r["weight"],
                created_at=r["created_at"],
                valid_until=r["valid_until"],
            )
            for r in rows
        ]

    def last_user_turn_at(self) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT created_at FROM raw_messages WHERE role = 'user' "
                "ORDER BY julianday(created_at) DESC LIMIT 1"
            ).fetchone()
        return str(row["created_at"]) if row is not None else None

    def count_user_turns_since(self, scope: str, since_iso: str | None = None) -> int:
        """Count user turns recorded in `scope` since `since_iso` (for Auto Dream scheduling)."""
        with self._connect() as conn:
            if since_iso:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM raw_messages
                    WHERE scope = ? AND role = 'user' AND created_at > ?
                    """,
                    (scope, since_iso),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM raw_messages
                    WHERE scope = ? AND role = 'user'
                    """,
                    (scope,),
                ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def get_last_maintenance_run(self, run_type: str) -> dict[str, Any] | None:
        """Return the latest maintenance_runs row for `run_type`."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM maintenance_runs
                WHERE run_type = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (run_type,),
            ).fetchone()
        return dict(row) if row is not None else None

    def insert_state_snapshot(
        self,
        *,
        state_json: str,
        trigger_turn_id: str | None,
        reason: str,
        created_at: str,
        explicit_version: int | None = None,
    ) -> int:
        with self._connect() as conn:
            if explicit_version is not None:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO state_snapshots
                        (version, state_json, trigger_turn_id, reason, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (explicit_version, state_json, trigger_turn_id, reason, created_at),
                )
                conn.commit()
                return explicit_version
            cur = conn.execute(
                """
                INSERT INTO state_snapshots (state_json, trigger_turn_id, reason, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (state_json, trigger_turn_id, reason, created_at),
            )
            conn.commit()
            return int(cur.lastrowid or 1)

    def get_state_snapshot(self, version: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM state_snapshots WHERE version = ?", (version,)
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    def get_latest_state_snapshot(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM state_snapshots ORDER BY version DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row is not None else None

    def list_state_snapshots(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM state_snapshots ORDER BY version ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def record_maintenance_run(
        self,
        *,
        run_id: str,
        run_type: str,
        summary: dict[str, Any],
        created_at: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO maintenance_runs
                    (run_id, run_type, summary_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, run_type, json.dumps(summary, ensure_ascii=False), created_at),
            )
            conn.commit()

    def list_maintenance_runs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM maintenance_runs ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # v0.3 Conversation Tree (DAG) & Objective User Action Events
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_conv_node(row: sqlite3.Row) -> ConversationNode:
        return ConversationNode(
            node_id=row["node_id"],
            parent_node_id=row["parent_node_id"],
            session_id=row["session_id"],
            scope=row["scope"],
            role=row["role"],
            content=row["content"],
            swipe_group_id=row["swipe_group_id"],
            swipe_index=int(row["swipe_index"]),
            is_active=bool(row["is_active"]),
            state_version=(
                int(row["state_version"]) if row["state_version"] is not None else None
            ),
            turn_id=row["turn_id"],
            created_at=row["created_at"],
        )

    def insert_conversation_node(
        self, node: ConversationNode, *, deactivate_siblings: bool = False
    ) -> None:
        with self._connect() as conn:
            if deactivate_siblings and node.is_active:
                if node.parent_node_id is None:
                    conn.execute(
                        """
                        UPDATE conversation_nodes
                        SET is_active = 0
                        WHERE session_id = ? AND scope = ?
                          AND parent_node_id IS NULL AND node_id != ?
                        """,
                        (node.session_id, node.scope, node.node_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE conversation_nodes
                        SET is_active = 0
                        WHERE session_id = ? AND scope = ?
                          AND parent_node_id = ? AND node_id != ?
                        """,
                        (node.session_id, node.scope, node.parent_node_id, node.node_id),
                    )
            conn.execute(
                """
                INSERT OR REPLACE INTO conversation_nodes
                    (node_id, parent_node_id, session_id, scope, role, content,
                     swipe_group_id, swipe_index, is_active, state_version, turn_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node.node_id,
                    node.parent_node_id,
                    node.session_id,
                    node.scope,
                    node.role,
                    node.content,
                    node.swipe_group_id,
                    node.swipe_index,
                    1 if node.is_active else 0,
                    node.state_version,
                    node.turn_id,
                    node.created_at,
                ),
            )
            conn.commit()

    def get_conversation_node(self, node_id: str) -> ConversationNode | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversation_nodes WHERE node_id = ?", (node_id,)
            ).fetchone()
        return self._row_to_conv_node(row) if row is not None else None

    def list_conversation_nodes(
        self, session_id: str, scope: str = "character"
    ) -> list[ConversationNode]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conversation_nodes
                WHERE session_id = ? AND scope = ?
                ORDER BY created_at ASC, swipe_index ASC, rowid ASC
                """,
                (session_id, scope),
            ).fetchall()
        return [self._row_to_conv_node(r) for r in rows]

    def list_swipe_siblings(self, swipe_group_id: str) -> list[ConversationNode]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conversation_nodes
                WHERE swipe_group_id = ?
                ORDER BY swipe_index ASC, created_at ASC
                """,
                (swipe_group_id,),
            ).fetchall()
        return [self._row_to_conv_node(r) for r in rows]

    def next_swipe_index(self, swipe_group_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(swipe_index) AS max_idx "
                "FROM conversation_nodes WHERE swipe_group_id = ?",
                (swipe_group_id,),
            ).fetchone()
        if row is None or row["max_idx"] is None:
            return 0
        return int(row["max_idx"]) + 1

    def get_active_path(
        self, session_id: str, scope: str = "character"
    ) -> list[ConversationNode]:
        """Follow active nodes from root to active leaf for `(session_id, scope)`."""
        nodes = self.list_conversation_nodes(session_id, scope)
        if not nodes:
            return []
        children_by_parent: dict[str | None, list[ConversationNode]] = {}
        for n in nodes:
            children_by_parent.setdefault(n.parent_node_id, []).append(n)

        roots = children_by_parent.get(None, [])
        active_root = next((r for r in roots if r.is_active), None)
        if active_root is None:
            return []

        path: list[ConversationNode] = [active_root]
        visited: set[str] = {active_root.node_id}
        curr = active_root
        while True:
            kids = children_by_parent.get(curr.node_id, [])
            next_active = next((k for k in kids if k.is_active and k.node_id not in visited), None)
            if next_active is None:
                break
            path.append(next_active)
            visited.add(next_active.node_id)
            curr = next_active
        return path

    def get_path_to_node(self, node_id: str) -> list[ConversationNode]:
        """Return ordered ancestor path `[root, ..., node]` for `node_id`."""
        chain: list[ConversationNode] = []
        visited: set[str] = set()
        curr = self.get_conversation_node(node_id)
        while curr is not None and curr.node_id not in visited:
            chain.append(curr)
            visited.add(curr.node_id)
            curr = (
                self.get_conversation_node(curr.parent_node_id)
                if curr.parent_node_id is not None
                else None
            )
        chain.reverse()
        return chain

    def activate_node_branch(
        self,
        session_id: str,
        scope: str,
        target_node_id: str,
        *,
        make_leaf: bool | None = None,
    ) -> list[ConversationNode]:
        """Activate the branch containing `target_node_id` and return the new active path.

        If `target_node_id` is already active and has active children (an ancestor of the
        current tip), or `make_leaf=True`, deactivate its direct children so the active tip
        rewinds precisely to `target_node_id`.
        """
        target = self.get_conversation_node(target_node_id)
        if target is None or target.session_id != session_id or target.scope != scope:
            raise KeyError(
                f"Conversation node '{target_node_id}' not found in ({session_id}, {scope})."
            )

        chain = self.get_path_to_node(target_node_id)
        with self._connect() as conn:
            has_active_child = (
                conn.execute(
                    """
                    SELECT 1 FROM conversation_nodes
                    WHERE session_id = ? AND scope = ? AND parent_node_id = ? AND is_active = 1
                    LIMIT 1
                    """,
                    (session_id, scope, target_node_id),
                ).fetchone()
                is not None
            )
            should_truncate = (
                make_leaf if make_leaf is not None else (target.is_active and has_active_child)
            )

            for node in chain:
                if node.parent_node_id is None:
                    conn.execute(
                        """
                        UPDATE conversation_nodes
                        SET is_active = 0
                        WHERE session_id = ? AND scope = ? AND parent_node_id IS NULL
                        """,
                        (session_id, scope),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE conversation_nodes
                        SET is_active = 0
                        WHERE session_id = ? AND scope = ? AND parent_node_id = ?
                        """,
                        (session_id, scope, node.parent_node_id),
                    )
                conn.execute(
                    "UPDATE conversation_nodes SET is_active = 1 WHERE node_id = ?",
                    (node.node_id,),
                )

            if should_truncate:
                conn.execute(
                    """
                    UPDATE conversation_nodes
                    SET is_active = 0
                    WHERE session_id = ? AND scope = ? AND parent_node_id = ?
                    """,
                    (session_id, scope, target_node_id),
                )
            conn.commit()

        return self.get_active_path(session_id, scope)

    def insert_user_action_event(self, event: UserActionEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO user_action_events
                    (event_id, session_id, scope, event_type, target_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.session_id,
                    event.scope,
                    event.event_type,
                    event.target_id,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.created_at,
                ),
            )
            conn.commit()

    def list_user_action_events(
        self,
        *,
        session_id: str | None = None,
        event_type: str | None = None,
    ) -> list[UserActionEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if event_type is not None:
            clauses.append("event_type = ?")
            params.append(event_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM user_action_events {where} ORDER BY created_at ASC, rowid ASC",
                params,
            ).fetchall()
        return [
            UserActionEvent(
                event_id=r["event_id"],
                session_id=r["session_id"],
                scope=r["scope"],
                event_type=r["event_type"],
                target_id=r["target_id"],
                payload=json.loads(r["payload_json"] or "{}"),
                created_at=r["created_at"],
            )
            for r in rows
        ]
