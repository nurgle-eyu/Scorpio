import { Loader2, Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { TraceDetail, TraceSummary } from '../types';

interface XRayModalProps {
  api: CompanionApiClient;
  companionId: string | null;
  initialTurnId: string | null;
  open: boolean;
  onClose: () => void;
}

export function XRayModal({ api, companionId, initialTurnId, open, onClose }: XRayModalProps) {
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open || !companionId) return;
    api
      .listTraces(companionId)
      .then((list) => {
        setTraces(list);
        const pick = initialTurnId || list[0]?.turn_id || '';
        setSelectedId(pick);
      })
      .catch(() => setTraces([]));
  }, [api, companionId, initialTurnId, open]);

  useEffect(() => {
    if (!open || !companionId || !selectedId) return;
    setLoading(true);
    api
      .getTrace(companionId, selectedId)
      .then((res) => setDetail(res))
      .catch(() => setDetail(null))
      .finally(() => setLoading(false));
  }, [api, companionId, selectedId, open]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-xs p-4">
      <div className="w-full max-w-4xl max-h-[86vh] rounded-3xl border border-[var(--border-warm)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col overflow-hidden animate-bubble">
        <div className="px-6 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Search className="h-4 w-4 text-[var(--accent)]" />
            <h3 className="text-[15px] font-semibold text-[var(--text-primary)]">
              Context X-Ray 透视（开发者模式）
            </h3>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
              className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-page)] px-2.5 py-1.5 text-[12px] text-[var(--text-primary)] outline-none"
            >
              {traces.map((t) => (
                <option key={t.turn_id} value={t.turn_id}>
                  {t.turn_id} · {t.mode} · {t.latency_ms ?? 0}ms
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={onClose}
              className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-6 space-y-5 text-[13px]">
          {loading ? (
            <div className="py-12 flex items-center justify-center gap-2 text-[var(--text-muted)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载透视数据…
            </div>
          ) : !detail ? (
            <div className="py-12 text-center text-[var(--text-muted)]">
              暂无可查看的对话 Trace 记录
            </div>
          ) : (
            <>
              {/* Summary metrics */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-3.5">
                  <div className="text-[11px] text-[var(--text-muted)]">总延迟</div>
                  <div className="mt-1 text-[16px] font-semibold text-[var(--text-primary)]">
                    {detail.latency_ms} ms
                  </div>
                </div>
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-3.5">
                  <div className="text-[11px] text-[var(--text-muted)]">模式 / 作用域</div>
                  <div className="mt-1 text-[14px] font-semibold text-[var(--text-primary)] truncate">
                    {detail.mode} · {detail.scope}
                  </div>
                </div>
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-3.5">
                  <div className="text-[11px] text-[var(--text-muted)]">冷召回条目</div>
                  <div className="mt-1 text-[16px] font-semibold text-[var(--text-primary)]">
                    {detail.recalled_memories.length}
                  </div>
                </div>
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-3.5">
                  <div className="text-[11px] text-[var(--text-muted)]">新写入记忆</div>
                  <div className="mt-1 text-[16px] font-semibold text-[var(--text-primary)]">
                    {detail.committed_memories?.length ?? 0}
                  </div>
                </div>
              </div>

              {/* 4-segment Prefix Cache + Exact Prefix Diff */}
              {detail.segments && (
                <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-medium text-[var(--text-primary)]">
                      Prompt Cache 四段拼装（段 1~2 字节稳定）
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      {detail.active_preset_id && (
                        <span className="rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[var(--text-secondary)]">
                          Preset: <strong>{detail.active_preset_id}</strong>
                        </span>
                      )}
                      {typeof detail.depth_injections_count === 'number' &&
                        detail.depth_injections_count > 0 && (
                          <span className="rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[var(--text-secondary)]">
                            Depth 插楼: <strong>{detail.depth_injections_count}</strong>
                          </span>
                        )}
                    </div>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[12px]">
                    <div className="rounded-xl bg-[var(--bg-surface)] px-3 py-2 border border-[var(--border-subtle)]">
                      1. Static Prefix: <strong>{detail.segments.static_prefix_len}</strong> 字符
                    </div>
                    <div className="rounded-xl bg-[var(--bg-surface)] px-3 py-2 border border-[var(--border-subtle)]">
                      2. Semi-Static Hot: <strong>{detail.segments.semi_static_hot_len}</strong> 字符
                    </div>
                    <div className="rounded-xl bg-[var(--bg-surface)] px-3 py-2 border border-[var(--border-subtle)]">
                      3. Dynamic Inject: <strong>{detail.segments.dynamic_inject_len}</strong> 字符
                    </div>
                    <div className="rounded-xl bg-[var(--bg-surface)] px-3 py-2 border border-[var(--border-subtle)]">
                      4. Recent Window: <strong>{detail.segments.recent_window_count}</strong> 条
                    </div>
                  </div>

                  {/* Exact Prefix Diff Diagnostics */}
                  {detail.prefix_diff && (
                    <div
                      className={`rounded-xl border px-3.5 py-2.5 text-[12px] space-y-2 ${
                        detail.prefix_diff.stable
                          ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300'
                          : 'border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-200'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 font-medium">
                        <span>
                          {detail.prefix_diff.stable
                            ? '✓ Prefix Diff：段 1 与段 2 字节 100% 稳定（无变动条目）'
                            : `⚠ Prefix Diff：检测到 ${detail.prefix_diff.changed_items.length} 个缓存前缀条目变动`}
                        </span>
                        {detail.prefix_diff.compared_to_turn_id && (
                          <span className="text-[11px] opacity-80">
                            对比上一轮：{detail.prefix_diff.compared_to_turn_id}
                          </span>
                        )}
                      </div>
                      {!detail.prefix_diff.stable && detail.prefix_diff.changed_items.length > 0 && (
                        <div className="space-y-1.5 pt-1">
                          {detail.prefix_diff.changed_items.map((item, idx) => (
                            <div
                              key={`${item.segment}_${item.item_id}_${idx}`}
                              className="rounded-lg bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-3 py-2 text-[11.5px] text-[var(--text-primary)] flex flex-wrap items-center justify-between gap-2"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="rounded px-1.5 py-0.5 text-[10.5px] font-mono bg-[var(--bg-surface-soft)]">
                                  {item.segment === 'static_prefix' ? '段 1 static_prefix' : '段 2 semi_static_hot'}
                                </span>
                                <strong className="font-medium">{item.label}</strong>
                                <code className="text-[10.5px] text-[var(--text-muted)]">
                                  ({item.item_id})
                                </code>
                              </div>
                              <div className="flex items-center gap-2 text-[11px] text-[var(--text-secondary)] font-mono">
                                <span>{item.change_type}</span>
                                <span>
                                  {item.prev_len} → {item.curr_len} chars
                                </span>
                                {item.curr_sha256 && (
                                  <span>#{item.curr_sha256.slice(0, 8)}</span>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  <details className="text-[12px]">
                    <summary className="cursor-pointer text-[var(--accent)]">
                      查看段 3 动态注入内容（dynamic_inject）
                    </summary>
                    <pre className="mt-2 whitespace-pre-wrap rounded-xl bg-[var(--bg-surface)] p-3 border border-[var(--border-subtle)] text-[11.5px] max-h-48 overflow-y-auto">
                      {detail.segments.dynamic_inject || '(空)'}
                    </pre>
                  </details>
                </div>
              )}

              {/* Recalled Memories */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-2">
                <div className="font-medium text-[var(--text-primary)]">
                  本轮冷召回记忆 ({detail.recalled_memories.length})
                </div>
                {detail.recalled_memories.length === 0 ? (
                  <div className="text-[12px] text-[var(--text-muted)]">无冷层召回</div>
                ) : (
                  detail.recalled_memories.map((r, i) => (
                    <div
                      key={`${r.item.id}_${i}`}
                      className="rounded-xl bg-[var(--bg-surface)] p-3 border border-[var(--border-subtle)]"
                    >
                      <div className="text-[var(--text-primary)]">{r.item.content}</div>
                      <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                        id={r.item.id} · source={r.source || 'hybrid'} · score=
                        {typeof r.score === 'number' ? r.score.toFixed(3) : '-'}
                      </div>
                    </div>
                  ))
                )}
              </div>

              {/* Token Usage JSON */}
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-2">
                <div className="font-medium text-[var(--text-primary)]">LLM Usage & Token Report</div>
                <pre className="whitespace-pre-wrap rounded-xl bg-[var(--bg-surface)] p-3 border border-[var(--border-subtle)] text-[11.5px] overflow-x-auto">
                  {JSON.stringify(
                    { llm_usage: detail.llm_usage, token_report: detail.token_report },
                    null,
                    2
                  )}
                </pre>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
