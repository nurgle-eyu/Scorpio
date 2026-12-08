import {
  AlertTriangle,
  Check,
  CheckCircle2,
  GitCompare,
  Loader2,
  Sparkles,
  Wand2,
  X,
  Zap,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { WorkspaceRewriteResponse } from '../types';

interface RewriteDiffModalProps {
  api: CompanionApiClient;
  open: boolean;
  onClose: () => void;
  companionId: string;
  workspaceId: string;
  docName: string;
  sessionId: string;
  initialPassage: string;
  contextBefore: string;
  contextAfter: string;
  initialInstruction?: string;
  selectionRange?: { start: number; end: number } | null;
  fullDocContent: string;
  savedDocContent: string;
  onAccepted: (revisedText: string, updatedDocContent?: string) => void;
  onRejected?: () => void;
  onNotify: (msg: string) => void;
}

const QUICK_INSTRUCTIONS = [
  '增强雨夜氛围与感官细节，保持克制留白',
  '加快叙事节奏，压缩冗余过渡',
  '强化人物微表情与潜台词张力',
  '对照设定集核查并修正细节矛盾',
  '精简对白，让人物声线更利落',
];

const DIMENSION_LABELS: Record<string, string> = {
  ooc: '人物 OOC',
  canon_conflict: '设定冲突',
  pacing_style: '节奏文风',
};

export function RewriteDiffModal({
  api,
  open,
  onClose,
  companionId,
  workspaceId,
  docName,
  sessionId,
  initialPassage,
  contextBefore,
  contextAfter,
  initialInstruction = '',
  selectionRange = null,
  fullDocContent,
  savedDocContent,
  onAccepted,
  onRejected,
  onNotify,
}: RewriteDiffModalProps) {
  const [passage, setPassage] = useState(initialPassage);
  const [instruction, setInstruction] = useState(initialInstruction);
  const [deepReview, setDeepReview] = useState(false);
  const [loading, setLoading] = useState(false);
  const [deciding, setDeciding] = useState(false);
  const [result, setResult] = useState<WorkspaceRewriteResponse | null>(null);
  const [editableRevised, setEditableRevised] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setPassage(initialPassage);
    setInstruction(initialInstruction);
    setDeepReview(false);
    setResult(null);
    setEditableRevised('');
    setErrorMsg(null);
  }, [open, initialPassage, initialInstruction]);

  if (!open) return null;

  const handleGenerate = async () => {
    const cleanPassage = passage.trim();
    if (!cleanPassage) {
      setErrorMsg('请先选中或输入需要修改的段落内容。');
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await api.rewriteWorkspacePassage(companionId, workspaceId, {
        passage: cleanPassage,
        instruction: instruction.trim(),
        doc_name: docName,
        context_before: contextBefore,
        context_after: contextAfter,
        deep_review: deepReview,
        session_id: sessionId,
      });
      setResult(res);
      setEditableRevised(res.revised_text);
    } catch (err) {
      const msg = err instanceof Error ? err.message : '生成改稿失败';
      setErrorMsg(msg);
      onNotify(msg);
    } finally {
      setLoading(false);
    }
  };

  const buildUpdatedDocContent = (finalRevised: string): string => {
    if (
      selectionRange &&
      selectionRange.end > selectionRange.start &&
      selectionRange.end <= fullDocContent.length
    ) {
      const slice = fullDocContent.slice(selectionRange.start, selectionRange.end);
      if (slice.trim() === initialPassage.trim()) {
        const leadingWs = slice.match(/^\s*/)?.[0] || '';
        const trailingWs = slice.match(/\s*$/)?.[0] || '';
        return (
          fullDocContent.slice(0, selectionRange.start) +
          leadingWs +
          finalRevised.trim() +
          trailingWs +
          fullDocContent.slice(selectionRange.end)
        );
      }
    }
    const cleanOrig = (result?.original_text || passage).trim();
    if (cleanOrig && fullDocContent.includes(cleanOrig)) {
      return fullDocContent.replace(cleanOrig, finalRevised.trim());
    }
    return fullDocContent.trim()
      ? `${fullDocContent.trimEnd()}\n\n${finalRevised.trim()}\n`
      : `${finalRevised.trim()}\n`;
  };

  const handleAccept = async () => {
    if (!result) return;
    const finalText = editableRevised.trim() || result.revised_text;
    const nextDoc = buildUpdatedDocContent(finalText);
    setDeciding(true);
    try {
      const decided = await api.decideWorkspaceRewrite(companionId, workspaceId, {
        rewrite_id: result.rewrite_id,
        action: 'accept',
        doc_name: docName,
        original_text: result.original_text,
        revised_text: finalText,
        updated_doc_content: nextDoc,
        expected_doc_content: savedDocContent,
        apply_to_doc: true,
        deep_review: result.deep_review,
        session_id: sessionId,
      });
      onAccepted(finalText, decided.doc_content ?? nextDoc);
      onNotify(`已采纳改稿并写回 ${docName}`);
      onClose();
    } catch (err) {
      const msg = err instanceof Error ? err.message : '写回改稿失败';
      setErrorMsg(msg);
      onNotify(msg);
    } finally {
      setDeciding(false);
    }
  };

  const handleReject = async () => {
    if (!result) {
      onClose();
      return;
    }
    setDeciding(true);
    try {
      await api.decideWorkspaceRewrite(companionId, workspaceId, {
        rewrite_id: result.rewrite_id,
        action: 'reject',
        doc_name: docName,
        original_text: result.original_text,
        revised_text: editableRevised.trim() || result.revised_text,
        apply_to_doc: false,
        deep_review: result.deep_review,
        session_id: sessionId,
      });
      onRejected?.();
      onNotify('已放弃本次改稿并记录反馈');
      onClose();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '记录拒绝状态失败');
      onClose();
    } finally {
      setDeciding(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-[2px] p-4"
      role="dialog"
      aria-modal="true"
      aria-label="选段改稿与词级 Diff 工作台"
    >
      <div className="w-full max-w-3xl max-h-[90vh] rounded-3xl border border-[var(--border-warm)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col overflow-hidden animate-bubble">
        {/* Header */}
        <div className="px-6 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-9 w-9 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
              <GitCompare className="h-4.5 w-4.5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-[15px] font-semibold text-[var(--text-primary)] truncate">
                选段改稿与词级 Diff 台 · {docName}
              </h2>
              <p className="text-[11.5px] text-[var(--text-muted)]">
                工作区 `{workspaceId}` · 默认单步极速改稿（1 次调用），按需开启 Critic 深度审稿
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => (result ? void handleReject() : onClose())}
            aria-label="关闭改稿弹窗"
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer shrink-0"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
          {/* Selected Original Passage */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-[12px] font-medium text-[var(--text-secondary)]">
                待修改原段（{passage.trim().length} 字）
              </label>
            </div>
            <textarea
              rows={4}
              value={passage}
              onChange={(e) => setPassage(e.target.value)}
              placeholder="选中或粘贴要修改的小说段落…"
              className="w-full rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-3 text-[13.5px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)] resize-y"
            />
          </div>

          {/* Instruction + Deep Review Switch */}
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
            <div className="space-y-2">
              <label className="block text-[12px] font-medium text-[var(--text-secondary)]">
                修改指令
              </label>
              <input
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !loading) {
                    e.preventDefault();
                    void handleGenerate();
                  }
                }}
                placeholder="例如：把雨夜压迫感和人物试探写得更克制有镜头感…"
                className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
              />
              <div className="flex flex-wrap gap-1.5">
                {QUICK_INSTRUCTIONS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() => setInstruction(chip)}
                    className="rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] px-2.5 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
                  >
                    {chip}
                  </button>
                ))}
              </div>
            </div>

            <div className="pt-2 border-t border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex items-center gap-2.5 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={deepReview}
                  onChange={(e) => setDeepReview(e.target.checked)}
                  className="h-4 w-4 accent-[var(--accent)] rounded cursor-pointer"
                />
                <span className="text-[12.5px] font-medium text-[var(--text-primary)] flex items-center gap-1.5">
                  {deepReview ? (
                    <>
                      <Sparkles className="h-3.5 w-3.5 text-[var(--accent)]" />
                      深度审稿（Critic 先查 OOC / 设定矛盾 / 节奏 → Rewriter）
                    </>
                  ) : (
                    <>
                      <Zap className="h-3.5 w-3.5 text-[var(--sage)]" />
                      默认单步极速改稿（仅 1 次模型调用）
                    </>
                  )}
                </span>
              </label>

              <button
                type="button"
                disabled={loading || !passage.trim()}
                onClick={() => void handleGenerate()}
                className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-[var(--accent-fg)] px-4 py-1.5 text-[12.5px] font-medium cursor-pointer transition-colors"
              >
                {loading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Wand2 className="h-3.5 w-3.5" />
                )}
                {loading ? '正在改稿…' : result ? '重新生成改稿' : '生成改稿与 Diff'}
              </button>
            </div>
          </div>

          {errorMsg && (
            <div className="rounded-xl border border-rose-500/40 bg-[var(--rose-soft)] px-3.5 py-2.5 text-[12.5px] text-rose-700 dark:text-rose-300">
              {errorMsg}
            </div>
          )}

          {/* Deep Review Critic Card */}
          {result?.critic_report && (
            <div className="rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-surface-soft)]/70 p-4 space-y-2.5 animate-bubble">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
                  {result.critic_report.passed ? (
                    <CheckCircle2 className="h-4 w-4 text-[var(--sage)]" />
                  ) : (
                    <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                  )}
                  <span>Critic 深度审校报告</span>
                </div>
                <div className="flex items-center gap-2 text-[11px] font-mono text-[var(--text-secondary)]">
                  <span>OOC {result.critic_report.ooc_score}/5</span>
                  <span>·</span>
                  <span>设定 {result.critic_report.canon_score}/5</span>
                  <span>·</span>
                  <span>节奏 {result.critic_report.pacing_score}/5</span>
                </div>
              </div>
              <p className="text-[12.5px] text-[var(--text-secondary)] leading-relaxed">
                {result.critic_report.summary}
              </p>
              {result.critic_report.issues.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  {result.critic_report.issues.map((issue, idx) => (
                    <div
                      key={`${issue.dimension}_${idx}`}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-[12px] space-y-1"
                    >
                      <div className="flex items-center gap-2">
                        <span className="rounded-full bg-[var(--amber-soft)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--text-primary)]">
                          {DIMENSION_LABELS[issue.dimension] || issue.dimension}
                        </span>
                        <span className="text-[10.5px] uppercase font-mono text-[var(--text-muted)]">
                          {issue.severity}
                        </span>
                      </div>
                      <p className="text-[var(--text-primary)]">{issue.detail}</p>
                      {issue.canon_reference && (
                        <p className="text-[11px] text-[var(--text-muted)]">
                          参照设定：{issue.canon_reference}
                        </p>
                      )}
                      {issue.suggestion && (
                        <p className="text-[11.5px] text-[var(--sage)]">
                          建议：{issue.suggestion}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Word-Level Diff Highlight View */}
          {result && (
            <div className="space-y-3 animate-bubble">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                  词级 Diff 对比（红色删除线 = 原文删改，绿色高亮 = 修订新增）
                </span>
                <div className="flex items-center gap-2 text-[11px] font-mono">
                  <span className="rounded-full border border-[var(--border-subtle)] bg-[var(--bg-page)] px-2 py-0.5 text-[var(--text-secondary)]">
                    LLM 调用 {result.llm_calls} 次
                  </span>
                  <span className="rounded-full bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 px-2 py-0.5">
                    +{result.diff_stats.added_tokens}
                  </span>
                  <span className="rounded-full bg-rose-500/10 text-rose-700 dark:text-rose-300 px-2 py-0.5">
                    -{result.diff_stats.deleted_tokens}
                  </span>
                </div>
              </div>

              <div
                data-testid="word-diff-view"
                className="rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-4 text-[14px] leading-relaxed whitespace-pre-wrap"
              >
                {result.diff_segments.map((seg, idx) => {
                  if (seg.op === 'delete') {
                    return (
                      <del
                        key={`diff_${idx}`}
                        className="bg-rose-500/15 text-rose-700 dark:text-rose-300 line-through decoration-rose-500/80 rounded px-0.5"
                      >
                        {seg.text}
                      </del>
                    );
                  }
                  if (seg.op === 'insert') {
                    return (
                      <ins
                        key={`diff_${idx}`}
                        className="bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 underline decoration-emerald-500/70 rounded px-0.5 no-underline font-medium"
                      >
                        {seg.text}
                      </ins>
                    );
                  }
                  return <span key={`diff_${idx}`}>{seg.text}</span>;
                })}
              </div>

              <div className="space-y-1.5">
                <label className="block text-[12px] font-medium text-[var(--text-secondary)]">
                  采纳写回版本（可二次微调后一键写回右侧草稿）
                </label>
                <textarea
                  rows={4}
                  value={editableRevised}
                  onChange={(e) => setEditableRevised(e.target.value)}
                  className="w-full rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-3 text-[13.5px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)] resize-y"
                />
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-[var(--border-subtle)] bg-[var(--bg-page)]/70 flex items-center justify-between gap-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">
            采纳或放弃会客观记录操作事件，不污染现实记忆。
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={deciding}
              onClick={() => void handleReject()}
              className="h-9 px-4 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:bg-[var(--bg-surface-soft)] text-[12.5px] text-[var(--text-secondary)] cursor-pointer disabled:opacity-50"
            >
              {result ? '放弃改稿' : '取消'}
            </button>
            <button
              type="button"
              disabled={!result || deciding || !(editableRevised.trim() || result?.revised_text)}
              onClick={() => void handleAccept()}
              className="h-9 inline-flex items-center gap-1.5 px-5 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-40 text-[var(--accent-fg)] text-[12.5px] font-medium cursor-pointer"
            >
              {deciding ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              一键采纳写回
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
