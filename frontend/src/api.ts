import type {
  AvatarInfo,
  AvatarPreset,
  CanonEntryProposal,
  CanonSyncApplyResponse,
  CanonSyncProposeResponse,
  CompanionProfile,
  CompanionStatePayload,
  CompanionSummary,
  ConsistencyReport,
  ConversationTreePayload,
  CreationSession,
  DesktopBootstrap,
  FeaturesConfig,
  GreetingsPayload,
  InteractionMode,
  LorebookEntryItem,
  LorebookPayload,
  MemoryItem,
  ModelSettings,
  ModelTestResult,
  PresetSummary,
  RewriteDecisionResponse,
  SimpleProvider,
  TemplateSummary,
  TraceDetail,
  TraceSummary,
  VarPatchInput,
  WorkspaceRewriteResponse,
  WorkspaceSummary,
  WorkspaceVarsPayload,
} from './types';

const TOKEN_STORAGE_KEY = 'companion_core_bearer_token';

export function getSavedToken(): string {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export function saveSessionToken(token: string): void {
  try {
    if (token) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore restricted storage environments
  }
}

export async function detectDesktopBootstrap(): Promise<DesktopBootstrap | null> {
  const tryRead = async (): Promise<DesktopBootstrap | null> => {
    try {
      const fn = window.pywebview?.api?.get_bootstrap;
      if (typeof fn === 'function') {
        const res = await fn();
        if (res && typeof res.token === 'string' && res.token.trim()) {
          return res;
        }
      }
    } catch {
      return null;
    }
    return null;
  };

  const immediate = await tryRead();
  if (immediate) return immediate;

  // pywebview fires `pywebviewready` right after DOM load in Edge WebView2
  if (typeof window !== 'undefined' && navigator.userAgent.includes('Edg')) {
    return new Promise((resolve) => {
      let settled = false;
      const onReady = async () => {
        if (settled) return;
        settled = true;
        resolve(await tryRead());
      };
      window.addEventListener('pywebviewready', onReady, { once: true });
      window.setTimeout(async () => {
        if (settled) return;
        settled = true;
        resolve(await tryRead());
      }, 650);
    });
  }
  return null;
}

export class CompanionApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export class CompanionApiClient {
  private token: string;
  private baseUrl: string;
  private avatarObjectUrls = new Map<string, string>();

  constructor(token: string, baseUrl = '') {
    this.token = token;
    this.baseUrl = baseUrl.replace(/\/$/, '');
  }

  setToken(token: string): void {
    if (this.token !== token) {
      this.revokeAvatarCache();
    }
    this.token = token;
  }

  getToken(): string {
    return this.token;
  }

  revokeAvatarCache(): void {
    for (const url of this.avatarObjectUrls.values()) {
      URL.revokeObjectURL(url);
    }
    this.avatarObjectUrls.clear();
  }

  private headers(extra?: Record<string, string>): Record<string, string> {
    const h: Record<string, string> = { ...extra };
    if (this.token) {
      h.Authorization = `Bearer ${this.token}`;
    }
    return h;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const isForm = init.body instanceof FormData;
    const baseHeaders = this.headers(isForm ? {} : { 'Content-Type': 'application/json' });
    const resp = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        ...baseHeaders,
        ...(init.headers as Record<string, string> | undefined),
      },
    });
    if (!resp.ok) {
      let msg = `请求失败 (${resp.status})`;
      try {
        const body = await resp.json();
        if (typeof body?.detail === 'string') {
          msg = body.detail;
        }
      } catch {
        // fallback message
      }
      throw new CompanionApiError(resp.status, msg);
    }
    if (resp.status === 204) {
      return undefined as T;
    }
    return (await resp.json()) as T;
  }

  buildWebSocket(companionId: string, sessionId: string): WebSocket {
    const loc = window.location;
    const wsProto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = this.baseUrl
      ? this.baseUrl.replace(/^https?:/, wsProto)
      : `${wsProto}//${loc.host}`;
    const url = `${host}/api/v1/ws/${encodeURIComponent(companionId)}/${encodeURIComponent(sessionId)}`;
    return new WebSocket(url, [`companion.bearer.${this.token}`]);
  }

  async fetchAvatarObjectUrl(companionId: string, cacheKey: string): Promise<string> {
    const fullKey = `${companionId}::${cacheKey}`;
    const existing = this.avatarObjectUrls.get(fullKey);
    if (existing) return existing;
    const resp = await fetch(
      `${this.baseUrl}/api/v1/companions/${encodeURIComponent(companionId)}/avatar?v=${encodeURIComponent(cacheKey)}`,
      { headers: this.headers() }
    );
    if (!resp.ok) {
      throw new CompanionApiError(resp.status, '无法加载头像');
    }
    const blob = await resp.blob();
    const objectUrl = URL.createObjectURL(blob);
    this.avatarObjectUrls.set(fullKey, objectUrl);
    return objectUrl;
  }

  async listCompanions(): Promise<CompanionSummary[]> {
    const data = await this.request<{ companions: CompanionSummary[] }>('/api/v1/companions');
    return data.companions;
  }

  async listTemplates(): Promise<TemplateSummary[]> {
    const data = await this.request<{ templates: TemplateSummary[] }>('/api/v1/templates');
    return data.templates;
  }

  async listAvatarPresets(): Promise<AvatarPreset[]> {
    const data = await this.request<{ presets: AvatarPreset[] }>('/api/v1/avatar-presets');
    return data.presets;
  }

  async createCompanion(payload: {
    companion_id: string;
    display_name?: string;
    template?: string;
  }): Promise<{ companion_id: string }> {
    return this.request('/api/v1/companions', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async creatorStart(companionId?: string): Promise<CreationSession> {
    const data = await this.request<{ session: CreationSession }>('/api/v1/companions', {
      method: 'POST',
      body: JSON.stringify({
        conversational_action: 'start',
        companion_id: companionId || undefined,
      }),
    });
    return data.session;
  }

  async creatorAdvance(sessionId: string, userReply: string): Promise<CreationSession> {
    const data = await this.request<{ session: CreationSession }>('/api/v1/companions', {
      method: 'POST',
      body: JSON.stringify({
        conversational_action: 'advance',
        creation_session_id: sessionId,
        user_reply: userReply,
      }),
    });
    return data.session;
  }

  async creatorConfirm(
    sessionId: string,
    companionId?: string
  ): Promise<{ companion_id: string }> {
    return this.request('/api/v1/companions', {
      method: 'POST',
      body: JSON.stringify({
        conversational_action: 'confirm',
        creation_session_id: sessionId,
        companion_id: companionId || undefined,
      }),
    });
  }

  async importCard(
    file: File,
    companionId?: string
  ): Promise<{ result: { companion_id: string; name: string; has_avatar: boolean } }> {
    const form = new FormData();
    form.append('file', file);
    if (companionId?.trim()) {
      form.append('companion_id', companionId.trim());
    }
    return this.request('/api/v1/companions/import', {
      method: 'POST',
      body: form,
    });
  }

  async getModelSettings(): Promise<ModelSettings> {
    return this.request<ModelSettings>('/api/v1/settings/model');
  }

  async updateModelSettings(payload: {
    provider: SimpleProvider;
    base_url: string;
    model: string;
    api_key?: string;
    clear_api_key?: boolean;
    max_tokens?: number | null;
    disable_thinking?: boolean;
    use_same_for_all: boolean;
    memory_override?: {
      enabled: boolean;
      provider: SimpleProvider;
      base_url: string;
      model: string;
      api_key?: string;
    };
    writing_override?: {
      enabled: boolean;
      provider: SimpleProvider;
      base_url: string;
      model: string;
      api_key?: string;
    };
  }): Promise<ModelSettings & { saved: boolean }> {
    return this.request('/api/v1/settings/model', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  }

  async testModelSettings(payload: {
    provider: SimpleProvider;
    base_url: string;
    model: string;
    api_key?: string;
  }): Promise<ModelTestResult> {
    return this.request<ModelTestResult>('/api/v1/settings/model/test', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async getProfile(companionId: string): Promise<CompanionProfile> {
    const data = await this.request<{ profile: CompanionProfile }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/profile`
    );
    return data.profile;
  }

  async updateProfile(
    companionId: string,
    profile: Partial<Pick<
      CompanionProfile,
      | 'display_name'
      | 'tagline'
      | 'personality_tags'
      | 'speaking_examples'
      | 'backstory'
    >> & { user_notes?: Partial<CompanionProfile['user_notes']> }
  ): Promise<CompanionProfile> {
    const data = await this.request<{ profile: CompanionProfile }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/profile`,
      {
        method: 'PUT',
        body: JSON.stringify(profile),
      }
    );
    return data.profile;
  }

  async uploadAvatar(companionId: string, file: File): Promise<AvatarInfo> {
    const form = new FormData();
    form.append('file', file);
    const data = await this.request<{ avatar: AvatarInfo }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/avatar`,
      { method: 'POST', body: form }
    );
    return data.avatar;
  }

  async setPresetAvatar(companionId: string, presetId: string): Promise<AvatarInfo> {
    const data = await this.request<{ avatar: AvatarInfo }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/avatar`,
      {
        method: 'POST',
        body: JSON.stringify({ preset_id: presetId }),
      }
    );
    return data.avatar;
  }

  async resetAvatar(companionId: string): Promise<AvatarInfo> {
    const data = await this.request<{ avatar: AvatarInfo }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/avatar`,
      { method: 'DELETE' }
    );
    return data.avatar;
  }

  async getHotFile(
    companionId: string,
    fileType: 'soul' | 'user' | 'memory' | 'voice_anchors'
  ): Promise<string> {
    const data = await this.request<{ content: string }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/files/${fileType}`
    );
    return data.content;
  }

  async saveHotFile(
    companionId: string,
    fileType: 'soul' | 'user' | 'memory' | 'voice_anchors',
    content: string
  ): Promise<void> {
    await this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/files/${fileType}`,
      {
        method: 'PUT',
        body: JSON.stringify({ content }),
      }
    );
  }

  async listMemories(
    companionId: string,
    opts: { q?: string; status?: string; scope?: string } = {}
  ): Promise<MemoryItem[]> {
    const params = new URLSearchParams();
    if (opts.q?.trim()) params.set('q', opts.q.trim());
    if (opts.status !== undefined && opts.status !== '') params.set('status', opts.status);
    if (opts.scope) params.set('scope', opts.scope);
    const qs = params.toString();
    const data = await this.request<{ memories: MemoryItem[] }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/memories${qs ? `?${qs}` : ''}`
    );
    return data.memories;
  }

  async editMemory(companionId: string, memId: string, content: string): Promise<MemoryItem> {
    const data = await this.request<{ memory: MemoryItem }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/memories/${encodeURIComponent(memId)}`,
      {
        method: 'PUT',
        body: JSON.stringify({ content, reason: 'user_ui_correction' }),
      }
    );
    return data.memory;
  }

  async retractMemory(companionId: string, memId: string): Promise<void> {
    await this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/memories/${encodeURIComponent(memId)}/retract`,
      {
        method: 'POST',
        body: JSON.stringify({ reason: 'user_ui_forget' }),
      }
    );
  }

  async listWorkspaces(companionId: string): Promise<WorkspaceSummary[]> {
    const data = await this.request<{ workspaces: WorkspaceSummary[] }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces`
    );
    return data.workspaces;
  }

  async readWorkspaceDoc(companionId: string, wsId: string, name: string): Promise<string> {
    const data = await this.request<{ content: string }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(wsId)}/docs/${encodeURIComponent(name)}`
    );
    return data.content;
  }

  async saveWorkspaceDoc(
    companionId: string,
    wsId: string,
    name: string,
    content: string,
    options: { create_only?: boolean; expected_content?: string } = {}
  ): Promise<void> {
    await this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(wsId)}/docs/${encodeURIComponent(name)}`,
      {
        method: 'PUT',
        body: JSON.stringify({ content, ...options }),
      }
    );
  }

  async getCompanionConfig(companionId: string): Promise<{ features: FeaturesConfig }> {
    return this.request(`/api/v1/companions/${encodeURIComponent(companionId)}/config`);
  }

  async patchCompanionConfig(
    companionId: string,
    patch: Partial<FeaturesConfig>
  ): Promise<{ features: FeaturesConfig }> {
    return this.request(`/api/v1/companions/${encodeURIComponent(companionId)}/config`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
  }

  async getCompanionState(companionId: string): Promise<CompanionStatePayload> {
    return this.request(`/api/v1/companions/${encodeURIComponent(companionId)}/state`);
  }

  async rollbackState(companionId: string, version: number): Promise<void> {
    await this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/state/rollback/${version}`,
      { method: 'POST' }
    );
  }

  async runAutoDream(companionId: string): Promise<Record<string, unknown>> {
    const data = await this.request<{ report: Record<string, unknown> }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/maintenance/dream`,
      { method: 'POST' }
    );
    return data.report;
  }

  async rebuildIndex(companionId: string): Promise<Record<string, unknown>> {
    const data = await this.request<{ report: Record<string, unknown> }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/maintenance/rebuild-index`,
      { method: 'POST' }
    );
    return data.report;
  }

  async getDebugTime(companionId: string): Promise<string> {
    const data = await this.request<{ current_time: string }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/debug/time`
    );
    return data.current_time;
  }

  async timeTravel(
    companionId: string,
    payload: { offset_seconds?: number; fixed_time?: string; reset?: boolean }
  ): Promise<string> {
    const data = await this.request<{ current_time: string }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/debug/time-travel`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
    return data.current_time;
  }

  async listTraces(companionId: string): Promise<TraceSummary[]> {
    const data = await this.request<{ traces: TraceSummary[] }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/traces?limit=25`
    );
    return data.traces;
  }

  async getTrace(companionId: string, turnId: string): Promise<TraceDetail> {
    const data = await this.request<{ trace: TraceDetail }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/traces/${encodeURIComponent(turnId)}`
    );
    return data.trace;
  }

  // v0.3 S1: Presets, Greetings & Conversation Tree APIs

  async listPresets(): Promise<PresetSummary[]> {
    const data = await this.request<{ presets: PresetSummary[] }>('/api/v1/presets');
    return data.presets;
  }

  async importPresetFile(file: File): Promise<PresetSummary> {
    const form = new FormData();
    form.append('file', file);
    const data = await this.request<{ preset: PresetSummary }>('/api/v1/presets/import', {
      method: 'POST',
      body: form,
    });
    return data.preset;
  }

  async updatePresetEntry(
    presetId: string,
    entryId: string,
    patch: { enabled?: boolean; depth?: number; order?: number; content?: string }
  ): Promise<PresetSummary> {
    const data = await this.request<{ preset: PresetSummary }>(
      `/api/v1/presets/${encodeURIComponent(presetId)}/entries/${encodeURIComponent(entryId)}`,
      {
        method: 'PUT',
        body: JSON.stringify(patch),
      }
    );
    return data.preset;
  }

  async getActivePresets(companionId: string): Promise<Record<string, string>> {
    const data = await this.request<{ active_presets: Record<string, string> }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/presets/active`
    );
    return data.active_presets;
  }

  async setActivePreset(
    companionId: string,
    mode: InteractionMode,
    presetId: string
  ): Promise<Record<string, string>> {
    const data = await this.request<{ active_presets: Record<string, string> }>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/presets/active`,
      {
        method: 'PUT',
        body: JSON.stringify({ mode, preset_id: presetId }),
      }
    );
    return data.active_presets;
  }

  async getGreetings(
    companionId: string,
    sessionId: string,
    workspaceId?: string,
    mode?: InteractionMode
  ): Promise<GreetingsPayload> {
    const params = new URLSearchParams({ session_id: sessionId });
    if (workspaceId) params.set('workspace_id', workspaceId);
    if (mode) params.set('mode', mode);
    return this.request<GreetingsPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/greetings?${params.toString()}`
    );
  }

  async selectGreeting(
    companionId: string,
    greetingIndex: number,
    sessionId: string,
    workspaceId?: string,
    mode?: InteractionMode
  ): Promise<{ active_index: number; tree: ConversationTreePayload; state: Record<string, unknown> }> {
    return this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/greetings/select`,
      {
        method: 'POST',
        body: JSON.stringify({
          greeting_index: greetingIndex,
          mode,
          session_id: sessionId,
          workspace_id: workspaceId || null,
        }),
      }
    );
  }

  async getConversationTree(
    companionId: string,
    sessionId: string,
    workspaceId?: string,
    mode?: InteractionMode
  ): Promise<ConversationTreePayload> {
    const params = new URLSearchParams({ session_id: sessionId });
    if (workspaceId) params.set('workspace_id', workspaceId);
    if (mode) params.set('mode', mode);
    return this.request<ConversationTreePayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/tree?${params.toString()}`
    );
  }

  async swipeNode(
    companionId: string,
    nodeId: string,
    payload: { action: 'switch' | 'regenerate'; swipe_index?: number; mode?: InteractionMode }
  ): Promise<{ tree: ConversationTreePayload; state: Record<string, unknown> }> {
    return this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/tree/nodes/${encodeURIComponent(nodeId)}/swipe`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  }

  async editNode(
    companionId: string,
    nodeId: string,
    payload: { content: string; mode: InteractionMode; regenerate: boolean }
  ): Promise<{ tree: ConversationTreePayload; state: Record<string, unknown> }> {
    return this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/tree/nodes/${encodeURIComponent(nodeId)}`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      }
    );
  }

  async activateBranch(
    companionId: string,
    nodeId: string,
    makeLeaf?: boolean
  ): Promise<{
    restored_from_version?: number | null;
    tree: ConversationTreePayload;
    state: Record<string, unknown>;
  }> {
    return this.request(
      `/api/v1/companions/${encodeURIComponent(companionId)}/tree/nodes/${encodeURIComponent(nodeId)}/activate`,
      {
        method: 'POST',
        body: JSON.stringify(makeLeaf === undefined ? {} : { make_leaf: makeLeaf }),
      }
    );
  }

  // v0.3 S2: MVU Workspace Vars & Advanced Lorebook APIs

  async getWorkspaceVars(companionId: string, workspaceId: string): Promise<WorkspaceVarsPayload> {
    return this.request<WorkspaceVarsPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/vars`
    );
  }

  async patchWorkspaceVars(
    companionId: string,
    workspaceId: string,
    patches: VarPatchInput[],
    reason = 'user_manual_var_edit'
  ): Promise<WorkspaceVarsPayload> {
    return this.request<WorkspaceVarsPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/vars`,
      {
        method: 'PATCH',
        body: JSON.stringify({ patches, reason }),
      }
    );
  }

  async getLorebook(companionId: string): Promise<LorebookPayload> {
    return this.request<LorebookPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/lorebook`
    );
  }

  async upsertLorebookEntry(
    companionId: string,
    entry: Omit<LorebookEntryItem, 'cache_hint'>
  ): Promise<LorebookPayload> {
    return this.request<LorebookPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/lorebook/entries`,
      {
        method: 'POST',
        body: JSON.stringify(entry),
      }
    );
  }

  async updateLorebookEntry(
    companionId: string,
    entryId: string,
    patch: Partial<Omit<LorebookEntryItem, 'entry_id' | 'cache_hint'>>
  ): Promise<LorebookPayload> {
    return this.request<LorebookPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/lorebook/entries/${encodeURIComponent(entryId)}`,
      {
        method: 'PUT',
        body: JSON.stringify(patch),
      }
    );
  }

  async deleteLorebookEntry(companionId: string, entryId: string): Promise<LorebookPayload> {
    return this.request<LorebookPayload>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/lorebook/entries/${encodeURIComponent(entryId)}`,
      {
        method: 'DELETE',
      }
    );
  }

  // v0.3 S3: Writing Studio (Rewrite Diff, Canon Sync & Consistency Check)

  async rewriteWorkspacePassage(
    companionId: string,
    workspaceId: string,
    payload: {
      passage: string;
      instruction?: string;
      doc_name?: string;
      context_before?: string;
      context_after?: string;
      deep_review?: boolean;
      session_id?: string;
    }
  ): Promise<WorkspaceRewriteResponse> {
    return this.request<WorkspaceRewriteResponse>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/rewrite`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  }

  async decideWorkspaceRewrite(
    companionId: string,
    workspaceId: string,
    payload: {
      rewrite_id: string;
      action: 'accept' | 'reject';
      doc_name?: string;
      original_text?: string;
      revised_text?: string;
      expected_doc_content?: string;
      updated_doc_content?: string;
      apply_to_doc?: boolean;
      deep_review?: boolean;
      session_id?: string;
    }
  ): Promise<RewriteDecisionResponse> {
    return this.request<RewriteDecisionResponse>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/rewrite/decision`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  }

  async proposeCanonSync(
    companionId: string,
    workspaceId: string,
    payload: {
      doc_name?: string;
      source_text?: string;
      session_id?: string;
      include_recent_chat?: boolean;
    } = {}
  ): Promise<CanonSyncProposeResponse> {
    return this.request<CanonSyncProposeResponse>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/sync-canon`,
      {
        method: 'POST',
        body: JSON.stringify({ action: 'propose', ...payload }),
      }
    );
  }

  async confirmCanonSync(
    companionId: string,
    workspaceId: string,
    proposals: CanonEntryProposal[]
  ): Promise<CanonSyncApplyResponse> {
    return this.request<CanonSyncApplyResponse>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/sync-canon`,
      {
        method: 'POST',
        body: JSON.stringify({
          action: 'confirm',
          confirmed: true,
          proposals,
        }),
      }
    );
  }

  async checkWorkspaceConsistency(
    companionId: string,
    workspaceId: string,
    payload: { doc_name?: string; draft_text?: string } = {}
  ): Promise<ConsistencyReport> {
    return this.request<ConsistencyReport>(
      `/api/v1/companions/${encodeURIComponent(companionId)}/workspaces/${encodeURIComponent(workspaceId)}/check-consistency`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  }
}
