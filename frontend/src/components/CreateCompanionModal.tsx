import { ArrowRight, Check, MessageCircleHeart, Sparkles, Upload, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { CreationSession, TemplateSummary } from '../types';

interface CreateCompanionModalProps {
  api: CompanionApiClient;
  open: boolean;
  onClose: () => void;
  onCreated: (companionId: string) => void;
  onNotify: (msg: string) => void;
}

type CreateTab = 'template' | 'guided' | 'import';

export function CreateCompanionModal({
  api,
  open,
  onClose,
  onCreated,
  onNotify,
}: CreateCompanionModalProps) {
  const [tab, setTab] = useState<CreateTab>('template');
  const [templates, setTemplates] = useState<TemplateSummary[]>([]);
  const [selectedTemplate, setSelectedTemplate] = useState<string>('daily_companion');
  const [customId, setCustomId] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Guided conversational creation
  const [session, setSession] = useState<CreationSession | null>(null);
  const [guidedInput, setGuidedInput] = useState('');

  // Card import
  const [cardFile, setCardFile] = useState<File | null>(null);
  const [importId, setImportId] = useState('');
  const [dragOver, setDragOver] = useState(false);

  useEffect(() => {
    if (!open) return;
    setError(null);
    api
      .listTemplates()
      .then((list) => {
        setTemplates(list);
        if (list.length > 0 && !selectedTemplate) {
          setSelectedTemplate(list[0].template_id);
        }
      })
      .catch(() => setTemplates([]));
  }, [api, open]);

  useEffect(() => {
    if (!open || tab !== 'guided' || session) return;
    api
      .creatorStart()
      .then((s) => setSession(s))
      .catch((err) => setError(err instanceof Error ? err.message : '启动引导失败'));
  }, [api, open, tab, session]);

  if (!open) return null;

  const handleClose = () => {
    setSession(null);
    setGuidedInput('');
    setCardFile(null);
    setError(null);
    onClose();
  };

  const handleTemplateCreate = async () => {
    setBusy(true);
    setError(null);
    try {
      const fallbackSlug =
        selectedTemplate === 'daily_companion'
          ? `linwan_${Math.floor(Date.now() % 1000)}`
          : selectedTemplate === 'novel_partner'
            ? `shenyan_${Math.floor(Date.now() % 1000)}`
            : `companion_${Math.floor(Date.now() % 10000)}`;
      const cid = customId.trim() || fallbackSlug;
      const res = await api.createCompanion({
        companion_id: cid,
        template: selectedTemplate || undefined,
        display_name: !selectedTemplate ? displayName.trim() || cid : undefined,
      });
      onNotify('新伴侣已准备好');
      onCreated(res.companion_id);
      handleClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '创建失败');
    } finally {
      setBusy(false);
    }
  };

  const handleGuidedReply = async () => {
    if (!session || !guidedInput.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.creatorAdvance(session.session_id, guidedInput.trim());
      setSession(next);
      setGuidedInput('');
    } catch (err) {
      setError(err instanceof Error ? err.message : '发送失败');
    } finally {
      setBusy(false);
    }
  };

  const handleGuidedConfirm = async () => {
    if (!session) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.creatorConfirm(session.session_id);
      onNotify(`认识新朋友「${session.display_name || res.companion_id}」啦！`);
      onCreated(res.companion_id);
      handleClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setBusy(false);
    }
  };

  const handleImportCard = async () => {
    if (!cardFile) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.importCard(cardFile, importId.trim() || undefined);
      onNotify(
        `已导入「${res.result.name}」${res.result.has_avatar ? '（已自动提取封面头像）' : ''}`
      );
      onCreated(res.result.companion_id);
      handleClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '角色卡导入失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-xs p-4">
      <div className="w-full max-w-xl rounded-3xl border border-[var(--border-warm)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] overflow-hidden animate-bubble">
        <div className="px-6 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between">
          <h2 className="font-serif-warm text-lg font-semibold text-[var(--text-primary)]">
            新建伴侣
          </h2>
          <button
            type="button"
            onClick={handleClose}
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Method Tabs */}
        <div className="px-6 pt-4 flex items-center gap-2">
          {[
            { id: 'template' as const, label: '选温柔模板', icon: Sparkles },
            { id: 'guided' as const, label: '聊几句捏一个', icon: MessageCircleHeart },
            { id: 'import' as const, label: '导入角色卡', icon: Upload },
          ].map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setTab(item.id);
                  setError(null);
                }}
                className={`flex-1 py-2 px-3 rounded-xl border text-[13px] font-medium flex items-center justify-center gap-1.5 transition-colors cursor-pointer ${
                  active
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-warm)] bg-[var(--bg-page)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>

        <div className="p-6 space-y-4">
          {error && (
            <div className="rounded-xl bg-[var(--rose-soft)] px-3.5 py-2.5 text-[12.5px] text-[#9E3D36]">
              {error}
            </div>
          )}

          {/* TAB 1: Built-in Templates */}
          {tab === 'template' && (
            <div className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {templates.map((tpl) => {
                  const active = selectedTemplate === tpl.template_id;
                  const desc =
                    tpl.template_id === 'daily_companion'
                      ? '温和松弛、懂得分寸感的日常陪伴老朋友'
                      : tpl.template_id === 'novel_partner'
                        ? '审美在线、反应敏捷的小说与剧情共创搭档'
                        : tpl.title;
                  return (
                    <button
                      key={tpl.template_id}
                      type="button"
                      onClick={() => setSelectedTemplate(tpl.template_id)}
                      className={`rounded-2xl border p-4 text-left transition-all cursor-pointer ${
                        active
                          ? 'border-[var(--accent)] bg-[var(--accent-soft)]/50'
                          : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/50'
                      }`}
                    >
                      <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                        {tpl.template_id === 'daily_companion'
                          ? '☕ 林晚 · 日常陪伴'
                          : tpl.template_id === 'novel_partner'
                            ? '🪶 沈砚 · 写作搭档'
                            : tpl.title}
                      </div>
                      <p className="mt-1.5 text-[12px] text-[var(--text-secondary)] leading-relaxed">
                        {desc}
                      </p>
                    </button>
                  );
                })}
                <button
                  type="button"
                  onClick={() => setSelectedTemplate('')}
                  className={`rounded-2xl border p-4 text-left transition-all cursor-pointer ${
                    selectedTemplate === ''
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)]/50'
                      : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/50'
                  }`}
                >
                  <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                    ✨ 从空白开始
                  </div>
                  <p className="mt-1.5 text-[12px] text-[var(--text-secondary)] leading-relaxed">
                    自定义名字与性格，慢慢在档案卡里完善
                  </p>
                </button>
              </div>

              {selectedTemplate === '' && (
                <div>
                  <label className="block text-[12px] text-[var(--text-secondary)] mb-1">
                    伴侣昵称
                  </label>
                  <input
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="例如：阿橘"
                    className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3.5 py-2 text-[13.5px] outline-none focus:border-[var(--accent)]"
                  />
                </div>
              )}

              <div>
                <label className="block text-[12px] text-[var(--text-secondary)] mb-1">
                  本地标识名（英文/数字，留空自动生成）
                </label>
                <input
                  value={customId}
                  onChange={(e) => setCustomId(e.target.value)}
                  placeholder="例如：linwan"
                  className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3.5 py-2 text-[13.5px] outline-none focus:border-[var(--accent)]"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-4 py-2 rounded-full text-[13px] text-[var(--text-secondary)] cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleTemplateCreate()}
                  className="px-5 py-2 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-fg)] text-[13px] font-medium cursor-pointer"
                >
                  {busy ? '创建中…' : '立即创建'}
                </button>
              </div>
            </div>
          )}

          {/* TAB 2: Conversational Guided Creator */}
          {tab === 'guided' && (
            <div className="space-y-4">
              {session ? (
                <>
                  <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 max-h-64 overflow-y-auto space-y-3">
                    {session.history.map((h, idx) => (
                      <div key={idx} className="flex justify-end">
                        <div className="rounded-2xl rounded-tr-xs bg-[var(--bg-bubble-user)] px-3.5 py-2 text-[13px] text-[var(--text-primary)]">
                          {h.input}
                        </div>
                      </div>
                    ))}
                    <div className="flex justify-start">
                      <div className="rounded-2xl rounded-tl-xs border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-[13px] text-[var(--text-primary)] leading-relaxed">
                        {session.prompt_to_user}
                      </div>
                    </div>
                  </div>

                  {session.step === 'review' && session.draft ? (
                    <div className="rounded-2xl border border-[var(--accent)]/40 bg-[var(--accent-soft)]/30 p-4 space-y-2">
                      <div className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                        已为你生成「{session.draft.display_name}」的小档案草案
                      </div>
                      <p className="text-[12.5px] text-[var(--text-secondary)]">
                        性格：{session.personality_summary || '温和真诚'} · 说话风格：
                        {session.voice_style || '自然短句'}
                      </p>
                      <div className="pt-2 flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setSession(null)}
                          className="px-4 py-1.5 rounded-full text-[12.5px] text-[var(--text-secondary)] cursor-pointer"
                        >
                          重新捏一个
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleGuidedConfirm()}
                          className="inline-flex items-center gap-1.5 px-5 py-1.5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[13px] font-medium cursor-pointer"
                        >
                          <Check className="h-3.5 w-3.5" />
                          确认认识 TA
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2">
                      <input
                        autoFocus
                        value={guidedInput}
                        onChange={(e) => setGuidedInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void handleGuidedReply();
                        }}
                        placeholder="随手回答一句就好…"
                        className="flex-1 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] px-4 py-2 text-[13.5px] outline-none focus:border-[var(--accent)]"
                      />
                      <button
                        type="button"
                        disabled={busy || !guidedInput.trim()}
                        onClick={() => void handleGuidedReply()}
                        className="h-9 px-4 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-40 text-[var(--accent-fg)] text-[13px] font-medium inline-flex items-center gap-1 cursor-pointer"
                      >
                        下一步
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </>
              ) : (
                <div className="py-10 text-center text-[13px] text-[var(--text-muted)]">
                  正在准备捏人问答…
                </div>
              )}
            </div>
          )}

          {/* TAB 3: Drag & Drop Character Card Import */}
          {tab === 'import' && (
            <div className="space-y-4">
              <label
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragOver(false);
                  const f = e.dataTransfer.files?.[0];
                  if (f) setCardFile(f);
                }}
                className={`block rounded-2xl border-2 border-dashed p-8 text-center transition-colors cursor-pointer ${
                  dragOver
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]/50'
                    : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/60'
                }`}
              >
                <Upload className="h-8 w-8 mx-auto text-[var(--accent)] mb-2" />
                <div className="text-[14px] font-medium text-[var(--text-primary)]">
                  {cardFile ? cardFile.name : '拖入或点击选择角色卡文件'}
                </div>
                <p className="mt-1 text-[12px] text-[var(--text-muted)]">
                  支持 PNG / JSON / .charx（PNG 与 .charx 会自动提取封面作为初始头像）
                </p>
                <input
                  type="file"
                  accept=".png,.json,.charx"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) setCardFile(f);
                  }}
                />
              </label>

              <div>
                <label className="block text-[12px] text-[var(--text-secondary)] mb-1">
                  本地标识名（可选，留空按角色名自动生成）
                </label>
                <input
                  value={importId}
                  onChange={(e) => setImportId(e.target.value)}
                  placeholder="留空即可"
                  className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] px-3.5 py-2 text-[13.5px] outline-none focus:border-[var(--accent)]"
                />
              </div>

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-4 py-2 rounded-full text-[13px] text-[var(--text-secondary)] cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={busy || !cardFile}
                  onClick={() => void handleImportCard()}
                  className="px-5 py-2 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-40 text-[var(--accent-fg)] text-[13px] font-medium cursor-pointer"
                >
                  {busy ? '导入中…' : '导入并创建'}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
