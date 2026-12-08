"""Core Data Transfer Objects (DTOs) matching docs/02 interface contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class InteractionMode(StrEnum):
    """Interaction mode controlling tone, workspace scoping, and tool policy."""

    CHAT = "chat"
    RP = "rp"
    WRITING = "writing"


class ChatMessage(BaseModel):
    """Single message in an LLM conversation window."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    turn_id: str | None = None
    created_at: datetime | None = None
    tool_call_id: str | None = None
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None


class IncomingMessage(BaseModel):
    """Raw inbound message from a channel prior to debounce coalescing."""

    msg_id: str
    companion_id: str
    session_id: str
    content: str
    mode: InteractionMode = InteractionMode.CHAT
    workspace_id: str | None = None
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    received_at: datetime | None = None


class CoalescedTurn(BaseModel):
    """Debounced user turn ready for pipeline execution."""

    turn_id: str
    companion_id: str
    session_id: str
    scope: str  # "character" | "workspace:<id>"
    mode: InteractionMode
    merged_content: str
    raw_msg_ids: list[str]
    current_time: datetime
    elapsed_since_last_sec: float = 0.0


class TokenBudgetReport(BaseModel):
    """Token allocation and truncation report across the 4 Prompt Cache segments."""

    static_prefix_tokens: int = 0
    semi_static_hot_tokens: int = 0
    dynamic_inject_tokens: int = 0
    recent_window_tokens: int = 0
    total_tokens: int = 0
    max_budget_tokens: int = 8192
    trimmed_recent_messages: int = 0
    trimmed_cold_memories: int = 0


class DepthInjection(BaseModel):
    """Message injected at exact depth from the end of recent_window (never pollutes Seg 1/2)."""

    entry_id: str
    name: str = ""
    role: Literal["system", "user", "assistant"] = "system"
    depth: int = Field(default=0, ge=0, le=50)
    order: int = 100
    content: str


class PrefixItemDigest(BaseModel):
    """Exact byte-level digest of one item inside Segment 1 or Segment 2."""

    segment: Literal["static_prefix", "semi_static_hot"]
    item_id: str
    label: str
    sha256: str
    length: int


class PrefixDiffEntry(BaseModel):
    """Exact item-level change between two consecutive turns in Segment 1 or Segment 2."""

    segment: Literal["static_prefix", "semi_static_hot"]
    item_id: str
    label: str
    change_type: Literal["added", "removed", "modified", "moved"]
    prev_sha256: str | None = None
    curr_sha256: str | None = None
    prev_len: int = 0
    curr_len: int = 0


class PrefixDiffReport(BaseModel):
    """Deterministic prefix cache diff pinpointing the exact changed segment and entry."""

    compared_to_turn_id: str | None = None
    segment1_stable: bool = True
    segment2_stable: bool = True
    stable: bool = True
    changed_items: list[PrefixDiffEntry] = Field(default_factory=list)


class ContextBundle(BaseModel):
    """Strict 4-segment context ordered for maximum Prompt/KV Cache stability."""

    static_prefix: str
    semi_static_hot: str
    dynamic_inject: str
    recent_window: list[ChatMessage] = Field(default_factory=list)
    token_report: TokenBudgetReport = Field(default_factory=TokenBudgetReport)
    depth_injections: list[DepthInjection] = Field(default_factory=list)
    sampling_overrides: dict[str, Any] = Field(default_factory=dict)
    merge_assistant_prefill: bool = True
    prefix_digests: list[PrefixItemDigest] = Field(default_factory=list)
    active_preset_id: str | None = None


class HotMemorySnapshot(BaseModel):
    """Always-in-context hot tier snapshot loaded directly from disk."""

    companion_id: str
    scope: str
    soul_md: str = ""
    voice_anchors_md: str = ""
    user_md: str = ""
    user_global_md: str = ""
    memory_md: str = ""
    observations_md: str = ""
    canon_sheet_md: str = ""
    custom_skills_md: list[str] = Field(default_factory=list)


class MemoryItemRecord(BaseModel):
    """Bi-temporal memory item persisted in SQLite and Append-Only archive."""

    id: str
    scope: str = "character"
    category: Literal["fact", "preference", "episode", "promise", "inference"] = "fact"
    content: str
    persona_note: str | None = None
    segmented_text: str = ""
    clarity_level: Literal["detail", "summary", "impression"] = "detail"
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    emotional_salience: float = Field(default=0.5, ge=0.0, le=1.0)
    status: Literal["active", "conflict", "superseded", "retracted"] = "active"
    source_turn_ids: list[str] = Field(default_factory=list)
    event_time: str | None = None
    recorded_at: str
    valid_until: str | None = None
    superseded_by: str | None = None
    recall_count: int = 0
    last_recalled_at: str | None = None


class MemoryEdgeRecord(BaseModel):
    """Lightweight relational edge supporting 1~2 hop associative recall."""

    id: str
    src_memory_id: str
    dst_memory_id: str
    relation_type: Literal[
        "same_person",
        "caused_by",
        "resolves",
        "part_of_arc",
        "contradicts",
    ]
    weight: float = Field(default=1.0, ge=0.0, le=10.0)
    created_at: str
    valid_until: str | None = None


