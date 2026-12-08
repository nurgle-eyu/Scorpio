import {
  AlertTriangle,
  BookCheck,
  Check,
  CheckCircle2,
  Compass,
  FilePlus2,
  FileText,
  GitCompare,
  Loader2,
  Lock,
  RefreshCw,
  Save,
  ShieldCheck,
  X,
} from 'lucide-react';
import { type ReactNode, useMemo, useRef, useState } from 'react';
import type { CompanionApiClient } from '../api';
import { useWorkspaceDocs } from '../hooks/useWorkspaceDocs';
import type {
  CanonEntryProposal,
  CanonSyncProposeResponse,
  ConsistencyIssue,
  ConsistencyReport,
} from '../types';
import { RewriteDiffModal } from './RewriteDiffModal';

interface WritingStudioProps {
  api: CompanionApiClient;
  companionId: string;
  sessionId: string;
  activeWorkspaceId: string;
  onChangeWorkspaceId: (wsId: string) => void;
  onNotify: (msg: string) => void;
  chatPane: ReactNode;
}

const CATEGORY_BADGES: Record<CanonEntryProposal['category'], string> = {
  character: '人物',
  location: '地点',
  rule: '规则/伏笔',
  timeline: '时间线',
};

function extractCursorParagraph(
  fullText: string,
  selStart: number,
  selEnd: number
): { passage: string; start: number; end: number } {
  if (!fullText.trim()) {
    return { passage: '', start: 0, end: 0 };
  }
  if (selEnd > selStart) {
    const rawSlice = fullText.slice(selStart, selEnd);
    if (rawSlice.trim()) {
      return { passage: rawSlice.trim(), start: selStart, end: selEnd };
    }
  }

  // Fallback to paragraph under cursor (separated by blank line or single newline)
  const clamped = Math.max(0, Math.min(selStart, fullText.length));
  const sepRe = /\n\s*\n/g;
  let blockStart = 0;
  let blockEnd = fullText.length;
  let match: RegExpExecArray | null = sepRe.exec(fullText);
  while (match !== null) {
    const boundary = match.index;
    const after = match.index + match[0].length;
    if (boundary < clamped) {
      blockStart = after;
    } else {
      blockEnd = boundary;
      break;
    }
    match = sepRe.exec(fullText);
  }
  const candidate = fullText.slice(blockStart, blockEnd).trim();
  if (candidate) {
    return { passage: candidate, start: blockStart, end: blockEnd };
  }
  return { passage: fullText.trim(), start: 0, end: fullText.length };
}

