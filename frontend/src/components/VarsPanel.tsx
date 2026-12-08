import { Database, Loader2, RefreshCw, Save, ShieldCheck, X } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { VarPatchInput, WorkspaceVarSchemaField, WorkspaceVarsPayload } from '../types';

interface VarsPanelProps {
  api: CompanionApiClient;
  open: boolean;
  onClose: () => void;
  companionId: string;
  workspaceId: string;
  refreshKey?: number;
  onNotify: (msg: string) => void;
}

export function VarsPanel({
  api,
  open,
  onClose,
  companionId,
  workspaceId,
  refreshKey = 0,
  onNotify,
}: VarsPanelProps) {
  const [payload, setPayload] = useState<WorkspaceVarsPayload | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadVars = useCallback(async () => {
    if (!companionId || !workspaceId) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await api.getWorkspaceVars(companionId, workspaceId);
      setPayload(res);
      const nextDrafts: Record<string, string> = {};
      for (const [k, v] of Object.entries(res.vars || {})) {
        nextDrafts[k] = Array.isArray(v) ? v.join(', ') : String(v ?? '');
      }
      setDrafts(nextDrafts);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载 MVU 变量失败');
    } finally {
      setLoading(false);
    }
  }, [api, companionId, workspaceId]);

  useEffect(() => {
    if (open) {
      void loadVars();
    }
  }, [open, refreshKey, loadVars]);

  if (!open) return null;

  const schemaProps: Record<string, WorkspaceVarSchemaField> = payload?.schema?.properties || {};
  const allKeys = Array.from(
    new Set([...Object.keys(schemaProps), ...Object.keys(payload?.vars || {})])
  );

  const commitSingleVar = async (key: string, value: unknown) => {
    setSavingKey(key);
    setErrorMsg(null);
    try {
      const patch: VarPatchInput = {
        path: key,
        op: 'set',
        value,
        clamp_bounds: false,
      };
      const updated = await api.patchWorkspaceVars(
        companionId,
        workspaceId,
        [patch],
        `ui_debug_edit:${key}`
      );
      setPayload(updated);
      const nextDrafts: Record<string, string> = {};
      for (const [k, v] of Object.entries(updated.vars || {})) {
        nextDrafts[k] = Array.isArray(v) ? v.join(', ') : String(v ?? '');
      }
      setDrafts(nextDrafts);
      onNotify(`已提交变量 ${key}（状态快照 v${updated.state_version}）`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : '更新变量失败';
      setErrorMsg(msg);
      onNotify(msg);
    } finally {
      setSavingKey(null);
    }
  };

  const handleSaveTextField = (key: string, spec?: WorkspaceVarSchemaField) => {
    const raw = drafts[key] ?? '';
    if (spec?.type === 'integer') {
      const parsed = Number.parseInt(raw, 10);
      if (Number.isNaN(parsed)) {
        setErrorMsg(`变量 ${key} 必须是整数`);
        return;
      }
      void commitSingleVar(key, parsed);
    } else if (spec?.type === 'number') {
      const parsed = Number.parseFloat(raw);
      if (Number.isNaN(parsed)) {
        setErrorMsg(`变量 ${key} 必须是数值`);
        return;
      }
      void commitSingleVar(key, parsed);
    } else if (spec?.type === 'array') {
      const arr = raw
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean);
      void commitSingleVar(key, arr);
    } else {
      void commitSingleVar(key, raw);
    }
  };

  return (
    <aside className="fixed inset-y-0 right-0 z-40 w-full max-w-[400px] border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col animate-bubble">
      <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Database className="h-4 w-4 text-[var(--accent)] shrink-0" />
          <div className="min-w-0">
            <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)] truncate">
              MVU 剧场变量面板
            </h2>
            <p className="text-[11.5px] text-[var(--text-muted)] truncate">
              作用域：{payload?.scope || `workspace:${workspaceId}`} · 状态 v
              {payload?.state_version ?? 0}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => void loadVars()}
            title="刷新变量"
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭变量面板"
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="px-5 py-2.5 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/60 flex items-center gap-2 text-[11.5px] text-[var(--text-secondary)]">
        <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent)] shrink-0" />
        <span>
          所有修改走 StateManager 单一写入与 Schema 校验，随分支自动回滚，0% 污染现实记忆。
        </span>
      </div>

      {errorMsg && (
        <div className="mx-5 mt-3 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-[12px] text-rose-600 dark:text-rose-300">
          {errorMsg}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-5 space-y-3">
        {loading && !payload ? (
          <div className="py-12 flex items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取 MVU 状态表…
          </div>
        ) : allKeys.length === 0 ? (
          <div className="py-12 text-center space-y-2 text-[13px] text-[var(--text-muted)]">
            <p>当前角色卡尚未声明 MVU 变量 Schema。</p>
            <p className="text-[11.5px]">
              导入带 <code className="font-mono">extensions.mvu</code> 的剧场卡或选择「沈清晏」示例卡即可体验。
            </p>
          </div>
        ) : (
          allKeys.map((key) => {
            const spec = schemaProps[key];
            const currentVal = payload?.vars?.[key];
            const isSaving = savingKey === key;
            const boundsLabel =
              spec?.minimum !== undefined || spec?.maximum !== undefined
                ? `${spec?.minimum ?? '-∞'} ~ ${spec?.maximum ?? '+∞'}`
                : null;

            return (
              <div
                key={key}
                className="rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-3 space-y-2"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium text-[var(--text-primary)] flex items-center gap-1.5">
                      <span>{spec?.label || key}</span>
                      <code className="text-[10.5px] text-[var(--text-muted)] font-mono">
                        {key}
                      </code>
                    </div>
                    {spec?.description && (
                      <p className="text-[11px] text-[var(--text-muted)] mt-0.5">
                        {spec.description}
                      </p>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0 text-[10.5px] text-[var(--text-muted)]">
                    <span className="rounded bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-1.5 py-0.5">
                      {spec?.type || typeof currentVal}
                    </span>
                    {boundsLabel && (
                      <span className="rounded bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono">
                        {boundsLabel}
                      </span>
                    )}
                  </div>
                </div>

                {spec?.type === 'boolean' ? (
                  <div className="flex items-center justify-between pt-1">
                    <span className="text-[12px] text-[var(--text-secondary)]">
                      当前：{currentVal ? '开启 (true)' : '关闭 (false)'}
                    </span>
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={() => void commitSingleVar(key, !Boolean(currentVal))}
                      className={`h-7 px-3 rounded-full text-[11.5px] font-medium border transition-colors cursor-pointer ${
                        currentVal
                          ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                          : 'border-[var(--border-warm)] bg-[var(--bg-surface)] text-[var(--text-secondary)]'
                      }`}
                    >
                      {currentVal ? '切换为 false' : '切换为 true'}
                    </button>
                  </div>
                ) : Array.isArray(spec?.enum) && spec.enum.length > 0 ? (
                  <select
                    value={String(currentVal ?? '')}
                    disabled={isSaving}
                    onChange={(e) => void commitSingleVar(key, e.target.value)}
                    className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                  >
                    {spec.enum.map((opt) => (
                      <option key={String(opt)} value={String(opt)}>
                        {String(opt)}
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="flex items-center gap-2">
                    <input
                      type={spec?.type === 'integer' || spec?.type === 'number' ? 'number' : 'text'}
                      value={drafts[key] ?? ''}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [key]: e.target.value }))
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') handleSaveTextField(key, spec);
                      }}
                      placeholder={
                        spec?.type === 'array' ? '用逗号分隔多个条目' : '输入新值'
                      }
                      className="flex-1 min-w-0 rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                    />
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={() => handleSaveTextField(key, spec)}
                      className="h-8 px-2.5 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                    >
                      {isSaving ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Save className="h-3 w-3" />
                      )}
                      写入
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