class RecalledMemory(BaseModel):
    """Cold-tier retrieved memory item with ranking diagnostics."""

    item: MemoryItemRecord
    score: float
    fts_rank: int | None = None
    vec_rank: int | None = None
    hop_distance: int = 0
    via_relation: str | None = None


class RawMessage(BaseModel):
    """Immutable Append-Only conversation message."""

    turn_id: str
    session_id: str
    scope: str = "character"
    role: Literal["user", "assistant", "tool", "system"]
    content: str
    tool_calls_json: str | None = None
    created_at: str


class ConversationNode(BaseModel):
    """Node in the per-session Conversation Tree (DAG) supporting swipes, edits, and rollback."""

    node_id: str
    parent_node_id: str | None = None
    session_id: str
    scope: str = "character"
    role: Literal["user", "assistant", "system"]
    content: str
    swipe_group_id: str
    swipe_index: int = 0
    is_active: bool = True
    state_version: int | None = None
    turn_id: str | None = None
    created_at: str


class UserActionEvent(BaseModel):
    """Objective user interaction event (strictly factual, no reward or online RL)."""

    event_id: str
    session_id: str
    scope: str = "character"
    event_type: Literal[
        "swipe_switched",
        "rewrite_accepted",
        "rewrite_rejected",
        "memory_retracted",
    ]
    target_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class CandidateMemoryInput(BaseModel):
    """Candidate memory extracted or proposed for commit."""

    category: Literal["fact", "preference", "episode", "promise", "inference"] = "fact"
    content: str
    persona_note: str | None = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    emotional_salience: float = Field(default=0.5, ge=0.0, le=1.0)
    event_time: str | None = None
    supersedes_memory_id: str | None = None
    related_memory_ids: list[tuple[str, Literal[
        "same_person",
        "caused_by",
        "resolves",
        "part_of_arc",
        "contradicts",
    ]]] = Field(default_factory=list)


class TurnCommitPayload(BaseModel):
    """Payload committed asynchronously after a turn completes."""

    turn_id: str
    session_id: str
    scope: str = "character"
    user_content: str
    assistant_content: str
    created_at: str
    tool_calls_json: str | None = None
    candidates: list[CandidateMemoryInput] = Field(default_factory=list)
    skip_anti_junk: bool = False


class CommitReceipt(BaseModel):
    """Receipt returned after committing a turn to memory storage."""

    turn_id: str
    raw_saved: bool
    anti_junk_blocked: bool = False
    anti_junk_reason: str | None = None
    committed_memory_ids: list[str] = Field(default_factory=list)
    superseded_memory_ids: list[str] = Field(default_factory=list)
    conflict_memory_ids: list[str] = Field(default_factory=list)
    edge_ids: list[str] = Field(default_factory=list)


class FlushReport(BaseModel):
    """Result of a Pre-Compaction Memory Flush run."""

    run_id: str
    flushed_items: int = 0
    journal_path: str | None = None
    status: Literal["ok", "skipped", "stub", "failed"] = "ok"
    notes: str = ""


class DreamReport(BaseModel):
    """Result of an Auto Dream consolidation run."""

    run_id: str
    trigger: str
    conflicts_resolved: int = 0
    merged_count: int = 0
    decayed_count: int = 0
    normalized_dates_count: int = 0
    memory_md_lines: int = 0
    status: Literal["ok", "skipped", "stub", "failed"] = "ok"
    notes: str = ""


class RebuildReport(BaseModel):
    """Result of full SQLite index rebuild from Portable Soul Bundle truth files."""

    run_id: str
    raw_messages_restored: int = 0
    memory_items_restored: int = 0
    memory_edges_restored: int = 0
    state_snapshots_restored: int = 0
    markdown_facts_indexed: int = 0
    vec_enabled: bool = False


class PromiseItem(BaseModel):
    """Active promise tracked in CompanionState."""

    promise_id: str
    description: str
    due_at: str | None = None
    status: Literal["active", "fulfilled", "cancelled"] = "active"
    source_turn_id: str | None = None


class ConflictItem(BaseModel):
    """Unresolved emotional/relationship conflict tracked when friction is enabled."""

    conflict_id: str
    summary: str
    severity: float = Field(default=0.5, ge=0.0, le=1.0)
    opened_at: str
    status: Literal["open", "cooling", "resolved"] = "open"


class VarPatch(BaseModel):
    """Single atomic MVU variable patch committed via StateManager.propose_and_commit()."""

    scope: str
    path: str
    op: Literal["set", "inc", "dec", "append", "remove", "delete"] = "set"
    value: Any = None
    clamp_bounds: bool = False


