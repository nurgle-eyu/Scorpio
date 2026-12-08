export type InteractionMode = 'chat' | 'rp' | 'writing';
export type ThemeMode = 'light' | 'dark' | 'system';
export type AccentPalette = 'graphite' | 'indigo' | 'emerald' | 'violet' | 'rose' | 'amber';
export type SimpleProvider = 'openai_compatible' | 'ollama' | 'mock';
export type DrawerTab = 'profile' | 'notes' | 'memories' | 'workspace';
export type ChatConnectionStatus = 'connecting' | 'connected' | 'disconnected';

export interface AvatarInfo {
  kind: 'custom' | 'preset' | 'default';
  preset_id: string | null;
  media_type: string;
  url: string;
}

export interface AvatarPreset {
  preset_id: string;
  label: string;
  accent: string;
  svg: string;
}

export interface CompanionSummary {
  companion_id: string;
  display_name: string;
  tagline: string;
  avatar: AvatarInfo;
}

export interface TemplateSummary {
  template_id: string;
  title: string;
}

export interface SpeakingExample {
  user: string;
  assistant: string;
}

export interface UserNotesWall {
  call_name: string;
  likes_habits: string[];
  recent_focus: string[];
  boundaries: string[];
  extra_sections: string;
}

export interface CompanionProfile {
  companion_id: string;
  display_name: string;
  tagline: string;
  personality_tags: string[];
  speaking_examples: SpeakingExample[];
  backstory: string;
  extra_soul_sections: string;
  user_notes: UserNotesWall;
  avatar: AvatarInfo;
}

export interface SlotStatus {
  enabled: boolean;
  provider: SimpleProvider;
  base_url: string;
  model: string;
  has_api_key: boolean;
  api_key_masked: string;
}

export interface ModelSettings {
  provider: SimpleProvider;
  base_url: string;
  model: string;
  max_tokens: number | null;
  disable_thinking: boolean;
  has_api_key: boolean;
  api_key_masked: string;
  api_key_env: string;
  use_same_for_all: boolean;
  needs_onboarding: boolean;
  configured: boolean;
  memory_slot: SlotStatus;
  writing_slot: SlotStatus;
}

export interface ModelTestResult {
  ok: boolean;
  provider: string;
  message: string;
  detail: string;
  latency_ms: number;
  available_models?: string[];
}

export interface RecalledNote {
  id: string;
  content: string;
  created_at?: string;
}