export function WritingStudio({
  api,
  companionId,
  sessionId,
  activeWorkspaceId,
  onChangeWorkspaceId,
  onNotify,
  chatPane,
}: WritingStudioProps) {
  const {
    workspaces,
    wsId,
    docName,
    setDocName,
    currentDoc,
    loadingDoc,
    savingDoc,
    setDocContent,
    loadWorkspaceDoc,
    selectWorkspace,
    saveWorkspaceDoc,
  } = useWorkspaceDocs({
    api,
    companionId,
    active: Boolean(companionId),
    activeWorkspaceId,
    onChangeWorkspaceId,
    onNotify,
    preferChapterDoc: true,
  });

  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const [mobilePane, setMobilePane] = useState<'chat' | 'editor'>('editor');
  const [newWsInput, setNewWsInput] = useState('');
  const [showNewWsInput, setShowNewWsInput] = useState(false);
  const [newDocInput, setNewDocInput] = useState('');
  const [showNewDocInput, setShowNewDocInput] = useState(false);

  // Rewrite Diff modal state
  const [rewriteOpen, setRewriteOpen] = useState(false);
  const [rewriteTarget, setRewriteTarget] = useState<{
    passage: string;
    contextBefore: string;
    contextAfter: string;
    instruction: string;
    range: { start: number; end: number } | null;
  }>({
    passage: '',
    contextBefore: '',
    contextAfter: '',
    instruction: '',
    range: null,
  });

  // Canon sync proposal state
  const [syncLoading, setSyncLoading] = useState(false);
  const [syncApplying, setSyncApplying] = useState(false);
  const [canonProposal, setCanonProposal] = useState<CanonSyncProposeResponse | null>(null);
  const [selectedProposalIds, setSelectedProposalIds] = useState<Set<string>>(new Set());

  // Consistency check state
  const [consistencyLoading, setConsistencyLoading] = useState(false);
  const [consistencyReport, setConsistencyReport] = useState<ConsistencyReport | null>(null);

  const activeWsDocs = useMemo(() => {
    const found = workspaces.find((w) => w.workspace_id === wsId)?.docs || [];
    const set = new Set<string>(['canon_sheet.md', ...found]);
    if (docName.trim()) set.add(docName.trim());
    return Array.from(set);
  }, [workspaces, wsId, docName]);

  const activeContent = currentDoc?.content ?? '';

  const openRewriteFromSelection = () => {
    const textarea = editorRef.current;
    const selStart = textarea?.selectionStart ?? 0;
    const selEnd = textarea?.selectionEnd ?? 0;
    const { passage, start, end } = extractCursorParagraph(activeContent, selStart, selEnd);
    if (!passage) {
      onNotify('当前稿纸为空，请先写一段正文再选中改稿');
      return;
    }
    setRewriteTarget({
      passage,
      contextBefore: activeContent.slice(Math.max(0, start - 500), start),
      contextAfter: activeContent.slice(end, Math.min(activeContent.length, end + 500)),
      instruction: '',
      range: { start, end },
    });
    setRewriteOpen(true);
  };

  const openRewriteForConsistencyIssue = (issue: ConsistencyIssue) => {
    const excerpt = issue.excerpt.trim();
    const idx = excerpt ? activeContent.indexOf(excerpt) : -1;
    const range =
      idx >= 0 ? { start: idx, end: idx + excerpt.length } : null;
    const passage = excerpt || extractCursorParagraph(activeContent, 0, 0).passage;
    setRewriteTarget({
      passage,
      contextBefore: idx > 0 ? activeContent.slice(Math.max(0, idx - 400), idx) : '',
      contextAfter:
        idx >= 0 ? activeContent.slice(idx + excerpt.length, idx + excerpt.length + 400) : '',
      instruction: issue.suggestion || `修复设定冲突：${issue.explanation}`,
      range,
    });
    setRewriteOpen(true);
  };

  const handleProposeCanonSync = async () => {
    setSyncLoading(true);
    try {
      const res = await api.proposeCanonSync(companionId, wsId, {
        doc_name: docName.trim() || undefined,
        source_text: docName.trim() !== 'canon_sheet.md' ? activeContent : '',
        session_id: sessionId,
        include_recent_chat: true,
      });
      setCanonProposal(res);
      setSelectedProposalIds(new Set(res.proposals.map((p) => p.entry_id)));
      if (res.proposals.length === 0) {
        onNotify('暂未从近期对话与章节中发现新的未收录设定');
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '抽取设定提案失败');
    } finally {
      setSyncLoading(false);
    }
  };

  const handleConfirmCanonSync = async () => {
    if (!canonProposal) return;
    const chosen = canonProposal.proposals.filter((p) => selectedProposalIds.has(p.entry_id));
    if (chosen.length === 0) {
      onNotify('请至少勾选一条要写入 canon_sheet.md 的设定');
      return;
    }
    setSyncApplying(true);
    try {
      const applied = await api.confirmCanonSync(companionId, wsId, chosen);
      setCanonProposal(null);
      if (docName.trim() === 'canon_sheet.md') {
        setDocContent(applied.canon_sheet_md, true);
      }
      onNotify(`已确认写入 ${applied.added_count} 条新设定到 canon_sheet.md`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '写入 canon_sheet.md 失败');
    } finally {
      setSyncApplying(false);
    }
  };

  const handleCheckConsistency = async () => {
    if (!activeContent.trim()) {
      onNotify('当前正文为空，先写几句再检查设定一致性吧');
      return;
    }
    setConsistencyLoading(true);
    try {
      const targetDoc =
        docName.trim() === 'canon_sheet.md'
          ? activeWsDocs.find((d) => d !== 'canon_sheet.md') || 'ch01_draft.md'
          : docName.trim();
      const draftOverride = docName.trim() !== 'canon_sheet.md' ? activeContent : undefined;
      const report = await api.checkWorkspaceConsistency(companionId, wsId, {
        doc_name: targetDoc,
        draft_text: draftOverride,
      });
      setConsistencyReport(report);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '一致性检查失败');
    } finally {
      setConsistencyLoading(false);
    }
  };

  const handleCreateChapterDoc = async () => {
    const raw = newDocInput.trim();
    if (!raw) return;
    const safeName = raw.endsWith('.md') || raw.endsWith('.txt') ? raw : `${raw}.md`;
    const initialBody = `# ${safeName.replace(/\.(md|txt)$/i, '')}\n\n`;
    if (!(await saveWorkspaceDoc(initialBody, safeName, true))) return;
    setDocName(safeName);
    setShowNewDocInput(false);
    setNewDocInput('');
    await loadWorkspaceDoc(wsId, safeName, initialBody);
    onNotify(`已创建章节文档 ${safeName}`);
  };

  const handleSwitchDoc = (nextDoc: string) => {
    setDocName(nextDoc);
    setConsistencyReport(null);
    void loadWorkspaceDoc(wsId, nextDoc, nextDoc === 'canon_sheet.md' ? '# Canon Sheet\n\n' : '');
  };

  return (
    <div
      data-testid="writing-studio-split"
      className="flex-1 min-w-0 h-full flex flex-col lg:flex-row overflow-hidden bg-[var(--bg-page)]"
    >
      {/* Mobile-only split switcher */}
      <div className="lg:hidden px-3 py-1.5 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-center gap-2 shrink-0">
        <button
          type="button"
          onClick={() => setMobilePane('chat')}
          className={`px-3 py-1 rounded-full text-[12px] font-medium cursor-pointer ${
            mobilePane === 'chat'
              ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
              : 'text-[var(--text-secondary)]'
          }`}
        >
          左侧构思对话
        </button>
        <button
          type="button"
          onClick={() => setMobilePane('editor')}
          className={`px-3 py-1 rounded-full text-[12px] font-medium cursor-pointer ${
            mobilePane === 'editor'
              ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
              : 'text-[var(--text-secondary)]'
          }`}
        >
          右侧正文与设定
        </button>
      </div>

      {/* Left Pane: Co-Author Dialogue */}
      <div
        className={`${
          mobilePane === 'chat' ? 'flex' : 'hidden lg:flex'
        } flex-1 min-w-0 min-h-0 flex-col lg:border-r border-[var(--border-subtle)]`}
      >
        {chatPane}
      </div>

      {/* Right Pane: Direct Chapter & canon_sheet.md Editor + Rewrite/Sync/Consistency Tools */}
      <section
        aria-label="写作工坊正文与设定面板"
        className={`${
          mobilePane === 'editor' ? 'flex' : 'hidden lg:flex'
        } w-full lg:w-[46%] xl:w-[48%] shrink-0 min-h-0 flex-col bg-[var(--bg-surface)]`}
      >
        {/* Studio Header */}
        <div className="min-h-14 px-4 py-2 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2 bg-[var(--bg-page)]/60">
          <div className="flex items-center gap-2 min-w-0">
            <FileText className="h-4 w-4 text-[var(--accent)] shrink-0" />
            <select
              aria-label="选择写作工作区"
              value={wsId}
              onChange={(e) => {
                const nextWs = e.target.value;
                const found = workspaces.find((w) => w.workspace_id === nextWs);
                setCanonProposal(null);
                setConsistencyReport(null);
                selectWorkspace(nextWs, found?.docs);
              }}
              className="rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1 text-[12.5px] font-medium text-[var(--text-primary)] outline-none"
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
            <button
              type="button"
              onClick={() => setShowNewWsInput((v) => !v)}
              className="text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--accent)] px-2 py-1 rounded-lg border border-[var(--border-subtle)] cursor-pointer"
            >
              + 空间
            </button>
          </div>

          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--sage-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--sage)]">
            <Lock className="h-3 w-3" />
            G2 隔离 · 0% 污染现实记忆
          </span>
        </div>

        {/* Optional New Workspace Bar */}
        {showNewWsInput && (
          <div className="px-4 py-2 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-soft)]/60 flex items-center gap-2">
            <input
              value={newWsInput}
              onChange={(e) => setNewWsInput(e.target.value)}
              placeholder="输入新作品空间 ID（如 novel_02）"
              className="flex-1 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1 text-[12px] outline-none"
            />
            <button
              type="button"
              onClick={() => {
                const clean = newWsInput.trim();
                if (!clean) return;
                const found = workspaces.find((w) => w.workspace_id === clean);
                selectWorkspace(
                  clean,
                  found?.docs,
                  found ? undefined : '# Canon Sheet — 定稿设定集\n\n',
                  found ? undefined : 'canon_sheet.md'
                );
                setNewWsInput('');
                setShowNewWsInput(false);
              }}
              className="px-3 py-1 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] cursor-pointer"
            >
              切换/新建
            </button>
          </div>
        )}

        {/* Document Tabs + Action Toolbar */}
        <div className="px-4 py-2.5 border-b border-[var(--border-subtle)] space-y-2.5">
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {activeWsDocs.map((name) => {
              const active = docName.trim() === name;
              const isCanon = name === 'canon_sheet.md';
              return (
                <button
                  key={name}
                  type="button"
                  onClick={() => handleSwitchDoc(name)}
                  className={`px-2.5 py-1 rounded-full text-[12px] font-medium whitespace-nowrap flex items-center gap-1.5 transition-colors cursor-pointer ${
                    active
                      ? 'bg-[var(--accent-soft)] text-[var(--accent)] border border-[var(--accent)]/40'
                      : 'border border-[var(--border-subtle)] bg-[var(--bg-page)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  <span>{isCanon ? '📘 canon_sheet.md' : name}</span>
                </button>
              );
            })}
            <button
              type="button"
              onClick={() => setShowNewDocInput((v) => !v)}
              title="新建章节草稿"
              className="px-2 py-1 rounded-full border border-dashed border-[var(--border-warm)] text-[11.5px] text-[var(--text-muted)] hover:text-[var(--accent)] flex items-center gap-1 cursor-pointer shrink-0"
            >
              <FilePlus2 className="h-3 w-3" />
              新章节
            </button>
          </div>

          {showNewDocInput && (
            <div className="flex items-center gap-2">
              <input
                value={newDocInput}
                onChange={(e) => setNewDocInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void handleCreateChapterDoc();
                }}
                placeholder="章节文件名（如 ch02_draft.md）"
                className="flex-1 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3 py-1 text-[12px] outline-none"
              />
              <button
                type="button"
                onClick={() => void handleCreateChapterDoc()}
                className="px-3 py-1 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] cursor-pointer"
              >
                创建
              </button>
            </div>
          )}

          {/* Core Writing Studio Action Buttons */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={loadingDoc}
              onClick={openRewriteFromSelection}
              className="h-8 px-3 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-fg)] text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
            >
              <GitCompare className="h-3.5 w-3.5" />
              选段改稿 / Diff
            </button>
            <button
              type="button"
              disabled={syncLoading}
              onClick={() => void handleProposeCanonSync()}
              className="h-8 px-3 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
            >
              {syncLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Compass className="h-3.5 w-3.5 text-[var(--accent)]" />
              )}
              同步设定提案
            </button>
            <button
              type="button"
              disabled={consistencyLoading}
              onClick={() => void handleCheckConsistency()}
              className="h-8 px-3 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
            >
              {consistencyLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <BookCheck className="h-3.5 w-3.5 text-[var(--accent)]" />
              )}
              一致性检查
            </button>
          </div>
        </div>

        {/* Canon Sync Human Confirmation Card */}
        {canonProposal && (
          <div className="mx-4 mt-3 rounded-2xl border border-[var(--accent)]/40 bg-[var(--bg-page)] p-3.5 space-y-2.5 max-h-[260px] overflow-y-auto shadow-[var(--shadow-card)] animate-bubble">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--text-primary)]">
                <ShieldCheck className="h-4 w-4 text-[var(--accent)]" />
                <span>设定同步提案（需人工确认后写入 canon_sheet.md）</span>
              </div>
              <button
                type="button"
                onClick={() => setCanonProposal(null)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {canonProposal.proposals.length === 0 ? (
              <p className="text-[12px] text-[var(--text-muted)]">
                近期对话与草稿中的核心设定均已在 canon_sheet.md 中记录。
              </p>
            ) : (
              <>
                <div className="space-y-1.5">
                  {canonProposal.proposals.map((prop) => {
                    const checked = selectedProposalIds.has(prop.entry_id);
                    return (
                      <label
                        key={prop.entry_id}
                        className="flex items-start gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-[12px] cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            const next = new Set(selectedProposalIds);
                            if (e.target.checked) next.add(prop.entry_id);
                            else next.delete(prop.entry_id);
                            setSelectedProposalIds(next);
                          }}
                          className="mt-0.5 accent-[var(--accent)]"
                        />
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex items-center gap-1.5">
                            <span className="rounded-full bg-[var(--accent-soft)] text-[var(--accent)] px-2 py-0.5 text-[10.5px] font-medium">
                              {CATEGORY_BADGES[prop.category]}
                            </span>
                            <span className="font-semibold text-[var(--text-primary)]">
                              {prop.title}
                            </span>
                          </div>
                          <p className="text-[var(--text-secondary)]">{prop.detail}</p>
                        </div>
                      </label>
                    );
                  })}
                </div>
                <div className="flex items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => setCanonProposal(null)}
                    className="px-3 py-1 rounded-full border border-[var(--border-warm)] text-[11.5px] text-[var(--text-secondary)] cursor-pointer"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={syncApplying || selectedProposalIds.size === 0}
                    onClick={() => void handleConfirmCanonSync()}
                    className="inline-flex items-center gap-1 px-3.5 py-1 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium cursor-pointer disabled:opacity-45"
                  >
                    <Check className="h-3 w-3" />
                    {syncApplying ? '写入中…' : '确认写入 canon_sheet.md'}
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {/* Consistency Check Result Card */}
        {consistencyReport && (
          <div className="mx-4 mt-3 rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-3.5 space-y-2 max-h-[250px] overflow-y-auto shadow-[var(--shadow-card)] animate-bubble">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--text-primary)]">
                {consistencyReport.consistent ? (
                  <CheckCircle2 className="h-4 w-4 text-[var(--sage)]" />
                ) : (
                  <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                )}
                <span>设定一致性检查 · {consistencyReport.doc_name}</span>
              </div>
              <button
                type="button"
                onClick={() => setConsistencyReport(null)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-[12px] text-[var(--text-secondary)]">{consistencyReport.summary}</p>
            {consistencyReport.issues.length > 0 && (
              <div className="space-y-1.5">
                {consistencyReport.issues.map((issue) => (
                  <div
                    key={issue.issue_id}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-[12px] space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-amber-700 dark:text-amber-300">
                        [{issue.severity.toUpperCase()}] {issue.explanation}
                      </span>
                      <button
                        type="button"
                        onClick={() => openRewriteForConsistencyIssue(issue)}
                        className="shrink-0 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] px-2.5 py-0.5 text-[11px] font-medium cursor-pointer"
                      >
                        按建议改稿
                      </button>
                    </div>
                    {issue.excerpt && (
                      <p className="text-[11px] text-[var(--text-muted)]">片段：「{issue.excerpt}」</p>
                    )}
                    {issue.canon_reference && (
                      <p className="text-[11px] text-[var(--text-muted)]">
                        设定：{issue.canon_reference}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Markdown Editor */}
        <div className="flex-1 min-h-0 p-4 flex flex-col gap-3">
          <textarea
            ref={editorRef}
            value={activeContent}
            disabled={!currentDoc && loadingDoc}
            onChange={(e) => {
              if (currentDoc) {
                setDocContent(e.target.value);
              }
            }}
            placeholder={
              loadingDoc
                ? '正在加载工作区稿纸…'
                : '在这里直接编辑小说章节或 canon_sheet.md，选中段落后可点击上方「选段改稿 / Diff」…'
            }
            className="flex-1 min-h-0 w-full rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-4 text-[14px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)] resize-none font-serif-warm"
          />

          <div className="flex items-center justify-between gap-2 shrink-0">
            <span className="text-[11.5px] text-[var(--text-muted)]">
              {activeContent.length} 字 · {activeContent ? activeContent.split('\n').length : 0} 行
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={loadingDoc || savingDoc}
                onClick={() => void loadWorkspaceDoc(wsId, docName.trim())}
                className="h-8 px-3.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:bg-[var(--bg-surface-soft)] text-[12px] text-[var(--text-secondary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                重新读取
              </button>
              <button
                type="button"
                disabled={!currentDoc || savingDoc}
                onClick={async () => {
                  const ok = await saveWorkspaceDoc();
                  if (ok) onNotify(`已保存 ${docName.trim()}`);
                }}
                className="h-8 px-4 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-[var(--accent-fg)] text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <Save className="h-3.5 w-3.5" />
                {savingDoc ? '保存中…' : `保存 ${docName.trim()}`}
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Rewrite Diff Modal */}
      <RewriteDiffModal
        api={api}
        open={rewriteOpen}
        onClose={() => setRewriteOpen(false)}
        companionId={companionId}
        workspaceId={wsId}
        docName={docName.trim() || 'ch01_draft.md'}
        sessionId={sessionId}
        initialPassage={rewriteTarget.passage}
        contextBefore={rewriteTarget.contextBefore}
        contextAfter={rewriteTarget.contextAfter}
        initialInstruction={rewriteTarget.instruction}
        selectionRange={rewriteTarget.range}
        fullDocContent={activeContent}
        savedDocContent={currentDoc?.savedContent ?? ''}
        onAccepted={(_revisedText, updatedDocContent) => {
          if (updatedDocContent !== undefined) {
            setDocContent(updatedDocContent, true);
          }
        }}
        onNotify={onNotify}
      />
    </div>
  );
}