class CompanionState(BaseModel):
    """Single source of truth for companion emotional, relationship, and MVU workspace state."""

    version: int = 0
    mood: str = "calm"
    mood_intensity: float = Field(default=0.3, ge=0.0, le=1.0)
    mood_evidence: str = ""
    active_promises: list[PromiseItem] = Field(default_factory=list)
    relationship_stage: str = "acquaintance"
    trust_level: float = Field(default=0.5, ge=0.0, le=1.0)
    open_conflicts: list[ConflictItem] = Field(default_factory=list)
    workspace_vars: dict[str, dict[str, Any]] = Field(default_factory=dict)
    var_schemas: dict[str, dict[str, Any]] = Field(default_factory=dict)
    last_interaction_at: str | None = None
    updated_at: str | None = None


class StateChangeProposal(BaseModel):
    """Proposed state transition validated and committed via StateManager."""

    reason: str
    mood: str | None = None
    mood_intensity: float | None = Field(default=None, ge=0.0, le=1.0)
    mood_evidence: str | None = None
    add_promises: list[PromiseItem] = Field(default_factory=list)
    resolve_promise_ids: list[str] = Field(default_factory=list)
    relationship_stage: str | None = None
    trust_delta: float = 0.0
    add_conflicts: list[ConflictItem] = Field(default_factory=list)
    resolve_conflict_ids: list[str] = Field(default_factory=list)
    var_patches: list[VarPatch] = Field(default_factory=list)
    var_schemas: dict[str, dict[str, Any]] | None = None
    last_interaction_at: str | None = None


class StateCommitResult(BaseModel):
    """Result of StateManager.propose_and_commit()."""

    committed: bool
    previous_version: int
    new_version: int
    state: CompanionState
    friction_clamped: bool = False
    notes: str = ""


class LoreEntry(BaseModel):
    """Lorebook entry with keyword/regex, recursion, sticky/cooldown, AST condition & depth."""

    entry_id: str
    title: str = ""
    content: str
    constant: bool = False
    keys: list[str] = Field(default_factory=list)
    secondary_keys: list[str] = Field(default_factory=list)
    selective: bool = False
    use_regex: bool = False
    case_sensitive: bool = False
    enabled: bool = True
    priority: int = 100
    insertion_order: int = 100
    depth: int = 0
    position: str = "before_char"
    group: str = ""
    sticky: int = Field(default=0, ge=0, le=50)
    cooldown: int = Field(default=0, ge=0, le=50)
    delay: int = Field(default=0, ge=0, le=200)
    probability: float = Field(default=1.0, ge=0.0, le=1.0)
    condition: str | None = None
    prevent_recursion: bool = False
    exclude_recursion: bool = False
    role: Literal["system", "user", "assistant"] = "system"


class PersonaBlocks(BaseModel):
    """Structured character blocks emitted by CharacterEngine."""

    static_persona: str = ""
    dynamic_hints: str = ""


class OutputBubble(BaseModel):
    """Single chat bubble emitted by output pacing (dual-view: raw content + display_content)."""

    bubble_index: int
    content: str
    display_content: str | None = None
    delay_ms: int = 0


class CharacterImportResult(BaseModel):
    """Summary of CCv2/CCv3 character card import."""

    companion_id: str
    name: str
    spec: str = "ccv3"
    lore_entries_count: int = 0
    greetings_count: int = 0
    regex_scripts_count: int = 0
    mvu_vars_count: int = 0
    has_avatar: bool = False
    skills_count: int = 1
    warnings: list[str] = Field(default_factory=list)


class ToolSchema(BaseModel):
    """Standard tool definition for LLM function calling / MCP."""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    has_side_effects: bool = False


class ToolCallRequest(BaseModel):
    """Tool invocation request emitted by LLM."""

    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class VerifiedToolResult(BaseModel):
    """Verified tool execution receipt (enforces G1 truthfulness)."""

    call_id: str
    tool_name: str
    status: Literal["success", "failed", "rejected", "blocked_by_mode"]
    output: str = ""
    error: str | None = None


class LLMStreamEvent(BaseModel):
    """Streaming chunk or usage event from ModelRouter."""

    event_type: Literal["delta", "tool_call", "usage", "done"]
    delta: str = ""
    tool_call: ToolCallRequest | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    finish_reason: str | None = None


class TurnContext(BaseModel):
    """Mutable turn state passed through the 8-stage MiddlewareHook pipeline."""

    turn: CoalescedTurn
    incoming_messages: list[IncomingMessage] = Field(default_factory=list)
    hot_snapshot: HotMemorySnapshot | None = None
    state: CompanionState | None = None
    recalled_memories: list[RecalledMemory] = Field(default_factory=list)
    triggered_lore: list[LoreEntry] = Field(default_factory=list)
    context_bundle: ContextBundle | None = None
    raw_assistant_text: str = ""
    display_assistant_text: str = ""
    quick_actions: list[dict[str, str]] = Field(default_factory=list)
    output_bubbles: list[OutputBubble] = Field(default_factory=list)
    tool_results: list[VerifiedToolResult] = Field(default_factory=list)
    candidate_memories: list[CandidateMemoryInput] = Field(default_factory=list)
    state_proposal: StateChangeProposal | None = None
    commit_receipt: CommitReceipt | None = None
    state_commit_result: StateCommitResult | None = None
    guarded_response: str | None = None
    crisis_triggered: bool = False
    hook_trace: list[str] = Field(default_factory=list)
    llm_usage: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
