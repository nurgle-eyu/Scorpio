import { BookMarked, Check, Loader2, Plus, Trash2, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { LorebookEntryItem, LorebookPayload } from '../types';

interface LorebookManagerProps {
  api: CompanionApiClient;
  open: boolean;
  onClose: () => void;
  companionId: string;
  onNotify: (msg: string) => void;
}

function cacheBadge(entry: LorebookEntryItem): { label: string; tone: string } {
  if (entry.constant && !entry.condition) {
    return {
      label: '段1静态缓存（常驻）',
      tone: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
    };
  }
  if (entry.depth > 0 || entry.position === 'at_depth') {
    return {
      label: `Depth=${entry.depth} 插楼（不破缓存）`,
      tone: 'border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300',
    };
  }
  return {
    label: '段3动态注入（不破缓存）',
    tone: 'border-[var(--border-warm)] bg-[var(--bg-surface)] text-[var(--text-secondary)]',
  };
}

export function LorebookManager({
  api,
  open,
  onClose,
  companionId,
  onNotify,
}: LorebookManagerProps) {
  const [payload, setPayload] = useState<LorebookPayload | null>(null);
  const [activeGroup, setActiveGroup] = useState<string>('ALL');
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  // New entry form fields
  const [newTitle, setNewTitle] = useState('');
  const [newGroup, setNewGroup] = useState('');
  const [newKeys, setNewKeys] = useState('');
  const [newContent, setNewContent] = useState('');
  const [newDepth, setNewDepth] = useState(1);
  const [newSticky, setNewSticky] = useState(0);
  const [newCooldown, setNewCooldown] = useState(0);
  const [newCondition, setNewCondition] = useState('');
  const [newConstant, setNewConstant] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const loadLore = useCallback(async () => {
    if (!companionId) return;
    setLoading(true);
    try {
      const data = await api.getLorebook(companionId);
      setPayload(data);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载世界书失败');
    } finally {
      setLoading(false);
    }
  }, [api, companionId, onNotify]);

  useEffect(() => {
    if (open) {
      void loadLore();
    }
  }, [open, loadLore]);

  const filteredEntries = useMemo(() => {
    const entries = payload?.entries || [];
    if (activeGroup === 'ALL') return entries;
    if (activeGroup === '__UNGROUPED__') return entries.filter((e) => !e.group);
    return entries.filter((e) => e.group === activeGroup);
  }, [payload, activeGroup]);

  if (!open) return null;

  const handleToggle = async (entry: LorebookEntryItem) => {
    setBusyId(entry.entry_id);
    try {
      const updated = await api.updateLorebookEntry(companionId, entry.entry_id, {
        enabled: !entry.enabled,
      });
      setPayload(updated);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '切换条目失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (entryId: string) => {
    setBusyId(entryId);
    try {
      const updated = await api.deleteLorebookEntry(companionId, entryId);
      setPayload(updated);
      onNotify('已删除世界书条目');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除条目失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleCreate = async () => {
    setFormError(null);
    const title = newTitle.trim();
    const content = newContent.trim();
    if (!title || !content) {
      setFormError('标题与内容不能为空。');
      return;
    }
    setBusyId('__create__');
    try {
      const entryId = `lore_${Date.now().toString(36)}`;
      const keys = newKeys
        .split(/[,，]/)
        .map((k) => k.trim())
        .filter(Boolean);
      const updated = await api.upsertLorebookEntry(companionId, {
        entry_id: entryId,
        title,
        content,
        constant: newConstant,
        keys,
        secondary_keys: [],
        selective: false,
        use_regex: false,
        case_sensitive: false,
        enabled: true,
        priority: 100,
        insertion_order: 100,
        depth: newConstant ? 0 : Math.max(0, newDepth),
        position: !newConstant && newDepth > 0 ? 'at_depth' : 'before_char',
        group: newGroup.trim(),
        sticky: Math.max(0, newSticky),
        cooldown: Math.max(0, newCooldown),
        delay: 0,
        probability: 1.0,
        condition: newCondition.trim() || null,
        prevent_recursion: false,
        exclude_recursion: false,
        role: 'system',
      });
      setPayload(updated);
      setCreating(false);
      setNewTitle('');
      setNewGroup('');
      setNewKeys('');
      setNewContent('');
      setNewCondition('');
      setNewConstant(false);
      onNotify(`已新增世界书条目：${title}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存条目失败';
      setFormError(msg);
      onNotify(msg);
    } finally {
      setBusyId(null);
    }
  };

  const groups = payload?.groups || [];

  return (
    <aside className="fixed inset-y-0 right-0 z-40 w-full max-w-[430px] border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col animate-bubble">
      <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <BookMarked className="h-4 w-4 text-[var(--accent)] shrink-0" />
          <div className="min-w-0">
            <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)] truncate">
              高阶世界书管理
            </h2>
            <p className="text-[11.5px] text-[var(--text-muted)]">
              已启用 {payload?.enabled_count ?? 0} / {payload?.total ?? 0} · 递归上限 3 层
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setCreating((v) => !v)}
            className="h-8 px-2.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)] text-[11.5px] font-medium inline-flex items-center gap-1 cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5 text-[var(--accent)]" />
            新增
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭世界书"
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Group Filter Bar */}
      <div className="px-5 py-2.5 border-b border-[var(--border-subtle)] flex items-center gap-1.5 overflow-x-auto text-[11.5px]">
        <button
          type="button"
          onClick={() => setActiveGroup('ALL')}
          className={`px-2.5 py-1 rounded-full border whitespace-nowrap cursor-pointer ${
            activeGroup === 'ALL'
              ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
              : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
          }`}
        >
          全部 ({payload?.total ?? 0})
        </button>
        {groups.map((g) => (
          <button
            key={g}
            type="button"
            onClick={() => setActiveGroup(g)}
            className={`px-2.5 py-1 rounded-full border whitespace-nowrap cursor-pointer ${
              activeGroup === g
                ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
            }`}
          >
            {g}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-y-auto p-5 space-y-3">
        {creating && (
          <div className="rounded-xl border border-[var(--accent)]/40 bg-[var(--bg-page)] p-3.5 space-y-2.5">
            <div className="text-[12.5px] font-semibold text-[var(--text-primary)]">
              新增世界书条目
            </div>
            {formError && (
              <div className="text-[11.5px] text-rose-600 dark:text-rose-300">{formError}</div>
            )}
            <div className="grid grid-cols-2 gap-2">
              <input
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="条目标题"
                className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] outline-none focus:border-[var(--accent)]"
              />
              <input
                value={newGroup}
                onChange={(e) => setNewGroup(e.target.value)}
                placeholder="分组（如 mystery）"
                className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <input
              value={newKeys}
              onChange={(e) => setNewKeys(e.target.value)}
              placeholder="触发关键词（逗号分隔，如 钟楼, 十三声）"
              className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] outline-none focus:border-[var(--accent)]"
            />
            <input
              value={newCondition}
              onChange={(e) => setNewCondition(e.target.value)}
              placeholder="可选 AST 条件表达式（如 clue_count >= 2）"
              className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] font-mono outline-none focus:border-[var(--accent)]"
            />
            <div className="grid grid-cols-3 gap-2 text-[11px]">
              <label className="flex flex-col gap-1 text-[var(--text-muted)]">
                Depth 插楼
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={newDepth}
                  onChange={(e) => setNewDepth(Number(e.target.value) || 0)}
                  className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-[var(--text-muted)]">
                Sticky 持续
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={newSticky}
                  onChange={(e) => setNewSticky(Number(e.target.value) || 0)}
                  className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-[var(--text-muted)]">
                Cooldown 冷却
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={newCooldown}
                  onChange={(e) => setNewCooldown(Number(e.target.value) || 0)}
                  className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] text-[var(--text-primary)]"
                />
              </label>
            </div>
            <label className="inline-flex items-center gap-2 text-[12px] text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={newConstant}
                onChange={(e) => setNewConstant(e.target.checked)}
              />
              <span>设为常驻条目（无条件时进段 1 静态缓存）</span>
            </label>
            <textarea
              rows={3}
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              placeholder="世界书设定正文…"
              className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] p-2 text-[12px] outline-none focus:border-[var(--accent)]"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setCreating(false)}
                className="h-7 px-3 rounded-full border border-[var(--border-warm)] text-[11.5px] cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                disabled={busyId === '__create__'}
                onClick={() => void handleCreate()}
                className="h-7 px-3 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium cursor-pointer disabled:opacity-40"
              >
                保存条目
              </button>
            </div>
          </div>
        )}

        {loading && !payload ? (
          <div className="py-12 flex items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取世界书…
          </div>
        ) : filteredEntries.length === 0 ? (
          <div className="py-10 text-center text-[13px] text-[var(--text-muted)]">
            当前分组下暂无世界书条目。
          </div>
        ) : (
          filteredEntries.map((entry) => {
            const badge = cacheBadge(entry);
            const isBusy = busyId === entry.entry_id;
            return (
              <div
                key={entry.entry_id}
                className={`rounded-xl border p-3 space-y-2 transition-colors ${
                  entry.enabled
                    ? 'border-[var(--border-warm)] bg-[var(--bg-page)]'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/50 opacity-70'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleToggle(entry)}
                    className="flex items-start gap-2.5 text-left flex-1 min-w-0 cursor-pointer"
                  >
                    <span
                      className={`mt-0.5 h-4 w-4 rounded border flex items-center justify-center shrink-0 ${
                        entry.enabled
                          ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                          : 'border-[var(--border-warm)] bg-[var(--bg-surface)]'
                      }`}
                    >
                      {entry.enabled && <Check className="h-3 w-3" />}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[13px] font-medium text-[var(--text-primary)] truncate">
                        {entry.title || entry.entry_id}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1 text-[10.5px]">
                        <span className={`rounded-md border px-1.5 py-0.5 ${badge.tone}`}>
                          {badge.label}
                        </span>
                        {entry.group && (
                          <span className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[var(--text-muted)]">
                            #{entry.group}
                          </span>
                        )}
                        {entry.sticky > 0 && (
                          <span className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[var(--text-muted)]">
                            Sticky {entry.sticky}
                          </span>
                        )}
                        {entry.cooldown > 0 && (
                          <span className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[var(--text-muted)]">
                            CD {entry.cooldown}
                          </span>
                        )}
                        {entry.delay > 0 && (
                          <span className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[var(--text-muted)]">
                            Delay {entry.delay}
                          </span>
                        )}
                        {entry.probability < 1 && (
                          <span className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[var(--text-muted)]">
                            {Math.round(entry.probability * 100)}%
                          </span>
                        )}
                      </div>
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDelete(entry.entry_id)}
                    title="删除条目"
                    className="h-6 w-6 rounded-md text-[var(--text-muted)] hover:text-rose-500 flex items-center justify-center cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>

                {entry.keys.length > 0 && (
                  <div className="pl-6 text-[11px] text-[var(--text-muted)]">
                    关键词：{entry.keys.join(' / ')}
                  </div>
                )}
                {entry.condition && (
                  <div className="pl-6 text-[11px] font-mono text-[var(--accent)]">
                    条件：{entry.condition}
                  </div>
                )}
                <p className="pl-6 text-[11.5px] text-[var(--text-secondary)] line-clamp-2 leading-relaxed">
                  {entry.content}
                </p>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
