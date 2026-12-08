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

export interface TraceDetail {
  turn_id: string;
  companion_id: string;
  session_id: string;
  scope: string;
  mode: string;
  timestamp: string;
  latency_ms: number;
  crisis_triggered: boolean;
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
  turnId?: string;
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

declare global {
  interface Window {
    pywebview?: {
      api?: {
        get_bootstrap?: () => Promise<DesktopBootstrap | null>;
      };
    };
  }
}
