import {
  ArrowUp,
  BookMarked,
  BookOpen,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Database,
  FileText,
  GitBranch,
  Pencil,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Square,
  UserRound,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type {
  AvatarPreset,
  ChatConnectionStatus,
  ChatMessageItem,
  CompanionGreeting,
  CompanionSummary,
  InteractionMode,
  RecalledNote,
  SwipeSiblingSummary,
  ToolConfirmCard,
} from '../types';
import { AvatarImg } from './AvatarImg';
import { RichMessageRenderer } from './RichMessageRenderer';

interface ChatStageProps {
  api: CompanionApiClient;
  companion: CompanionSummary | null;
  presets: AvatarPreset[];
  mode: InteractionMode;
  onChangeMode: (mode: InteractionMode) => void;
  messages: ChatMessageItem[];
  isGenerating: boolean;
  connectionStatus: ChatConnectionStatus;
  onReconnect: () => void;
  pendingTools: ToolConfirmCard[];
  onSendMessage: (content: string) => boolean;
  onInterrupt: () => void;
  onToolDecision: (callId: string, approved: boolean) => void;
  onCorrectRecalledMemory: (memId: string, newContent: string) => Promise<void>;
  drawerOpen: boolean;
  onToggleDrawer: (preferredTab?: 'profile' | 'workspace') => void;
  presetDrawerOpen: boolean;
  onTogglePresetDrawer: () => void;
  varsDrawerOpen: boolean;
  onToggleVarsDrawer: () => void;
  lorebookDrawerOpen: boolean;
  onToggleLorebookDrawer: () => void;
  greetings: CompanionGreeting[];
  activeGreetingIndex: number;
  onSelectGreeting: (index: number) => Promise<void>;
  siblingsByGroup: Record<string, SwipeSiblingSummary[]>;
  onSwipeSwitch: (nodeId: string, swipeIndex: number) => Promise<void>;
  onSwipeRegenerate: (nodeId: string) => Promise<void>;
  onEditNode: (nodeId: string, content: string, regenerate: boolean) => Promise<void>;
  onActivateBranch: (nodeId: string) => Promise<void>;
  devMode: boolean;
  onInspectTurn: (turnId: string) => void;
  virtualClock: string;
  onTimeTravel: (payload: { offset_seconds?: number; fixed_time?: string; reset?: boolean }) => void;
  onOpenCreate: () => void;
}

const MODE_OPTIONS: Array<{ id: InteractionMode; label: string; emoji: string }> = [
  { id: 'chat', label: '陪伴', emoji: '💬' },
  { id: 'rp', label: 'RP', emoji: '🎭' },
  { id: 'writing', label: '写作', emoji: '✍️' },
];

function RecalledHint({
  notes,
  onCorrect,
}: {
  notes: RecalledNote[];
  onCorrect: (memId: string, newContent: string) => Promise<void>;
}) {
  const [expanded, setExpanded] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);

  if (!notes.length) return null;

  const startEdit = (note: RecalledNote) => {
    setEditingId(note.id);
    setDraft(note.content);
  };

  const commitEdit = async (memId: string) => {
    if (!draft.trim()) return;
    setSaving(true);
    try {
      await onCorrect(memId, draft.trim());
      setEditingId(null);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mt-1.5 ml-1">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="inline-flex items-center gap-1 text-[12px] text-[var(--text-muted)] hover:text-[var(--text-secondary)] transition-colors cursor-pointer"
      >
        <span>💭 想起了上次聊的事</span>
        {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      </button>

      {expanded && (
        <div className="mt-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/80 px-3.5 py-2.5 space-y-2 max-w-xl animate-bubble">
          {notes.map((note) => (
            <div key={note.id} className="text-[12.5px] text-[var(--text-secondary)]">
              {editingId === note.id ? (
                <div className="flex items-center gap-2">
                  <input
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void commitEdit(note.id);
                      if (e.key === 'Escape') setEditingId(null);
                    }}
                    className="flex-1 rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1 text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  />
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void commitEdit(note.id)}
                    className="h-7 px-2 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] flex items-center gap-1 cursor-pointer"
                  >
                    <Check className="h-3 w-3" />
                    保存
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingId(null)}
                    className="h-7 px-1.5 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              ) : (
                <div className="flex items-start justify-between gap-3">
                  <span className="leading-relaxed">· {note.content}</span>
                  <button
                    type="button"
                    onClick={() => startEdit(note)}
                    className="shrink-0 inline-flex items-center gap-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--accent)] transition-colors cursor-pointer"
                  >
                    <Pencil className="h-3 w-3" />
                    记错啦
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ChatStage({
  api,
  companion,
  presets,
  mode,
  onChangeMode,
  messages,
  isGenerating,
  connectionStatus,
  onReconnect,
  pendingTools,
  onSendMessage,
  onInterrupt,
  onToolDecision,
  onCorrectRecalledMemory,
  drawerOpen,
  onToggleDrawer,
  presetDrawerOpen,
  onTogglePresetDrawer,
  varsDrawerOpen,
  onToggleVarsDrawer,
  lorebookDrawerOpen,
  onToggleLorebookDrawer,
  greetings,
  activeGreetingIndex,
  onSelectGreeting,
  siblingsByGroup,
  onSwipeSwitch,
  onSwipeRegenerate,
  onEditNode,
  onActivateBranch,
  devMode,
  onInspectTurn,
  virtualClock,
  onTimeTravel,
  onOpenCreate,
}: ChatStageProps) {
  const [draft, setDraft] = useState('');
  const [editingNodeId, setEditingNodeId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState('');
  const [treeBusy, setTreeBusy] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const wsConnected = connectionStatus === 'connected';
  const connectionLabel = wsConnected ? '已连接' : connectionStatus === 'connecting' ? '连接中' : '已断开';

  const runTreeAction = async (fn: () => Promise<void>) => {
    setTreeBusy(true);
    try {
      await fn();
    } finally {
      setTreeBusy(false);
    }
  };

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isGenerating, pendingTools.length]);

  const handleSubmit = () => {
    const clean = draft.trim();
    if (!clean || !companion || !wsConnected) return;
    if (!onSendMessage(clean)) return;
    setDraft('');
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  };

  const handleJump2Am = () => {
    const d = new Date();
    d.setHours(2, 5, 0, 0);
    onTimeTravel({ fixed_time: d.toISOString() });
  };

  if (!companion) {
    return (
      <main className="flex-1 flex flex-col items-center justify-center px-6 text-center bg-[var(--bg-page)]">
        <div className="max-w-md space-y-4">
          <div className="mx-auto h-14 w-14 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center text-2xl">
            ☕
          </div>
          <h2 className="font-serif-warm text-2xl font-semibold text-[var(--text-primary)]">
            欢迎来到你的本地陪伴空间
          </h2>
          <p className="text-[14px] text-[var(--text-secondary)] leading-relaxed">
            所有记忆与对话都安静保存在你的电脑本地。先创建一位伴侣，或拖入一张角色卡开始聊天吧。
          </p>
          <button
            type="button"
            onClick={onOpenCreate}
            className="inline-flex items-center gap-2 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-fg)] px-5 py-2.5 text-[14px] font-medium transition-colors cursor-pointer shadow-xs"
          >
            创建第一位伴侣
          </button>
        </div>
      </main>
    );
  }

  return (
    <main className="flex-1 min-w-0 flex flex-col bg-[var(--bg-page)] relative">
      {/* Minimal Top Bar */}
      <header className="min-h-14 shrink-0 px-3 py-2 lg:px-5 lg:py-0 border-b border-[var(--border-subtle)] flex flex-wrap lg:flex-nowrap items-center justify-between gap-2 lg:gap-3 bg-[var(--bg-page)]/90 backdrop-blur-sm">
        <div className="flex flex-1 lg:flex-initial items-center gap-2 lg:gap-3 min-w-0">
          <AvatarImg
            api={api}
            companionId={companion.companion_id}
            displayName={companion.display_name}
            avatar={companion.avatar}
            presets={presets}
            size="sm"
          />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h1 className="text-[15px] font-semibold text-[var(--text-primary)] truncate">
                {companion.display_name}
              </h1>
              <span
                className={`h-2 w-2 rounded-full shrink-0 ${
                  wsConnected ? 'bg-[#6FA07A]' : 'bg-[#D29A61]'
                }`}
                title={connectionLabel}
              />
            </div>
          </div>
        </div>

        {/* Mode Capsule Switcher */}
        <div className="order-last basis-full lg:order-none lg:basis-auto flex items-center justify-center rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface-soft)] p-0.5">
          {MODE_OPTIONS.map((opt) => {
            const active = mode === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => onChangeMode(opt.id)}
                className={`px-2 sm:px-3 py-1 rounded-full text-[12.5px] font-medium whitespace-nowrap transition-all flex items-center gap-1 cursor-pointer ${
                  active
                    ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                <span>{opt.emoji}</span>
                <span>{opt.label}</span>
              </button>
            );
          })}
        </div>

        {/* Right Drawer Entry Buttons */}
        <div className="flex shrink-0 items-center gap-2">
          {mode === 'rp' && (
            <>
              <button
                type="button"
                onClick={onTogglePresetDrawer}
                className={`h-8 px-3 rounded-full border text-[12.5px] font-medium whitespace-nowrap flex items-center gap-1.5 transition-colors cursor-pointer ${
                  presetDrawerOpen
                    ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[var(--text-primary)]'
                }`}
              >
                <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>预设</span>
              </button>
              <button
                type="button"
                onClick={onToggleVarsDrawer}
                className={`h-8 px-3 rounded-full border text-[12.5px] font-medium whitespace-nowrap flex items-center gap-1.5 transition-colors cursor-pointer ${
                  varsDrawerOpen
                    ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[var(--text-primary)]'
                }`}
              >
                <Database className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>变量</span>
              </button>
            </>
          )}
          {(mode === 'rp' || mode === 'writing') && (
            <button
              type="button"
              onClick={onToggleLorebookDrawer}
              className={`h-8 px-3 rounded-full border text-[12.5px] font-medium whitespace-nowrap flex items-center gap-1.5 transition-colors cursor-pointer ${
                lorebookDrawerOpen
                  ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[var(--text-primary)]'
              }`}
            >
              <BookMarked className="h-3.5 w-3.5 text-[var(--accent)]" />
              <span>世界书</span>
            </button>
          )}
          {mode === 'rp' && (
            <button
              type="button"
              onClick={() => onToggleDrawer('workspace')}
              className="h-8 px-3 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[12.5px] font-medium whitespace-nowrap text-[var(--text-primary)] flex items-center gap-1.5 transition-colors cursor-pointer"
            >
              <FileText className="h-3.5 w-3.5 text-[var(--accent)]" />
              <span>故事稿纸</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => onToggleDrawer('profile')}
            aria-label="档案与回忆"
            className={`h-8 px-3 rounded-full border text-[12.5px] font-medium flex items-center gap-1.5 transition-colors cursor-pointer ${
              drawerOpen
                ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]'
                : 'border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[var(--text-primary)]'
            }`}
          >
            <BookOpen className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">档案与回忆</span>
          </button>
        </div>
      </header>

      {/* Developer-Only Compact Time-Travel Strip */}
      {devMode && (
        <div className="px-5 py-1.5 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/70 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[var(--text-secondary)]">
          <div className="flex items-center gap-2">
            <Clock className="h-3.5 w-3.5 text-[var(--accent)]" />
            <span className="font-medium">Time-Travel</span>
            <code className="px-1.5 py-0.5 rounded bg-[var(--bg-surface)] border border-[var(--border-warm)] text-[11px]">
              {virtualClock ? virtualClock.replace('T', ' ').slice(0, 19) : '--:--:--'}
            </code>
          </div>
          <div className="flex items-center gap-1.5">
            {[
              { label: '+3h', sec: 10800 },
              { label: '+1d', sec: 86400 },
              { label: '+3d', sec: 259200 },
            ].map((item) => (
              <button
                key={item.label}
                type="button"
                onClick={() => onTimeTravel({ offset_seconds: item.sec })}
                className="px-2 py-0.5 rounded-md border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[11px] cursor-pointer"
              >
                {item.label}
              </button>
            ))}
            <button
              type="button"
              onClick={handleJump2Am}
              className="px-2 py-0.5 rounded-md border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[11px] cursor-pointer"
            >
              凌晨 2 点
            </button>
            <button
              type="button"
              onClick={() => onTimeTravel({ reset: true })}
              className="px-2 py-0.5 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] text-[11px] cursor-pointer"
            >
              重置
            </button>
          </div>
        </div>
      )}

      {/* Pure Centered Conversation Stream */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-6">
        <div className="mx-auto max-w-3xl space-y-6">
          {messages.length === 0 ? (
            <div className="py-12 text-center space-y-4">
              <div className="flex justify-center">
                <AvatarImg
                  api={api}
                  companionId={companion.companion_id}
                  displayName={companion.display_name}
                  avatar={companion.avatar}
                  presets={presets}
                  size="xl"
                />
              </div>
              <h2 className="font-serif-warm text-xl font-semibold text-[var(--text-primary)]">
                和 {companion.display_name} 聊点什么吧
              </h2>
              {companion.tagline && (
                <p className="text-[13.5px] text-[var(--text-secondary)] max-w-md mx-auto leading-relaxed">
                  {companion.tagline}
                </p>
              )}

              {/* Multi-Greeting Switcher Card (first_mes + alternate_greetings) */}
              {greetings.length > 0 && (
                <div className="mx-auto max-w-2xl text-left rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-bubble-assistant)] p-4 shadow-[var(--shadow-card)] space-y-3">
                  <div className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--text-muted)]">
                    <span className="font-medium text-[var(--text-secondary)]">
                      {greetings[activeGreetingIndex]?.label || '开场白'}
                    </span>
                    {greetings.length > 1 && (
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={treeBusy}
                          aria-label="上一条开场白"
                          onClick={() =>
                            void runTreeAction(() =>
                              onSelectGreeting(
                                (activeGreetingIndex - 1 + greetings.length) % greetings.length
                              )
                            )
                          }
                          className="h-6 w-6 rounded-full border border-[var(--border-warm)] hover:border-[var(--accent)] flex items-center justify-center cursor-pointer disabled:opacity-40"
                        >
                          <ChevronLeft className="h-3.5 w-3.5" />
                        </button>
                        <span className="font-mono text-[11px]">
                          {activeGreetingIndex + 1} / {greetings.length}
                        </span>
                        <button
                          type="button"
                          disabled={treeBusy}
                          aria-label="下一条开场白"
                          onClick={() =>
                            void runTreeAction(() =>
                              onSelectGreeting((activeGreetingIndex + 1) % greetings.length)
                            )
                          }
                          className="h-6 w-6 rounded-full border border-[var(--border-warm)] hover:border-[var(--accent)] flex items-center justify-center cursor-pointer disabled:opacity-40"
                        >
                          <ChevronRight className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    )}
                  </div>
                  <div className="text-[14.5px] leading-relaxed text-[var(--text-primary)]">
                    <RichMessageRenderer
                      rawContent={greetings[activeGreetingIndex]?.content || ''}
                      displayContent={greetings[activeGreetingIndex]?.display_content}
                      mode={mode}
                      disabled={isGenerating || !wsConnected}
                      onQuickAction={(prompt) => {
                        onSendMessage(prompt);
                      }}
                    />
                  </div>
                </div>
              )}

              <div className="pt-2 flex flex-wrap justify-center gap-2">
                {(mode === 'writing'
                  ? ['帮我拆解这一章的戏剧冲突与节奏', '一起梳理人物动机和下一幕伏笔']
                  : mode === 'rp'
                    ? ['我们从雨夜书店这一幕开始吧', '推演接下来可能发生的分支剧情']
                    : ['今天忙完总算能歇一会儿了', '刚泡了杯热茶，你在干嘛呀？']
                ).map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => onSendMessage(prompt)}
                    className="rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)]/60 hover:bg-[var(--accent-soft)]/40 px-3.5 py-1.5 text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg, msgIdx) => {
              const siblings = msg.swipeGroupId ? siblingsByGroup[msg.swipeGroupId] || [] : [];
              const curSiblingPos = msg.nodeId
                ? siblings.findIndex((s) => s.node_id === msg.nodeId)
                : -1;
              const isEditingThis = Boolean(msg.nodeId && editingNodeId === msg.nodeId);
              const showTreeActions = Boolean(
                msg.nodeId && !msg.streaming && (mode === 'rp' || siblings.length > 1 || devMode)
              );

              if (msg.role === 'user') {
                return (
                  <div key={msg.id} className="flex flex-col items-end gap-1 animate-bubble">
                    {isEditingThis && msg.nodeId ? (
                      <div className="w-full max-w-[78%] rounded-2xl border border-[var(--accent)]/50 bg-[var(--bg-surface)] p-3 space-y-2 shadow-[var(--shadow-card)]">
                        <textarea
                          rows={3}
                          value={editDraft}
                          onChange={(e) => setEditDraft(e.target.value)}
                          className="w-full resize-y rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-2.5 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                        />
                        <div className="flex items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => setEditingNodeId(null)}
                            className="h-7 px-3 rounded-full border border-[var(--border-warm)] text-[11.5px] text-[var(--text-secondary)] cursor-pointer"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            disabled={treeBusy || !editDraft.trim()}
                            onClick={() =>
                              void runTreeAction(async () => {
                                await onEditNode(msg.nodeId!, editDraft.trim(), true);
                                setEditingNodeId(null);
                              })
                            }
                            className="h-7 px-3 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium cursor-pointer disabled:opacity-40"
                          >
                            保存并重新生成分支
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="max-w-[78%] rounded-2xl rounded-tr-sm bg-[var(--bg-bubble-user)] px-4 py-2.5 text-[14.5px] leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap">
                        {msg.bubbles.join('\n')}
                      </div>
                    )}

                    {showTreeActions && msg.nodeId && !isEditingThis && (
                      <div className="flex items-center gap-2 pr-1 text-[11px] text-[var(--text-muted)]">
                        {siblings.length > 1 && curSiblingPos >= 0 && (
                          <span className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5">
                            <button
                              type="button"
                              disabled={treeBusy}
                              onClick={() => {
                                const target =
                                  siblings[(curSiblingPos - 1 + siblings.length) % siblings.length];
                                void runTreeAction(() =>
                                  onSwipeSwitch(msg.nodeId!, target.swipe_index)
                                );
                              }}
                              className="hover:text-[var(--accent)] cursor-pointer"
                            >
                              <ChevronLeft className="h-3 w-3" />
                            </button>
                            <span className="font-mono">
                              {curSiblingPos + 1}/{siblings.length}
                            </span>
                            <button
                              type="button"
                              disabled={treeBusy}
                              onClick={() => {
                                const target = siblings[(curSiblingPos + 1) % siblings.length];
                                void runTreeAction(() =>
                                  onSwipeSwitch(msg.nodeId!, target.swipe_index)
                                );
                              }}
                              className="hover:text-[var(--accent)] cursor-pointer"
                            >
                              <ChevronRight className="h-3 w-3" />
                            </button>
                          </span>
                        )}
                        <button
                          type="button"
                          disabled={treeBusy}
                          onClick={() => {
                            setEditingNodeId(msg.nodeId!);
                            setEditDraft(msg.bubbles.join('\n'));
                          }}
                          className="inline-flex items-center gap-1 hover:text-[var(--accent)] transition-colors cursor-pointer"
                        >
                          <Pencil className="h-3 w-3" />
                          编辑楼层
                        </button>
                      </div>
                    )}
                  </div>
                );
              }

              const canSwitchGreeting = Boolean(msg.isGreeting && greetings.length > 1);
              return (
                <div key={msg.id} className="flex items-start gap-3 animate-bubble">
                  <AvatarImg
                    api={api}
                    companionId={companion.companion_id}
                    displayName={companion.display_name}
                    avatar={companion.avatar}
                    presets={presets}
                    size="sm"
                    className="mt-0.5"
                  />
                  <div className="min-w-0 flex-1 space-y-2">
                    {isEditingThis && msg.nodeId ? (
                      <div className="max-w-[88%] rounded-2xl border border-[var(--accent)]/50 bg-[var(--bg-surface)] p-3 space-y-2 shadow-[var(--shadow-card)]">
                        <textarea
                          rows={4}
                          value={editDraft}
                          onChange={(e) => setEditDraft(e.target.value)}
                          className="w-full resize-y rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-2.5 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                        />
                        <div className="flex items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => setEditingNodeId(null)}
                            className="h-7 px-3 rounded-full border border-[var(--border-warm)] text-[11.5px] text-[var(--text-secondary)] cursor-pointer"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            disabled={treeBusy || !editDraft.trim()}
                            onClick={() =>
                              void runTreeAction(async () => {
                                await onEditNode(msg.nodeId!, editDraft.trim(), false);
                                setEditingNodeId(null);
                              })
                            }
                            className="h-7 px-3 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium cursor-pointer disabled:opacity-40"
                          >
                            保存修改
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="space-y-1.5">
                        {msg.bubbles.map((text, idx) => {
                          const isLastBubble = idx === msg.bubbles.length - 1;
                          const displayText = msg.displayBubbles?.[idx];
                          return (
                            <div
                              key={`${msg.id}_b_${idx}`}
                              className="inline-block max-w-[88%] rounded-2xl rounded-tl-sm border border-[var(--border-subtle)] bg-[var(--bg-bubble-assistant)] px-4 py-2.5 text-[14.5px] leading-relaxed text-[var(--text-primary)] shadow-[var(--shadow-card)]"
                            >
                              <RichMessageRenderer
                                rawContent={text}
                                displayContent={displayText}
                                mode={mode}
                                disabled={isGenerating || !wsConnected}
                                onQuickAction={(prompt) => {
                                  onSendMessage(prompt);
                                }}
                              />
                              {msg.streaming && isLastBubble && (
                                <span className="streaming-cursor" aria-hidden="true" />
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Subtle Memory Hint + RP Swipe/Edit/Branch Controls + Optional X-Ray */}
                    <div className="flex flex-wrap items-center gap-2.5">
                      {canSwitchGreeting && (
                        <div className="inline-flex items-center gap-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">
                          <button
                            type="button"
                            disabled={treeBusy}
                            onClick={() =>
                              void runTreeAction(() =>
                                onSelectGreeting(
                                  (activeGreetingIndex - 1 + greetings.length) % greetings.length
                                )
                              )
                            }
                            className="hover:text-[var(--accent)] cursor-pointer"
                          >
                            <ChevronLeft className="h-3 w-3" />
                          </button>
                          <span className="font-mono">
                            开场白 {activeGreetingIndex + 1}/{greetings.length}
                          </span>
                          <button
                            type="button"
                            disabled={treeBusy}
                            onClick={() =>
                              void runTreeAction(() =>
                                onSelectGreeting((activeGreetingIndex + 1) % greetings.length)
                              )
                            }
                            className="hover:text-[var(--accent)] cursor-pointer"
                          >
                            <ChevronRight className="h-3 w-3" />
                          </button>
                        </div>
                      )}

                      {showTreeActions && msg.nodeId && !msg.isGreeting && !isEditingThis && (
                        <div className="inline-flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                          {siblings.length > 1 && curSiblingPos >= 0 && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2 py-0.5 text-[var(--text-secondary)]">
                              <button
                                type="button"
                                disabled={treeBusy}
                                title="上一条 Swipe"
                                onClick={() => {
                                  const target =
                                    siblings[
                                      (curSiblingPos - 1 + siblings.length) % siblings.length
                                    ];
                                  void runTreeAction(() =>
                                    onSwipeSwitch(msg.nodeId!, target.swipe_index)
                                  );
                                }}
                                className="hover:text-[var(--accent)] cursor-pointer"
                              >
                                <ChevronLeft className="h-3 w-3" />
                              </button>
                              <span className="font-mono">
                                {curSiblingPos + 1}/{siblings.length}
                              </span>
                              <button
                                type="button"
                                disabled={treeBusy}
                                title="下一条 Swipe"
                                onClick={() => {
                                  const target = siblings[(curSiblingPos + 1) % siblings.length];
                                  void runTreeAction(() =>
                                    onSwipeSwitch(msg.nodeId!, target.swipe_index)
                                  );
                                }}
                                className="hover:text-[var(--accent)] cursor-pointer"
                              >
                                <ChevronRight className="h-3 w-3" />
                              </button>
                            </span>
                          )}

                          <button
                            type="button"
                            disabled={treeBusy || isGenerating}
                            onClick={() =>
                              void runTreeAction(() => onSwipeRegenerate(msg.nodeId!))
                            }
                            className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors cursor-pointer disabled:opacity-40"
                          >
                            <RefreshCw className="h-3 w-3" />
                            重生成
                          </button>

                          <button
                            type="button"
                            disabled={treeBusy}
                            onClick={() => {
                              setEditingNodeId(msg.nodeId!);
                              setEditDraft(msg.bubbles.join('\n\n'));
                            }}
                            className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors cursor-pointer"
                          >
                            <Pencil className="h-3 w-3" />
                            编辑
                          </button>

                          {msgIdx < messages.length - 1 && (
                            <button
                              type="button"
                              disabled={treeBusy}
                              onClick={() =>
                                void runTreeAction(() => onActivateBranch(msg.nodeId!))
                              }
                              className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors cursor-pointer"
                            >
                              <GitBranch className="h-3 w-3" />
                              回溯到此分支
                            </button>
                          )}
                        </div>
                      )}

                      {msg.recalledNotes && msg.recalledNotes.length > 0 && (
                        <RecalledHint
                          notes={msg.recalledNotes}
                          onCorrect={onCorrectRecalledMemory}
                        />
                      )}
                      {devMode && msg.turnId && (
                        <button
                          type="button"
                          onClick={() => onInspectTurn(msg.turnId!)}
                          className="mt-1 inline-flex items-center gap-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors cursor-pointer"
                        >
                          <Search className="h-3 w-3" />
                          X-Ray 透视
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}

          {/* Soft Inline Tool Confirmation Cards (HITL) */}
          {pendingTools
            .filter((t) => t.status === 'pending')
            .map((tool) => (
              <div
                key={tool.call_id}
                className="mx-auto max-w-lg rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-card)] animate-bubble"
              >
                <div className="flex items-start gap-3">
                  <div className="h-8 w-8 rounded-full bg-[var(--amber-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
                    <UserRound className="h-4 w-4" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-[13.5px] font-medium text-[var(--text-primary)]">
                      {companion.display_name} 请求执行操作：{tool.tool_name}
                    </div>
                    {tool.detail && (
                      <p className="mt-1 text-[12.5px] text-[var(--text-secondary)] break-words">
                        {tool.detail}
                      </p>
                    )}
                    <div className="mt-3 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onToolDecision(tool.call_id, true)}
                        className="rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-fg)] px-4 py-1.5 text-[12.5px] font-medium cursor-pointer"
                      >
                        允许
                      </button>
                      <button
                        type="button"
                        onClick={() => onToolDecision(tool.call_id, false)}
                        className="rounded-full border border-[var(--border-warm)] hover:bg-[var(--bg-surface-soft)] text-[var(--text-secondary)] px-4 py-1.5 text-[12.5px] font-medium cursor-pointer"
                      >
                        取消
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            ))}

          {/* Gentle Typing Indicator (shown while waiting for first streamed token) */}
          {isGenerating && !messages.some((m) => m.role === 'assistant' && m.streaming && m.bubbles.some((b) => b.length > 0)) && (
            <div className="flex items-center gap-2.5 text-[13px] text-[var(--text-muted)] pl-11 animate-bubble">
              <span>{companion.display_name}正在输入</span>
              <span className="inline-flex items-center gap-1">
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent)] typing-dot" />
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent)] typing-dot" />
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent)] typing-dot" />
              </span>
            </div>
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      {/* Clean Rounded Bottom Composer */}
      <div className="shrink-0 px-4 sm:px-6 pb-5 pt-2 bg-gradient-to-t from-[var(--bg-page)] via-[var(--bg-page)] to-transparent">
        <div className="mx-auto max-w-3xl">
          <div className="rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-surface)] shadow-[var(--shadow-card)] focus-within:border-[var(--accent)]/60 transition-colors p-3">
            <textarea
              ref={textareaRef}
              rows={1}
              value={draft}
              disabled={!wsConnected}
              onChange={(e) => {
                setDraft(e.target.value);
                e.target.style.height = 'auto';
                e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`;
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  handleSubmit();
                }
              }}
              placeholder={
                wsConnected
                  ? mode === 'writing'
                    ? `和 ${companion.display_name} 一起写点什么…（Enter 发送，Shift+Enter 换行）`
                    : `跟 ${companion.display_name} 说点什么…（Enter 发送，Shift+Enter 换行）`
                  : connectionStatus === 'connecting' ? '正在连接本地引擎…' : '本地引擎连接已断开'
              }
              className="w-full resize-none bg-transparent text-[14.5px] leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] outline-none max-h-40 px-1"
            />
            <div className="mt-2 flex items-center justify-between">
              <div className="text-[11.5px] text-[var(--text-muted)] px-1">
                {connectionStatus === 'disconnected' ? (
                  <button type="button" onClick={onReconnect} className="text-[var(--accent)] cursor-pointer">
                    重新连接
                  </button>
                ) : mode === 'writing' || mode === 'rp'
                  ? '故事草稿独立存放，不混入日常回忆'
                  : '支持连续发多条短消息'}
              </div>
              <div className="flex items-center gap-2">
                {isGenerating && (
                  <button
                    type="button"
                    onClick={onInterrupt}
                    className="h-8 px-3 rounded-full border border-[var(--border-warm)] hover:bg-[var(--rose-soft)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center gap-1.5 transition-colors cursor-pointer"
                  >
                    <Square className="h-3 w-3 fill-current" />
                    停止
                  </button>
                )}
                <button
                  type="button"
                  disabled={!draft.trim() || !wsConnected}
                  onClick={handleSubmit}
                  aria-label="发送消息"
                  className="h-8 w-8 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-35 disabled:cursor-not-allowed text-[var(--accent-fg)] flex items-center justify-center transition-colors cursor-pointer"
                >
                  <ArrowUp className="h-4 w-4" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}
