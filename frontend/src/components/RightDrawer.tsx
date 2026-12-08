import {
  BookHeart,
  Camera,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  FileText,
  HeartHandshake,
  Lock,
  MoonStar,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type {
  AvatarPreset,
  CompanionProfile,
  DrawerTab,
  InteractionMode,
  MemoryItem,
  SpeakingExample,
  UserNotesWall,
  WorkspaceSummary,
} from '../types';
import { AvatarImg } from './AvatarImg';

function editedFields<T, Key extends keyof T>(previous: T, next: T, keys: readonly Key[]) {
  const edits: Partial<Pick<T, Key>> = {};
  for (const key of keys) {
    if (JSON.stringify(previous[key]) !== JSON.stringify(next[key])) {
      edits[key] = next[key];
    }
  }
  return edits;
}

interface RightDrawerProps {
  api: CompanionApiClient;
  open: boolean;
  activeTab: DrawerTab;
  onSelectTab: (tab: DrawerTab) => void;
  onClose: () => void;
  companionId: string;
  mode: InteractionMode;
  presets: AvatarPreset[];
  devMode: boolean;
  activeWorkspaceId: string;
  onChangeWorkspaceId: (wsId: string) => void;
  onProfileChanged: () => void;
  onNotify: (msg: string) => void;
}

const SUGGESTED_TRAITS = [
  '温柔细心',
  '爱吐槽',
  '夜猫子',
  '有点小傲娇',
  '松弛幽默',
  '理性敏锐',
  '嘴硬心软',
  '爱喝热茶',
  '文艺感',
  '脑洞大',
];

function formatFriendlyDate(iso: string | undefined): string {
  if (!iso) return '最近';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

function NoteCardSection({
  title,
  emoji,
  bgClass,
  items,
  placeholder,
  onChange,
}: {
  title: string;
  emoji: string;
  bgClass: string;
  items: string[];
  placeholder: string;
  onChange: (next: string[]) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [newText, setNewText] = useState('');
  const [editIdx, setEditIdx] = useState<number | null>(null);
  const [editText, setEditText] = useState('');

  const addItem = () => {
    const clean = newText.trim();
    if (!clean) return;
    onChange([...items, clean]);
    setNewText('');
    setAdding(false);
  };

  const commitEdit = (idx: number) => {
    const clean = editText.trim();
    if (!clean) {
      onChange(items.filter((_, i) => i !== idx));
    } else {
      onChange(items.map((v, i) => (i === idx ? clean : v)));
    }
    setEditIdx(null);
  };

  return (
    <div className={`rounded-2xl border border-[var(--border-subtle)] p-4 space-y-2.5 ${bgClass}`}>
      <div className="flex items-center justify-between">
        <div className="text-[13px] font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
          <span>{emoji}</span>
          <span>{title}</span>
        </div>
        <span className="text-[11px] text-[var(--text-muted)]">{items.length} 条</span>
      </div>

      <div className="space-y-1.5">
        {items.length === 0 && !adding && (
          <div className="text-[12px] text-[var(--text-muted)] py-1">还没有记下来，点下方补充一句吧</div>
        )}
        {items.map((item, idx) => (
          <div
            key={`${title}_${idx}`}
            className="group rounded-xl bg-[var(--bg-surface)]/90 border border-[var(--border-subtle)] px-3 py-2 text-[13px] text-[var(--text-primary)]"
          >
            {editIdx === idx ? (
              <div className="flex items-center gap-1.5">
                <input
                  autoFocus
                  value={editText}
                  onChange={(e) => setEditText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') commitEdit(idx);
                    if (e.key === 'Escape') setEditIdx(null);
                  }}
                  className="flex-1 bg-transparent outline-none text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => commitEdit(idx)}
                  className="text-[var(--accent)] p-1 cursor-pointer"
                >
                  <Check className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <div className="flex items-start justify-between gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setEditIdx(idx);
                    setEditText(item);
                  }}
                  className="text-left flex-1 leading-relaxed cursor-pointer hover:text-[var(--accent)] transition-colors"
                >
                  {item}
                </button>
                <button
                  type="button"
                  onClick={() => onChange(items.filter((_, i) => i !== idx))}
                  aria-label="删除便签"
                  className="opacity-40 group-hover:opacity-100 text-[var(--text-muted)] hover:text-[#B94A48] p-0.5 cursor-pointer transition-opacity"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>
        ))}

        {adding ? (
          <div className="flex items-center gap-1.5 rounded-xl bg-[var(--bg-surface)] border border-[var(--accent)]/60 px-3 py-1.5">
            <input
              autoFocus
              value={newText}
              onChange={(e) => setNewText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') addItem();
                if (e.key === 'Escape') setAdding(false);
              }}
              placeholder={placeholder}
              className="flex-1 bg-transparent text-[13px] text-[var(--text-primary)] outline-none"
            />
            <button
              type="button"
              onClick={addItem}
              className="text-[12px] font-medium text-[var(--accent)] px-1.5 cursor-pointer"
            >
              添加
            </button>
            <button
              type="button"
              onClick={() => setAdding(false)}
              className="text-[var(--text-muted)] p-0.5 cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="inline-flex items-center gap-1 text-[12px] font-medium text-[var(--text-secondary)] hover:text-[var(--accent)] pt-1 cursor-pointer transition-colors"
          >
            <Plus className="h-3.5 w-3.5" />
            记一笔
          </button>
        )}
      </div>
    </div>
  );
}

export function RightDrawer({
  api,
  open,
  activeTab,
  onSelectTab,
  onClose,
  companionId,
  mode,
  presets,
  devMode,
  activeWorkspaceId,
  onChangeWorkspaceId,
  onProfileChanged,
  onNotify,
}: RightDrawerProps) {
  const [profile, setProfile] = useState<CompanionProfile | null>(null);
  const savedProfile = useRef<CompanionProfile | null>(null);
  const [savingProfile, setSavingProfile] = useState(false);
  const [customTagInput, setCustomTagInput] = useState('');
  const [showBackstory, setShowBackstory] = useState(false);
  const [showPresetPicker, setShowPresetPicker] = useState(false);
  const avatarFileRef = useRef<HTMLInputElement | null>(null);

  // Raw Markdown toggles (Developer Mode only)
  const [rawMode, setRawMode] = useState<'none' | 'soul' | 'voice_anchors' | 'user' | 'memory'>(
    'none'
  );
  const [rawContent, setRawContent] = useState('');

  // Memories state
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [memQuery, setMemQuery] = useState('');
  const [memStatus, setMemStatus] = useState('active');
  const [editingMemId, setEditingMemId] = useState<string | null>(null);
  const [editingMemText, setEditingMemText] = useState('');
  const [dreamReport, setDreamReport] = useState<string | null>(null);

  // Workspace state
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [wsId, setWsId] = useState(activeWorkspaceId || 'story_01');
  const [docName, setDocName] = useState('canon_sheet.md');
  const [loadedDoc, setLoadedDoc] = useState<{
    workspaceId: string;
    name: string;
    content: string;
  } | null>(null);
  const docRequest = useRef(0);
  const currentDoc = loadedDoc?.workspaceId === wsId && loadedDoc.name === docName.trim()
    ? loadedDoc
    : null;
  const [savingDoc, setSavingDoc] = useState(false);
  const [newWsInput, setNewWsInput] = useState('');

  const loadProfile = async () => {
    try {
      const p = await api.getProfile(companionId);
      savedProfile.current = p;
      setProfile(p);
    } catch {
      // ignore
    }
  };

  const loadMemories = async (q = memQuery, status = devMode ? memStatus : 'active') => {
    try {
      const list = await api.listMemories(companionId, { q, status, scope: 'character' });
      setMemories(list);
    } catch {
      setMemories([]);
    }
  };

  const loadWorkspaceDoc = async (workspaceId: string, name: string, emptyContent = '') => {
    const request = ++docRequest.current;
    try {
      const content = await api.readWorkspaceDoc(companionId, workspaceId, name);
      if (request === docRequest.current) {
        setLoadedDoc({ workspaceId, name, content: content || emptyContent });
      }
    } catch (err) {
      if (request === docRequest.current) {
        onNotify(err instanceof Error ? err.message : '读取稿纸失败');
      }
    }
  };

  const selectWorkspace = (workspaceId: string, docs?: string[], emptyContent?: string) => {
    const name = docs?.includes(docName.trim()) ? docName.trim() : docs?.[0] || 'canon_sheet.md';
    setWsId(workspaceId);
    setDocName(name);
    setLoadedDoc(null);
    onChangeWorkspaceId(workspaceId);
    void loadWorkspaceDoc(workspaceId, name, emptyContent);
  };

  useEffect(() => {
    if (!open || !companionId) return;
    setRawMode('none');
    void loadProfile();
    if (activeTab === 'memories') void loadMemories();
  }, [open, companionId, activeTab]);

  useEffect(() => {
    if (!open || activeTab !== 'workspace') return;
    const request = ++docRequest.current;
    setLoadedDoc(null);
    api.listWorkspaces(companionId)
      .then((list) => {
        if (request !== docRequest.current) return;
        setWorkspaces(list);
        const target = activeWorkspaceId || list[0]?.workspace_id || 'story_01';
        selectWorkspace(target, list.find((workspace) => workspace.workspace_id === target)?.docs);
      })
      .catch((err) => {
        if (request === docRequest.current) {
          onNotify(err instanceof Error ? err.message : '读取故事空间失败');
        }
      });
    return () => {
      docRequest.current++;
    };
  }, [api, open, companionId, activeTab]);

  useEffect(() => {
    if (!devMode) setRawMode('none');
  }, [devMode]);

  if (!open) return null;

  const openRawEditor = async (kind: 'soul' | 'voice_anchors' | 'user' | 'memory') => {
    const text = await api.getHotFile(companionId, kind);
    setRawContent(text);
    setRawMode(kind);
  };

  const saveRawEditor = async () => {
    if (rawMode === 'none') return;
    await api.saveHotFile(companionId, rawMode, rawContent);
    onNotify('已保存 Markdown 并同步本地索引');
    setRawMode('none');
    await loadProfile();
    onProfileChanged();
  };

  const saveProfile = async (nextProfile: CompanionProfile) => {
    const previous = savedProfile.current;
    if (!previous || previous.companion_id !== companionId) return;
    const edits = editedFields(previous, nextProfile, [
      'display_name', 'tagline', 'personality_tags', 'speaking_examples', 'backstory',
    ]);
    const notes = editedFields(previous.user_notes, nextProfile.user_notes, [
      'call_name', 'likes_habits', 'recent_focus', 'boundaries',
    ]);
    setSavingProfile(true);
    try {
      const saved = await api.updateProfile(companionId, {
        ...edits,
        user_notes: Object.keys(notes).length ? notes : undefined,
      });
      savedProfile.current = saved;
      setProfile(saved);
      onProfileChanged();
      onNotify('已保存更新');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleUploadAvatar = async (file: File) => {
    try {
      const av = await api.uploadAvatar(companionId, file);
      setProfile((prev) => (prev ? { ...prev, avatar: av } : prev));
      onProfileChanged();
      onNotify('头像已更新');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '上传头像失败');
    }
  };

  const handlePickPreset = async (presetId: string) => {
    try {
      const av = await api.setPresetAvatar(companionId, presetId);
      setProfile((prev) => (prev ? { ...prev, avatar: av } : prev));
      setShowPresetPicker(false);
      onProfileChanged();
      onNotify('已切换预设头像');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '切换失败');
    }
  };

  const handleResetAvatar = async () => {
    const av = await api.resetAvatar(companionId);
    setProfile((prev) => (prev ? { ...prev, avatar: av } : prev));
    onProfileChanged();
    onNotify('已恢复默认头像');
  };

  const updateNotes = (updater: (prev: UserNotesWall) => UserNotesWall) => {
    if (!profile) return;
    const updated: CompanionProfile = {
      ...profile,
      user_notes: updater(profile.user_notes),
    };
    setProfile(updated);
    void saveProfile(updated);
  };

  const toggleTag = (tag: string) => {
    if (!profile) return;
    const exists = profile.personality_tags.includes(tag);
    const nextTags = exists
      ? profile.personality_tags.filter((t) => t !== tag)
      : [...profile.personality_tags, tag];
    setProfile({ ...profile, personality_tags: nextTags });
  };

  const addCustomTag = () => {
    if (!profile) return;
    const clean = customTagInput.trim();
    if (!clean) return;
    if (!profile.personality_tags.includes(clean)) {
      setProfile({ ...profile, personality_tags: [...profile.personality_tags, clean] });
    }
    setCustomTagInput('');
  };

  const updateExample = (idx: number, field: keyof SpeakingExample, value: string) => {
    if (!profile) return;
    const next = profile.speaking_examples.map((ex, i) =>
      i === idx ? { ...ex, [field]: value } : ex
    );
    setProfile({ ...profile, speaking_examples: next });
  };

  const tabs: Array<{ id: DrawerTab; label: string; icon: typeof Sparkles }> = [
    { id: 'profile', label: '小档案', icon: Sparkles },
    { id: 'notes', label: '眼中的你', icon: HeartHandshake },
    { id: 'memories', label: '回忆本', icon: BookHeart },
    ...(mode === 'rp' || mode === 'writing'
      ? [{ id: 'workspace' as const, label: '故事稿纸', icon: FileText }]
      : []),
  ];

  return (
    <aside className="absolute inset-y-0 right-0 min-[1200px]:static w-full sm:w-[430px] max-w-[92vw] h-full shrink-0 border-l border-[var(--border-warm)] bg-[var(--bg-surface)] flex flex-col animate-drawer z-20 shadow-[var(--shadow-float)] min-[1200px]:shadow-none">
      {/* Drawer Header */}
      <div className="h-14 px-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
        <div className="flex items-center gap-1 overflow-x-auto">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => {
                  setRawMode('none');
                  onSelectTab(tab.id);
                }}
                className={`px-3 py-1.5 rounded-full text-[12.5px] font-medium flex items-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer ${
                  active
                    ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)]'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="收起抽屉"
          className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer shrink-0"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Raw Markdown Mode (Only available in Developer Mode) */}
      {devMode && rawMode !== 'none' ? (
        <div className="flex-1 flex flex-col p-4 gap-3 overflow-hidden">
          <div className="flex items-center justify-between">
            <div className="text-[13px] font-medium text-[var(--text-primary)] flex items-center gap-1.5">
              <Code2 className="h-4 w-4 text-[var(--accent)]" />
              原始 Markdown：{rawMode.toUpperCase()}.md
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setRawMode('none')}
                className="px-2.5 py-1 rounded-lg text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)] cursor-pointer"
              >
                返回卡片
              </button>
              <button
                type="button"
                onClick={() => void saveRawEditor()}
                className="px-3 py-1 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium cursor-pointer"
              >
                保存并同步
              </button>
            </div>
          </div>
          <textarea
            value={rawContent}
            onChange={(e) => setRawContent(e.target.value)}
            spellCheck={false}
            className="flex-1 w-full rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-3.5 font-mono text-[12.5px] leading-relaxed text-[var(--text-primary)] outline-none resize-none"
          />
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {/* TAB 1: TA 的小档案 */}
          {activeTab === 'profile' && profile && (
            <>
              {/* Avatar & Basic Info Card */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-4">
                <div className="flex items-center gap-4">
                  <div className="relative group">
                    <AvatarImg
                      api={api}
                      companionId={companionId}
                      displayName={profile.display_name}
                      avatar={profile.avatar}
                      presets={presets}
                      size="xl"
                    />
                    <button
                      type="button"
                      onClick={() => avatarFileRef.current?.click()}
                      title="上传自定义头像"
                      className="absolute inset-0 rounded-full bg-black/45 opacity-0 group-hover:opacity-100 text-white flex items-center justify-center transition-opacity cursor-pointer"
                    >
                      <Camera className="h-5 w-5" />
                    </button>
                    <input
                      ref={avatarFileRef}
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      className="hidden"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) void handleUploadAvatar(file);
                        e.target.value = '';
                      }}
                    />
                  </div>

                  <div className="flex-1 min-w-0 space-y-2">
                    <input
                      value={profile.display_name}
                      onChange={(e) =>
                        setProfile({ ...profile, display_name: e.target.value })
                      }
                      placeholder="TA 的昵称"
                      className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1.5 text-[15px] font-semibold text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                    />
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => avatarFileRef.current?.click()}
                        className="px-2.5 py-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[11.5px] text-[var(--text-secondary)] cursor-pointer"
                      >
                        换一张图片
                      </button>
                      <button
                        type="button"
                        onClick={() => setShowPresetPicker((v) => !v)}
                        className="px-2.5 py-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[11.5px] text-[var(--text-secondary)] cursor-pointer"
                      >
                        选内置插画
                      </button>
                      {profile.avatar.kind !== 'default' && (
                        <button
                          type="button"
                          onClick={() => void handleResetAvatar()}
                          title="恢复默认头像"
                          className="p-1 rounded-full text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>

                {showPresetPicker && (
                  <div className="grid grid-cols-3 gap-2 pt-1 animate-bubble">
                    {presets.map((p) => (
                      <button
                        key={p.preset_id}
                        type="button"
                        onClick={() => void handlePickPreset(p.preset_id)}
                        className={`rounded-xl border p-2 flex flex-col items-center gap-1.5 transition-all cursor-pointer ${
                          profile.avatar.preset_id === p.preset_id
                            ? 'border-[var(--accent)] bg-[var(--accent-soft)]/50'
                            : 'border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--accent)]/50'
                        }`}
                      >
                        <img
                          src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(p.svg)}`}
                          alt={p.label}
                          className="h-11 w-11 rounded-full"
                        />
                        <span className="text-[11px] text-[var(--text-secondary)]">{p.label}</span>
                      </button>
                    ))}
                  </div>
                )}

                <div className="grid grid-cols-1 gap-2.5">
                  <div>
                    <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">
                      一句话简介
                    </label>
                    <input
                      value={profile.tagline}
                      onChange={(e) => setProfile({ ...profile, tagline: e.target.value })}
                      placeholder="例如：温和真诚、爱喝热茶的老朋友"
                      className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                    />
                  </div>
                  <div>
                    <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">
                      TA 平时怎么称呼你
                    </label>
                    <input
                      value={profile.user_notes.call_name}
                      onChange={(e) =>
                        setProfile({
                          ...profile,
                          user_notes: { ...profile.user_notes, call_name: e.target.value },
                        })
                      }
                      placeholder="例如：阿宁"
                      className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                    />
                  </div>
                </div>
              </div>

              {/* Personality Pill Tags */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                  性格标签
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {profile.personality_tags.map((tag) => (
                    <span
                      key={tag}
                      className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] px-3 py-1 text-[12px] font-medium"
                    >
                      {tag}
                      <button
                        type="button"
                        onClick={() => toggleTag(tag)}
                        className="hover:opacity-75 cursor-pointer"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {SUGGESTED_TRAITS.filter((t) => !profile.personality_tags.includes(t)).map(
                    (tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => toggleTag(tag)}
                        className="rounded-full border border-dashed border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] px-2.5 py-0.5 text-[11.5px] text-[var(--text-secondary)] cursor-pointer transition-colors"
                      >
                        + {tag}
                      </button>
                    )
                  )}
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <input
                    value={customTagInput}
                    onChange={(e) => setCustomTagInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        addCustomTag();
                      }
                    }}
                    placeholder="添加自定义小标签…"
                    className="flex-1 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  />
                  <button
                    type="button"
                    onClick={addCustomTag}
                    className="h-8 px-3 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[12px] text-[var(--text-primary)] cursor-pointer"
                  >
                    添加
                  </button>
                </div>
              </div>

              {/* Speaking Style Example Bubbles */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                    说话风格示例
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setProfile({
                        ...profile,
                        speaking_examples: [
                          ...profile.speaking_examples,
                          { user: '', assistant: '' },
                        ],
                      })
                    }
                    className="inline-flex items-center gap-1 text-[12px] text-[var(--accent)] hover:underline cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    加一组对话
                  </button>
                </div>
                <div className="space-y-3">
                  {profile.speaking_examples.map((ex, idx) => (
                    <div
                      key={`ex_${idx}`}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 space-y-2 relative group"
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setProfile({
                            ...profile,
                            speaking_examples: profile.speaking_examples.filter((_, i) => i !== idx),
                          })
                        }
                        className="absolute right-2 top-2 opacity-40 group-hover:opacity-100 text-[var(--text-muted)] hover:text-[#B94A48] cursor-pointer"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                      <div className="flex justify-end pr-4">
                        <input
                          value={ex.user}
                          onChange={(e) => updateExample(idx, 'user', e.target.value)}
                          placeholder="你说的一句话…"
                          className="w-[88%] rounded-xl rounded-tr-xs bg-[var(--bg-bubble-user)] px-3 py-1.5 text-[12.5px] text-[var(--text-primary)] outline-none"
                        />
                      </div>
                      <div className="flex justify-start">
                        <textarea
                          rows={2}
                          value={ex.assistant}
                          onChange={(e) => updateExample(idx, 'assistant', e.target.value)}
                          placeholder={`${profile.display_name}会怎么回复…`}
                          className="w-[92%] rounded-xl rounded-tl-xs border border-[var(--border-warm)] bg-[var(--bg-page)] px-3 py-1.5 text-[12.5px] text-[var(--text-primary)] outline-none resize-none"
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Collapsible Backstory */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4">
                <button
                  type="button"
                  onClick={() => setShowBackstory((v) => !v)}
                  className="w-full flex items-center justify-between text-[13px] font-semibold text-[var(--text-primary)] cursor-pointer"
                >
                  <span>背景故事与设定</span>
                  {showBackstory ? (
                    <ChevronDown className="h-4 w-4 text-[var(--text-muted)]" />
                  ) : (
                    <ChevronRight className="h-4 w-4 text-[var(--text-muted)]" />
                  )}
                </button>
                {showBackstory && (
                  <textarea
                    rows={4}
                    value={profile.backstory}
                    onChange={(e) => setProfile({ ...profile, backstory: e.target.value })}
                    placeholder="写一点 TA 的生活背景、职业或相处场景（可选）…"
                    className="mt-3 w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] p-3 text-[13px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  />
                )}
              </div>

              {/* Save Action + Dev Mode Raw Markdown Links */}
              <div className="flex items-center justify-between gap-2 pt-1">
                {devMode ? (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void openRawEditor('soul')}
                      className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--accent)] flex items-center gap-1 cursor-pointer"
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      SOUL.md
                    </button>
                    <button
                      type="button"
                      onClick={() => void openRawEditor('voice_anchors')}
                      className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--accent)] flex items-center gap-1 cursor-pointer"
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      口吻锚点
                    </button>
                  </div>
                ) : (
                  <div />
                )}
                <button
                  type="button"
                  disabled={savingProfile}
                  onClick={() => void saveProfile(profile)}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-[var(--accent-fg)] px-5 py-2 text-[13px] font-medium cursor-pointer"
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingProfile ? '保存中…' : '保存档案'}
                </button>
              </div>
            </>
          )}

          {/* TAB 2: TA 眼中的你（印象便签墙） */}
          {activeTab === 'notes' && profile && (
            <>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4">
                <label className="block text-[13px] font-semibold text-[var(--text-primary)] mb-2">
                  🏷️ TA 怎么称呼你
                </label>
                <div className="flex items-center gap-2">
                  <input
                    value={profile.user_notes.call_name}
                    onChange={(e) =>
                      setProfile({
                        ...profile,
                        user_notes: { ...profile.user_notes, call_name: e.target.value },
                      })
                    }
                    placeholder="例如：阿宁"
                    className="flex-1 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-2 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  />
                  <button
                    type="button"
                    onClick={() => void saveProfile(profile)}
                    className="px-3.5 py-2 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] text-[12.5px] font-medium cursor-pointer"
                  >
                    保存
                  </button>
                </div>
              </div>

              <NoteCardSection
                title="你的喜好与习惯"
                emoji="☕"
                bgClass="bg-[var(--amber-soft)]/50"
                items={profile.user_notes.likes_habits}
                placeholder="例如：喜欢喝燕麦拿铁、晚上十点后爱聊天"
                onChange={(next) => updateNotes((p) => ({ ...p, likes_habits: next }))}
              />

              <NoteCardSection
                title="最近在忙的事"
                emoji="📌"
                bgClass="bg-[var(--sage-soft)]/60"
                items={profile.user_notes.recent_focus}
                placeholder="例如：准备下周汇报、学弹吉他"
                onChange={(next) => updateNotes((p) => ({ ...p, recent_focus: next }))}
              />

              <NoteCardSection
                title="不想被提起的小雷区"
                emoji="🫧"
                bgClass="bg-[var(--rose-soft)]/60"
                items={profile.user_notes.boundaries}
                placeholder="例如：不要说教、别提工作 KPI"
                onChange={(next) => updateNotes((p) => ({ ...p, boundaries: next }))}
              />

              {devMode && (
                <div className="pt-1">
                  <button
                    type="button"
                    onClick={() => void openRawEditor('user')}
                    className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--accent)] flex items-center gap-1 cursor-pointer"
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    查看原始 USER.md
                  </button>
                </div>
              )}
            </>
          )}

          {/* TAB 3: 我们的回忆本 */}
          {activeTab === 'memories' && (
            <>
              <div className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Search className="h-4 w-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    value={memQuery}
                    onChange={(e) => setMemQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void loadMemories(memQuery);
                    }}
                    placeholder="搜一搜我们聊过什么…"
                    className="w-full rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] pl-9 pr-3.5 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  />
                </div>
                {devMode && (
                  <select
                    value={memStatus}
                    onChange={(e) => {
                      setMemStatus(e.target.value);
                      void loadMemories(memQuery, e.target.value);
                    }}
                    className="rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] px-2.5 py-2 text-[12px] text-[var(--text-secondary)] outline-none"
                  >
                    <option value="active">当前有效</option>
                    <option value="conflict">待确认</option>
                    <option value="superseded">历史改写</option>
                    <option value="retracted">已忘掉</option>
                    <option value="">全部</option>
                  </select>
                )}
                <button
                  type="button"
                  onClick={() => void loadMemories()}
                  className="h-9 px-3.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] text-[12.5px] text-[var(--text-primary)] cursor-pointer"
                >
                  搜索
                </button>
              </div>

              {devMode && (
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-3 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      const rep = await api.runAutoDream(companionId);
                      setDreamReport(JSON.stringify(rep, null, 2));
                      onNotify('Auto Dream 整理完成');
                      void loadMemories();
                    }}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] px-3 py-1 text-[12px] font-medium cursor-pointer"
                  >
                    <MoonStar className="h-3.5 w-3.5" />
                    立即执行 Auto Dream
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.rebuildIndex(companionId);
                      onNotify('SQLite 索引重建完成');
                    }}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1 text-[12px] text-[var(--text-secondary)] cursor-pointer"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    重建索引
                  </button>
                  <button
                    type="button"
                    onClick={() => void openRawEditor('memory')}
                    className="inline-flex items-center gap-1 text-[12px] text-[var(--text-muted)] hover:text-[var(--accent)] ml-auto cursor-pointer"
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    MEMORY.md
                  </button>
                  {dreamReport && (
                    <pre className="w-full mt-2 rounded-xl bg-[var(--bg-surface)] p-2.5 text-[11px] overflow-x-auto border border-[var(--border-subtle)]">
                      {dreamReport}
                    </pre>
                  )}
                </div>
              )}

              <div className="space-y-3">
                {memories.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-[var(--border-warm)] p-8 text-center text-[13px] text-[var(--text-muted)] leading-relaxed">
                    回忆本还空着呢，多聊几次天，TA 会把重要的小事和约定悄悄记在这里。
                  </div>
                ) : (
                  memories.map((mem) => {
                    const isPromise = mem.category === 'promise';
                    return (
                      <div
                        key={mem.id}
                        className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-2.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="rounded-full bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-2.5 py-0.5 text-[11px] text-[var(--text-muted)]">
                              {formatFriendlyDate(mem.event_time || mem.recorded_at || mem.created_at)}
                            </span>
                            {isPromise && (
                              <span className="rounded-full bg-[var(--amber-soft)] text-[var(--accent)] px-2.5 py-0.5 text-[11px] font-medium">
                                约定
                              </span>
                            )}
                          </div>
                          {devMode && (
                            <span className="text-[10.5px] font-mono text-[var(--text-muted)]">
                              {mem.status}
                            </span>
                          )}
                        </div>

                        {editingMemId === mem.id ? (
                          <div className="space-y-2">
                            <textarea
                              rows={2}
                              value={editingMemText}
                              onChange={(e) => setEditingMemText(e.target.value)}
                              className="w-full rounded-xl border border-[var(--accent)] bg-[var(--bg-surface)] p-2.5 text-[13px] text-[var(--text-primary)] outline-none"
                            />
                            <div className="flex items-center justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => setEditingMemId(null)}
                                className="px-3 py-1 rounded-full text-[12px] text-[var(--text-muted)] cursor-pointer"
                              >
                                取消
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  if (!editingMemText.trim()) return;
                                  await api.editMemory(companionId, mem.id, editingMemText.trim());
                                  setEditingMemId(null);
                                  onNotify('已更正这条回忆');
                                  void loadMemories();
                                }}
                                className="px-3.5 py-1 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium cursor-pointer"
                              >
                                保存更正
                              </button>
                            </div>
                          </div>
                        ) : (
                          <>
                            <p className="text-[13.5px] leading-relaxed text-[var(--text-primary)]">
                              {mem.content}
                            </p>
                            {mem.persona_note && (
                              <p className="text-[12px] italic text-[var(--text-muted)]">
                                “{mem.persona_note}”
                              </p>
                            )}
                            <div className="flex items-center gap-3 pt-1">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingMemId(mem.id);
                                  setEditingMemText(mem.content);
                                }}
                                className="inline-flex items-center gap-1 text-[12px] text-[var(--text-secondary)] hover:text-[var(--accent)] cursor-pointer"
                              >
                                <Pencil className="h-3 w-3" />
                                记错啦
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  await api.retractMemory(companionId, mem.id);
                                  onNotify('已经把这条回忆忘掉啦');
                                  void loadMemories();
                                }}
                                className="inline-flex items-center gap-1 text-[12px] text-[var(--text-muted)] hover:text-[#B94A48] cursor-pointer"
                              >
                                <Trash2 className="h-3 w-3" />
                                忘掉这条
                              </button>
                            </div>
                          </>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </>
          )}

          {/* TAB 4: 故事稿纸（仅 RP / 写作模式） */}
          {activeTab === 'workspace' && (
            <div className="space-y-4 h-full flex flex-col">
              <div className="rounded-2xl bg-[var(--sage-soft)]/70 border border-[var(--border-subtle)] px-3.5 py-2.5 flex items-center gap-2 text-[12.5px] text-[var(--sage)]">
                <Lock className="h-4 w-4 shrink-0" />
                <span>这里的故事和设定独立保存，不会混进日常回忆</span>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-[11px] text-[var(--text-muted)] mb-1">当前故事空间</label>
                  <select
                    value={wsId}
                    onChange={(e) => {
                      const nextWs = e.target.value;
                      const selected = workspaces.find((workspace) => workspace.workspace_id === nextWs);
                      selectWorkspace(nextWs, selected?.docs);
                    }}
                    className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-2.5 py-2 text-[12.5px] text-[var(--text-primary)] outline-none"
                  >
                    {!workspaces.some((w) => w.workspace_id === wsId) && (
                      <option value={wsId}>{wsId}</option>
                    )}
                    {workspaces.map((w) => (
                      <option key={w.workspace_id} value={w.workspace_id}>
                        {w.workspace_id}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-[var(--text-muted)] mb-1">章节 / 设定文件</label>
                  <input
                    value={docName}
                    onChange={(e) => setDocName(e.target.value)}
                    placeholder="canon_sheet.md"
                    className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-2.5 py-2 text-[12.5px] text-[var(--text-primary)] outline-none"
                  />
                </div>
              </div>

              <div className="flex items-center gap-2">
                <input
                  value={newWsInput}
                  onChange={(e) => setNewWsInput(e.target.value)}
                  placeholder="新建故事空间 ID（如 novel_02）"
                  className="flex-1 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3 py-1.5 text-[12px] outline-none"
                />
                <button
                  type="button"
                    onClick={() => {
                    const clean = newWsInput.trim();
                    if (!clean) return;
                      const existing = workspaces.find((workspace) => workspace.workspace_id === clean);
                      selectWorkspace(clean, existing?.docs, existing ? undefined : '# 故事设定集\n\n');
                    setNewWsInput('');
                  }}
                  className="px-3 py-1.5 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] text-[12px] cursor-pointer"
                >
                  切换
                </button>
              </div>

              <textarea
                rows={14}
                value={currentDoc?.content ?? ''}
                disabled={!currentDoc}
                onChange={(e) => {
                  if (currentDoc) setLoadedDoc({ ...currentDoc, content: e.target.value });
                }}
                placeholder={currentDoc ? '在这里写世界观设定、角色小传或章节草稿…' : '请先读取当前文件'}
                className="flex-1 min-h-[260px] w-full rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-4 text-[13.5px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)] resize-none"
              />

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  disabled={!docName.trim() || savingDoc}
                  onClick={() => void loadWorkspaceDoc(wsId, docName.trim())}
                  className="px-4 py-2 rounded-full border border-[var(--border-warm)] text-[12.5px] text-[var(--text-secondary)] cursor-pointer disabled:opacity-50"
                >
                  {currentDoc ? '重新读取' : '读取稿纸'}
                </button>
                <button
                  type="button"
                  disabled={!currentDoc || savingDoc}
                  onClick={async () => {
                    if (!currentDoc) return;
                    setSavingDoc(true);
                    try {
                      await api.saveWorkspaceDoc(
                        companionId, currentDoc.workspaceId, currentDoc.name, currentDoc.content
                      );
                      onNotify('故事稿纸已保存');
                      const list = await api.listWorkspaces(companionId).catch(() => null);
                      if (list) setWorkspaces(list);
                    } catch (err) {
                      onNotify(err instanceof Error ? err.message : '保存稿纸失败');
                    } finally {
                      setSavingDoc(false);
                    }
                  }}
                  className="inline-flex items-center gap-1.5 px-5 py-2 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-fg)] text-[12.5px] font-medium cursor-pointer disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  保存稿纸
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
