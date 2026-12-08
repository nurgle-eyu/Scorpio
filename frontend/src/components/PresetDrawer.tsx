import { Check, Loader2, SlidersHorizontal, Upload, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { InteractionMode, PresetEntry, PresetSummary } from '../types';

interface PresetDrawerProps {
  api: CompanionApiClient;
  open: boolean;
  onClose: () => void;
  companionId: string;
  mode: InteractionMode;
  onNotify: (msg: string) => void;
}

const PLACEMENT_BADGE: Record<PresetEntry['placement'], string> = {
  static_prefix: '静态缓存',
  dynamic_inject: '动态段 3',
  depth_message: 'Depth 插楼',
};

export function PresetDrawer({
  api,
  open,
  onClose,
  companionId,
  mode,
  onNotify,
}: PresetDrawerProps) {
  const [presets, setPresets] = useState<PresetSummary[]>([]);
  const [activeMap, setActiveMap] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState(false);
  const [busyEntryId, setBusyEntryId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open || !companionId) return;
    setLoading(true);
    Promise.all([api.listPresets(), api.getActivePresets(companionId)])
      .then(([list, active]) => {
        setPresets(list);
        setActiveMap(active);
      })
      .catch((err) => {
        onNotify(err instanceof Error ? err.message : '加载预设失败');
      })
      .finally(() => setLoading(false));
  }, [api, companionId, open, onNotify]);

  const activePresetId = activeMap[mode] || '';
  const activePreset = useMemo(
    () => presets.find((p) => p.preset_id === activePresetId) ?? presets[0] ?? null,
    [presets, activePresetId]
  );

  const handleSelectPreset = async (presetId: string) => {
    try {
      const updated = await api.setActivePreset(companionId, mode, presetId);
      setActiveMap(updated);
      const picked = presets.find((p) => p.preset_id === presetId);
      onNotify(`已切换预设：${picked?.name || presetId}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '切换预设失败');
    }
  };

  const handleImportFile = async (file: File) => {
    setImporting(true);
    try {
      const imported = await api.importPresetFile(file);
      const list = await api.listPresets();
      setPresets(list);
      const updated = await api.setActivePreset(companionId, mode, imported.preset_id);
      setActiveMap(updated);
      onNotify(`已导入并启用预设：${imported.name}（${imported.entries_count} 条）`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '导入预设失败');
    } finally {
      setImporting(false);
    }
  };

  const handleToggleEntry = async (entry: PresetEntry) => {
    if (!activePreset) return;
    setBusyEntryId(entry.entry_id);
    try {
      const updated = await api.updatePresetEntry(activePreset.preset_id, entry.entry_id, {
        enabled: !entry.enabled,
      });
      setPresets((prev) =>
        prev.map((p) => (p.preset_id === updated.preset_id ? updated : p))
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '更新条目开关失败');
    } finally {
      setBusyEntryId(null);
    }
  };

  if (!open) return null;

  const visibleEntries = (activePreset?.entries || []).filter((e) => !e.is_marker);

  return (
    <aside className="fixed inset-y-0 right-0 z-40 w-full max-w-[400px] border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col animate-bubble">
      {/* Header */}
      <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <SlidersHorizontal className="h-4 w-4 text-[var(--accent)] shrink-0" />
          <div className="min-w-0">
            <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)] truncate">
              模块化预设引擎
            </h2>
            <p className="text-[11.5px] text-[var(--text-muted)]">
              当前模式：{mode === 'rp' ? '🎭 剧场 / RP' : mode === 'writing' ? '✍️ 写作工坊' : '💬 陪伴'}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭预设抽屉"
          className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-5 space-y-5">
        {loading ? (
          <div className="py-12 flex items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取预设列表…
          </div>
        ) : (
          <>
            {/* Preset Selector & ST JSON Import */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <label className="text-[12px] font-medium text-[var(--text-secondary)]">
                  选择激活预设
                </label>
                <button
                  type="button"
                  disabled={importing}
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)] px-3 py-1 text-[11.5px] font-medium text-[var(--text-primary)] transition-colors cursor-pointer disabled:opacity-50"
                >
                  {importing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Upload className="h-3.5 w-3.5 text-[var(--accent)]" />
                  )}
                  导入 ST JSON
                </button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json,application/json"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) void handleImportFile(file);
                    e.target.value = '';
                  }}
                />
              </div>

              <select
                value={activePreset?.preset_id || ''}
                onChange={(e) => void handleSelectPreset(e.target.value)}
                className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
              >
                {presets.map((p) => (
                  <option key={p.preset_id} value={p.preset_id}>
                    {p.name} ({p.source === 'builtin' ? '官方内置' : 'ST 导入'} · {p.enabled_count}/{p.entries_count})
                  </option>
                ))}
              </select>

              {activePreset?.description && (
                <p className="text-[12px] text-[var(--text-muted)] leading-relaxed">
                  {activePreset.description}
                </p>
              )}
            </div>

            {/* Entry Toggles */}
            {activePreset && (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between text-[12px]">
                  <span className="font-medium text-[var(--text-secondary)]">
                    模块条目开关（{activePreset.enabled_count}/{visibleEntries.length} 已启用）
                  </span>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    含时间宏自动归位段 3
                  </span>
                </div>

                <div className="space-y-2">
                  {visibleEntries.map((entry) => {
                    const isBusy = busyEntryId === entry.entry_id;
                    const badge =
                      entry.placement === 'depth_message'
                        ? `Depth=${entry.depth}`
                        : PLACEMENT_BADGE[entry.placement];
                    return (
                      <div
                        key={entry.entry_id}
                        className={`rounded-xl border p-3 transition-colors ${
                          entry.enabled
                            ? 'border-[var(--border-warm)] bg-[var(--bg-page)]'
                            : 'border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/50 opacity-75'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2.5">
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleToggleEntry(entry)}
                            className="flex items-start gap-2.5 text-left flex-1 min-w-0 cursor-pointer"
                          >
                            <span
                              className={`mt-0.5 h-4 w-4 rounded border flex items-center justify-center shrink-0 transition-colors ${
                                entry.enabled
                                  ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                                  : 'border-[var(--border-warm)] bg-[var(--bg-surface)]'
                              }`}
                            >
                              {entry.enabled && <Check className="h-3 w-3" />}
                            </span>
                            <div className="min-w-0">
                              <div className="text-[13px] font-medium text-[var(--text-primary)] truncate">
                                {entry.name}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10.5px] text-[var(--text-muted)]">
                                <span className="rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-1.5 py-0.5">
                                  {badge}
                                </span>
                                <span className="rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-1.5 py-0.5">
                                  {entry.role}
                                </span>
                                {entry.category && (
                                  <span className="rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-1.5 py-0.5">
                                    {entry.category}
                                  </span>
                                )}
                              </div>
                            </div>
                          </button>
                        </div>
                        {entry.content && (
                          <p className="mt-2 pl-6 text-[11.5px] text-[var(--text-secondary)] line-clamp-2 leading-relaxed">
                            {entry.content}
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