export interface MemoryItem {
  id: string;
  category: string;
  content: string;
  persona_note?: string | null;
  status: string;
  scope: string;
  clarity?: string;
  emotional_salience?: number;
  recorded_at?: string;
  event_time?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface WorkspaceSummary {
  workspace_id: string;
  docs: string[];
}

export interface FeaturesConfig {
  input_debounce_ms: number;
  multi_bubble_pacing: boolean;
  temporal_awareness: boolean;
  relationship_friction: boolean;
  character_lorebook: boolean;
  mental_crisis_guard: boolean;
  global_memory_shared: boolean;
  character_strategy: 'raw_persona' | 'soul_plus_anchors' | 'skill_injected';
}

export interface StateVersionEntry {
  version: number;
  reason: string;
  created_at: string;
  trigger_turn_id?: string | null;
}

export interface CompanionStatePayload {
  companion_id: string;
  state: Record<string, unknown>;
  history_count: number;
  versions: StateVersionEntry[];
}

export interface TraceSummary {
  turn_id: string;
  timestamp?: string;
  mode?: string;
  scope?: string;
  latency_ms?: number;
  crisis_triggered?: boolean;
  llm_usage?: Record<string, unknown>;
  recalled_count?: number;
  committed_count?: number;
  conflict_count?: number;
  anti_junk_blocked?: boolean;
}

export interface PrefixItemDigest {
  segment: 'static_prefix' | 'semi_static_hot';
  item_id: string;
  label: string;
  sha256: string;
  length: number;
}

export interface PrefixDiffEntry {
  segment: 'static_prefix' | 'semi_static_hot';
  item_id: string;
  label: string;
  change_type: 'added' | 'removed' | 'modified' | 'moved';
  prev_sha256?: string | null;
  curr_sha256?: string | null;
  prev_len: number;
  curr_len: number;
}

export interface PrefixDiffReport {
  compared_to_turn_id?: string | null;
  segment1_stable: boolean;
  segment2_stable: boolean;
  stable: boolean;
  changed_items: PrefixDiffEntry[];
}

export interface PresetEntry {
  entry_id: string;
  name: string;
  role: 'system' | 'user' | 'assistant';
  placement: 'static_prefix' | 'dynamic_inject' | 'depth_message';
  depth: number;
  order: number;
  enabled: boolean;
  mode_scope: InteractionMode[];
  content: string;
  category: string;
  is_marker: boolean;
}

export interface PresetSummary {
  preset_id: string;
  name: string;
  description: string;
  source: 'builtin' | 'st_import' | 'custom';
  default_for_mode?: InteractionMode | null;
  take_over_framework: boolean;
  merge_assistant_prefill: boolean;
  strip_cot_tags: boolean;
  sampling: Record<string, number | null>;
  entries_count: number;
  enabled_count: number;
  entries: PresetEntry[];
}

export interface QuickActionItem {
  label: string;
  prompt: string;
}

export interface CompanionGreeting {
  index: number;
  label: string;
  is_primary: boolean;
  content: string;
  raw_content: string;
  display_content?: string;
  quick_actions?: QuickActionItem[];
  has_rich_html?: boolean;
}

export interface GreetingsPayload {
  companion_id: string;
  session_id: string;
  scope: string;
  greetings: CompanionGreeting[];
  active_index: number;
  has_conversation: boolean;
}

export interface ConversationTreeNode {
  node_id: string;
  parent_node_id?: string | null;
  session_id: string;
  scope: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  display_content?: string;
  quick_actions?: QuickActionItem[];
  has_rich_html?: boolean;
  swipe_group_id: string;
  swipe_index: number;
  is_active: boolean;
  state_version?: number | null;
  turn_id?: string | null;
  created_at: string;
}

export interface WorkspaceVarSchemaField {
  type: 'integer' | 'number' | 'string' | 'boolean' | 'array' | 'object';
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  enum?: unknown[];
  maxItems?: number;
  default?: unknown;
  label?: string;
  description?: string;
}

export interface WorkspaceVarsPayload {
  companion_id: string;
  workspace_id: string;
  scope: string;
  state_version: number;
  vars: Record<string, unknown>;
  schema: {
    type?: string;
    additionalProperties?: boolean;
    properties?: Record<string, WorkspaceVarSchemaField>;
  };
  workspace_scopes?: string[];
}

export interface VarPatchInput {
  path: string;
  op: 'set' | 'inc' | 'dec' | 'append' | 'remove' | 'delete';
  value?: unknown;
  clamp_bounds?: boolean;
}

export interface LorebookEntryItem {
  entry_id: string;
  title: string;
  content: string;
  constant: boolean;
  keys: string[];
  secondary_keys: string[];
  selective: boolean;
  use_regex: boolean;
  case_sensitive: boolean;
  enabled: boolean;
  priority: number;
  insertion_order: number;
  depth: number;
  position: string;
  group: string;
  sticky: number;
  cooldown: number;
  delay: number;
  probability: number;
  condition?: string | null;
  prevent_recursion: boolean;
  exclude_recursion: boolean;
  role: 'system' | 'user' | 'assistant';
  cache_hint?: string;
}

export interface LorebookPayload {
  companion_id: string;
  entries: LorebookEntryItem[];
  groups: string[];
  total: number;
  enabled_count: number;
}

export interface SwipeSiblingSummary {
  node_id: string;
  swipe_index: number;
  is_active: boolean;
  state_version?: number | null;
  created_at: string;
}

export interface ConversationTreePayload {
  companion_id: string;
  session_id: string;
  scope: string;
  active_leaf_id?: string | null;
  active_path: ConversationTreeNode[];
  nodes: ConversationTreeNode[];
  siblings_by_group: Record<string, SwipeSiblingSummary[]>;
  current_state_version: number;
}

export interface TraceDetail {
  turn_id: string;
  companion_id: string;
  session_id: string;
  scope: string;
  mode: string;
  timestamp: string;
  latency_ms: number;
  crisis_triggered: boolean;
  active_preset_id?: string | null;
  depth_injections_count?: number;
  llm_usage: Record<string, unknown>;
  token_report?: Record<string, unknown> | null;
  segments?: {
    static_prefix_len: number;
    semi_static_hot_len: number;
    dynamic_inject_len: number;
    recent_window_count: number;
    static_prefix: string;
    semi_static_hot: string;
    dynamic_inject: string;
  } | null;
  prefix_digests?: PrefixItemDigest[];
  prefix_diff?: PrefixDiffReport | null;
  recalled_memories: Array<{
    item: MemoryItem;
    score?: number;
    source?: string;
  }>;
  triggered_lore: Array<{
    name?: string;
    content: string;
  }>;
  tool_results: Array<Record<string, unknown>>;
  committed_memories?: MemoryItem[];
  commit_receipt?: Record<string, unknown> | null;
  hook_trace?: string[];
}

export interface ToolConfirmCard {
  call_id: string;
  turn_id: string;
  tool_name: string;
  detail: string;
  status: 'pending' | 'approved' | 'rejected' | 'done';
}

export interface ChatMessageItem {
  id: string;
  role: 'user' | 'assistant' | 'system';
  bubbles: string[];
  displayBubbles?: string[];
  quickActions?: QuickActionItem[];
  turnId?: string;
  nodeId?: string;
  swipeGroupId?: string;
  swipeIndex?: number;
  stateVersion?: number | null;
  isGreeting?: boolean;
  timestamp: string;
  recalledNotes?: RecalledNote[];
  streaming?: boolean;
  crisisTriggered?: boolean;
}

export interface CreationSession {
  session_id: string;
  step: 'identity' | 'personality' | 'voice_style' | 'user_boundaries' | 'review' | 'committed';
  companion_id: string;
  display_name: string;
  personality_summary: string;
  voice_style: string;
  user_boundaries: string;
  prompt_to_user: string;
  draft?: {
    companion_id: string;
    display_name: string;
    soul_md: string;
    voice_anchors_md: string;
    user_md: string;
  } | null;
  history: Array<{ step: string; input: string }>;
}

export interface DesktopBootstrap {
  token: string;
  mode: 'desktop';
  apiBaseUrl?: string;
}

export interface WordDiffSegment {
  op: 'equal' | 'delete' | 'insert';
  text: string;
}

export interface DiffStats {
  added_tokens: number;
  deleted_tokens: number;
  unchanged_tokens: number;
  change_ratio: number;
}

export interface CriticIssue {
  dimension: 'ooc' | 'canon_conflict' | 'pacing_style';
  severity: 'high' | 'medium' | 'low';
  detail: string;
  canon_reference: string;
  suggestion: string;
}

export interface CriticReviewReport {
  passed: boolean;
  ooc_score: number;
  canon_score: number;
  pacing_score: number;
  summary: string;
  issues: CriticIssue[];
}

export interface WorkspaceRewriteResponse {
  companion_id: string;
  workspace_id: string;
  scope: string;
  rewrite_id: string;
  doc_name: string;
  original_text: string;
  revised_text: string;
  instruction: string;
  deep_review: boolean;
  llm_calls: number;
  critic_report: CriticReviewReport | null;
  diff_segments: WordDiffSegment[];
  diff_stats: DiffStats;
}

export interface RewriteDecisionResponse {
  companion_id: string;
  workspace_id: string;
  scope: string;
  action: 'accept' | 'reject';
  rewrite_id: string;
  saved_doc: boolean;
  doc_name: string;
  doc_content?: string | null;
  event: Record<string, unknown>;
}

export interface CanonEntryProposal {
  entry_id: string;
  category: 'character' | 'location' | 'rule' | 'timeline';
  title: string;
  detail: string;
  section_hint: string;
  source_excerpt: string;
  already_in_canon: boolean;
}

export interface CanonSyncProposeResponse {
  companion_id: string;
  proposal_id: string;
  workspace_id: string;
  scope: string;
  requires_confirmation: boolean;
  applied: boolean;
  proposals: CanonEntryProposal[];
  preview_markdown: string;
  existing_canon: string;
  llm_calls: number;
}

export interface CanonSyncApplyResponse {
  companion_id: string;
  workspace_id: string;
  scope: string;
  applied: boolean;
  added_count: number;
  canon_sheet_md: string;
}

export interface ConsistencyIssue {
  issue_id: string;
  severity: 'high' | 'medium' | 'low';
  category:
    | 'canon_conflict'
    | 'timeline_conflict'
    | 'character_ooc'
    | 'rule_violation'
    | 'detail_mismatch';
  excerpt: string;
  canon_reference: string;
  explanation: string;
  suggestion: string;
}

export interface ConsistencyReport {
  companion_id: string;
  workspace_id: string;
  scope: string;
  doc_name: string;
  canon_present: boolean;
  consistent: boolean;
  issues: ConsistencyIssue[];
  summary: string;
  llm_calls: number;
}

declare global {
  interface Window {
    pywebview?: {
      api?: {
        get_bootstrap?: () => Promise<DesktopBootstrap | null>;
      };
    };
  }
}
