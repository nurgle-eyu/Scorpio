import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  FlaskConical,
  Loader2,
  Moon,
  MoonStar,
  Palette,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sun,
  X,
  XCircle,
  Zap,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type {
  AccentPalette,
  CompanionStatePayload,
  FeaturesConfig,
  ModelSettings,
  ModelTestResult,
  SimpleProvider,
  ThemeMode,
} from '../types';

interface SettingsModalProps {
  api: CompanionApiClient;
  open: boolean;
  isOnboarding: boolean;
  companionId: string | null;
  theme: ThemeMode;
  onChangeTheme: (theme: ThemeMode) => void;
  accent: AccentPalette;
  onChangeAccent: (accent: AccentPalette) => void;
  devMode: boolean;
  onChangeDevMode: (enabled: boolean) => void;
  onClose: () => void;
  onModelUpdated: (settings: ModelSettings) => void;
  onNotify: (msg: string) => void;
}

type SettingsTab = 'model' | 'preferences' | 'appearance' | 'lab';

const MAX_TOKEN_PRESETS: Array<{ value: number | null; label: string; desc: string }> = [
  { value: 4096, label: '4096', desc: '轻量日常' },
  { value: 8192, label: '8192', desc: '默认推荐' },
  { value: 16384, label: '16384', desc: '长章节 / RP' },
  { value: 32768, label: '32768', desc: '超长 / 推理' },
  { value: null, label: '自动不限制', desc: '沿用模型上限' },
];

const ACCENT_OPTIONS: Array<{
  id: AccentPalette;
  label: string;
  desc: string;
  swatch: string;
}> = [
  { id: 'graphite', label: '极简墨黑', desc: '默认黑白极简', swatch: '#18181B' },
  { id: 'indigo', label: '晴空靛蓝', desc: '清澈理性蓝', swatch: '#4F46E5' },
  { id: 'emerald', label: '松烟青绿', desc: '柔和自然绿', swatch: '#059669' },
  { id: 'violet', label: '暮云紫罗', desc: '静谧暮色紫', swatch: '#7C3AED' },
  { id: 'rose', label: '樱绯玫瑰', desc: '明快绯红粉', swatch: '#E11D48' },
  { id: 'amber', label: '暖陶琥珀', desc: '复古暖陶橙', swatch: '#C86D4E' },
];

export function SettingsModal({
  api,
  open,
  isOnboarding,
  companionId,
  theme,
  onChangeTheme,
  accent,
  onChangeAccent,
  devMode,
  onChangeDevMode,
  onClose,
  onModelUpdated,
  onNotify,
}: SettingsModalProps) {
  const [tab, setTab] = useState<SettingsTab>('model');

  // Model config form
  const [provider, setProvider] = useState<SimpleProvider>('openai_compatible');
  const [baseUrl, setBaseUrl] = useState('https://api.deepseek.com/v1');
  const [modelName, setModelName] = useState('deepseek-chat');
  const [apiKey, setApiKey] = useState('');
  const [maskedKey, setMaskedKey] = useState('');
  const [hasKey, setHasKey] = useState(false);
  const [maxTokens, setMaxTokens] = useState<number | null>(8192);
  const [disableThinking, setDisableThinking] = useState(false);

  const [showAdvancedSlots, setShowAdvancedSlots] = useState(false);
  const [useSameForAll, setUseSameForAll] = useState(true);
  const [memProvider, setMemProvider] = useState<SimpleProvider>('openai_compatible');
  const [memBaseUrl, setMemBaseUrl] = useState('');
  const [memModel, setMemModel] = useState('');
  const [memApiKey, setMemApiKey] = useState('');
  const [writeEnabled, setWriteEnabled] = useState(false);
  const [writeProvider, setWriteProvider] = useState<SimpleProvider>('openai_compatible');
  const [writeBaseUrl, setWriteBaseUrl] = useState('');
  const [writeModel, setWriteModel] = useState('');
  const [writeApiKey, setWriteApiKey] = useState('');

  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ModelTestResult | null>(null);
  const [savingModel, setSavingModel] = useState(false);
  const [modelError, setModelError] = useState<string | null>(null);

  // Companion preferences & state
  const [features, setFeatures] = useState<FeaturesConfig | null>(null);
  const [statePayload, setStatePayload] = useState<CompanionStatePayload | null>(null);
  const [rollbackVer, setRollbackVer] = useState<number | ''>('');

  useEffect(() => {
    if (!open) return;
    if (isOnboarding) setTab('model');
    setTestResult(null);
    setModelError(null);
    api
      .getModelSettings()
      .then((s) => {
        setProvider(isOnboarding && s.provider === 'mock' ? 'openai_compatible' : s.provider);
        setBaseUrl(
          s.base_url ||
            (s.provider === 'ollama' ? 'http://127.0.0.1:11434' : 'https://api.deepseek.com/v1')
        );
        setModelName(s.provider === 'mock' && isOnboarding ? 'deepseek-chat' : s.model);
        setHasKey(s.has_api_key);
        setMaskedKey(s.api_key_masked);
        setApiKey('');
        setMaxTokens(s.max_tokens === undefined ? 8192 : s.max_tokens);
        setDisableThinking(Boolean(s.disable_thinking));
        setUseSameForAll(s.use_same_for_all);
        setMemProvider(s.memory_slot.provider);
        setMemBaseUrl(s.memory_slot.base_url);
        setMemModel(s.memory_slot.model);
        setWriteEnabled(s.writing_slot.enabled);
        setWriteProvider(s.writing_slot.provider);
        setWriteBaseUrl(s.writing_slot.base_url);
        setWriteModel(s.writing_slot.model);
      })
      .catch(() => {});

    if (companionId) {
      api
        .getCompanionConfig(companionId)
        .then((res) => setFeatures(res.features))
        .catch(() => setFeatures(null));
      api
        .getCompanionState(companionId)
        .then((st) => {
          setStatePayload(st);
          const latest = st.versions[st.versions.length - 1]?.version;
          setRollbackVer(latest ?? '');
        })
        .catch(() => setStatePayload(null));
    }
  }, [api, open, companionId, isOnboarding]);

  if (!open) return null;

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    setModelError(null);
    try {
      const res = await api.testModelSettings({
        provider,
        base_url: baseUrl,
        model: modelName,
        api_key: apiKey.trim() || undefined,
      });
      setTestResult(res);
    } catch (err) {
      setModelError(err instanceof Error ? err.message : '测试失败');
    } finally {
      setTesting(false);
    }
  };

  const handleSaveModel = async (overrideProvider?: SimpleProvider) => {
    const activeProv = overrideProvider || provider;
    setSavingModel(true);
    setModelError(null);
    try {
      const res = await api.updateModelSettings({
        provider: activeProv,
        base_url: activeProv === 'mock' ? '' : baseUrl,
        model: activeProv === 'mock' ? 'mock-chat' : modelName,
        api_key: activeProv === 'openai_compatible' ? apiKey.trim() || undefined : undefined,
        max_tokens: maxTokens,
        disable_thinking: disableThinking,
        use_same_for_all: activeProv === 'mock' ? true : useSameForAll,
        memory_override:
          !useSameForAll && activeProv !== 'mock'
            ? {
                enabled: true,
                provider: memProvider,
                base_url: memBaseUrl,
                model: memModel,
                api_key: memApiKey.trim() || undefined,
              }
            : undefined,
        writing_override:
          !useSameForAll && writeEnabled && activeProv !== 'mock'
            ? {
                enabled: true,
                provider: writeProvider,
                base_url: writeBaseUrl,
                model: writeModel,
                api_key: writeApiKey.trim() || undefined,
              }
            : undefined,
      });
      setHasKey(res.has_api_key);
      setMaskedKey(res.api_key_masked);
      setApiKey('');
      onModelUpdated(res);
      onNotify(
        activeProv === 'mock'
          ? '已进入离线试玩模式'
          : '模型设置已保存，立即生效'
      );
      if (isOnboarding) onClose();
    } catch (err) {
      setModelError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSavingModel(false);
    }
  };

  const handlePatchFeature = async (patch: Partial<FeaturesConfig>) => {
    if (!companionId || !features) return;
    const next = { ...features, ...patch };
    setFeatures(next);
    try {
      const res = await api.patchCompanionConfig(companionId, patch);
      setFeatures(res.features);
      onNotify('偏好设置已更新');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '更新失败');
    }
  };

  const handleUndoLatestState = async () => {
    if (!companionId || !statePayload || statePayload.versions.length < 2) {
      onNotify('暂时没有可撤销的历史状态');
      return;
    }
    const prevVersion = statePayload.versions[statePayload.versions.length - 2].version;
    await api.rollbackState(companionId, prevVersion);
    const refreshed = await api.getCompanionState(companionId);
    setStatePayload(refreshed);
    onNotify('已撤销最近一次状态变化');
  };

  const navItems: Array<{ id: SettingsTab; label: string; icon: typeof Cpu }> = [
    { id: 'model', label: '模型与 API', icon: Cpu },
    { id: 'preferences', label: '伴侣偏好', icon: SlidersHorizontal },
    { id: 'appearance', label: '外观与配色', icon: Palette },
    { id: 'lab', label: '高级与实验室', icon: FlaskConical },
  ];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-xs p-4">
      <div className="w-full max-w-3xl max-h-[88vh] rounded-3xl border border-[var(--border-warm)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] flex flex-col overflow-hidden animate-bubble">
        {/* Header */}
        <div className="px-6 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between">
          <div>
            <h2 className="font-serif-warm text-lg font-semibold text-[var(--text-primary)]">
              {isOnboarding ? '欢迎来到 Companion Core · 连接你的模型' : '设置'}
            </h2>
            {isOnboarding && (
              <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
                只需填入接口地址、模型名称和密钥即可开始聊天，也可以先离线试玩体验全部界面。
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="h-8 w-8 rounded-lg hover:bg-[var(--bg-surface-soft)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 flex flex-col sm:flex-row overflow-hidden">
          {/* Settings Left Nav (hidden during onboarding for utmost simplicity) */}
          {!isOnboarding && (
            <nav className="sm:w-48 shrink-0 border-b sm:border-b-0 sm:border-r border-[var(--border-subtle)] bg-[var(--bg-sidebar)]/60 p-3 flex sm:flex-col gap-1 overflow-x-auto">
              {navItems.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={`flex items-center gap-2.5 px-3 py-2 rounded-xl text-[13px] font-medium whitespace-nowrap transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs ring-1 ring-[var(--border-warm)]'
                        : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)]'
                    }`}
                  >
                    <Icon className="h-4 w-4 text-[var(--accent)]" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>
          )}

          {/* Settings Right Content */}
          <div className="flex-1 overflow-y-auto p-6 space-y-5">
            {/* TAB 1: 模型与 API */}
            {tab === 'model' && (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  {[
                    {
                      id: 'openai_compatible' as const,
                      title: '自定义在线 API',
                      badge: '推荐',
                      desc: 'DeepSeek / 智谱 / Kimi / 中转',
                    },
                    {
                      id: 'ollama' as const,
                      title: '本地 Ollama',
                      badge: '离线隐私',
                      desc: '本机模型，无需密钥',
                    },
                    {
                      id: 'mock' as const,
                      title: '先离线试玩',
                      badge: '零配置',
                      desc: '立即体验界面与档案',
                    },
                  ].map((opt) => {
                    const active = provider === opt.id;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          setProvider(opt.id);
                          setTestResult(null);
                          setModelError(null);
                          if (opt.id === 'ollama') {
                            if (!baseUrl || !baseUrl.includes('11434')) {
                              setBaseUrl('http://127.0.0.1:11434');
                            }
                            if (!modelName || modelName === 'mock-chat') {
                              setModelName('qwen2.5:7b');
                            }
                          } else if (opt.id === 'openai_compatible') {
                            if (!baseUrl || baseUrl.includes('11434')) {
                              setBaseUrl('https://api.deepseek.com/v1');
                            }
                            if (!modelName || modelName === 'mock-chat') {
                              setModelName('deepseek-chat');
                            }
                          }
                        }}
                        className={`rounded-2xl border p-3.5 text-left transition-all cursor-pointer ${
                          active
                            ? 'border-[var(--accent)] bg-[var(--accent-soft)]/50'
                            : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/50'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                            {opt.title}
                          </span>
                          <span className="rounded-full bg-[var(--bg-surface)] px-2 py-0.5 text-[10px] text-[var(--accent)] border border-[var(--border-subtle)]">
                            {opt.badge}
                          </span>
                        </div>
                        <p className="mt-1 text-[11.5px] text-[var(--text-muted)]">{opt.desc}</p>
                      </button>
                    );
                  })}
                </div>

                {provider !== 'mock' && (
                  <div className="space-y-3.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4">
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--text-secondary)] mb-1">
                        Base URL（接口地址）
                      </label>
                      <input
                        value={baseUrl}
                        onChange={(e) => setBaseUrl(e.target.value)}
                        placeholder={
                          provider === 'ollama'
                            ? 'http://127.0.0.1:11434'
                            : 'https://api.deepseek.com/v1'
                        }
                        className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-2 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                      />
                    </div>

                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--text-secondary)] mb-1">
                        Model（模型名称）
                      </label>
                      <input
                        value={modelName}
                        onChange={(e) => setModelName(e.target.value)}
                        placeholder={provider === 'ollama' ? 'qwen2.5:7b' : 'deepseek-chat'}
                        className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-2 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                      />
                    </div>

                    {provider === 'openai_compatible' && (
                      <div>
                        <div className="flex items-center justify-between mb-1">
                          <label className="text-[12.5px] font-medium text-[var(--text-secondary)]">
                            API Key（密钥，仅存本地 .env）
                          </label>
                          {hasKey && (
                            <span className="text-[11.5px] text-[var(--sage)]">
                              已保存：{maskedKey}
                            </span>
                          )}
                        </div>
                        <input
                          type="password"
                          value={apiKey}
                          onChange={(e) => setApiKey(e.target.value)}
                          placeholder={
                            hasKey ? '留空则继续沿用已保存的密钥' : '粘贴你的 API Key（如 sk-...）'
                          }
                          className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-2 text-[13.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                        />
                      </div>
                    )}

                    {/* Output Token Budget & Thinking Control */}
                    <div className="pt-2 border-t border-[var(--border-subtle)] space-y-3">
                      <div>
                        <div className="flex items-center justify-between mb-1.5">
                          <label className="text-[12.5px] font-medium text-[var(--text-secondary)]">
                            输出长度上限（max_tokens）
                          </label>
                          <span className="text-[11px] text-[var(--text-muted)]">
                            {maxTokens === null ? '自动（不传上限）' : `${maxTokens} tokens`}
                          </span>
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-5 gap-1.5">
                          {MAX_TOKEN_PRESETS.map((preset) => {
                            const active = maxTokens === preset.value;
                            return (
                              <button
                                key={String(preset.value)}
                                type="button"
                                onClick={() => setMaxTokens(preset.value)}
                                className={`rounded-xl border px-2.5 py-2 text-left transition-all cursor-pointer ${
                                  active
                                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                                    : 'border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)]/50'
                                }`}
                              >
                                <div className="text-[12px] font-semibold text-[var(--text-primary)]">
                                  {preset.label}
                                </div>
                                <div className="text-[10.5px] text-[var(--text-muted)] mt-0.5">
                                  {preset.desc}
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <label className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-2.5 cursor-pointer">
                        <div className="flex items-start gap-2.5">
                          <Zap className="h-4 w-4 text-[var(--accent)] mt-0.5 shrink-0" />
                          <div>
                            <div className="text-[12.5px] font-medium text-[var(--text-primary)]">
                              快速响应（关闭深度思考）
                            </div>
                            <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5 leading-snug">
                              对 GLM / Qwen / DeepSeek 等思考模型跳过冗长隐形思维链，日常陪伴与快节奏 RP 首字更快。
                            </div>
                          </div>
                        </div>
                        <input
                          type="checkbox"
                          checked={disableThinking}
                          onChange={(e) => setDisableThinking(e.target.checked)}
                          className="h-4 w-4 accent-[var(--accent)] shrink-0"
                        />
                      </label>
                    </div>

                    {/* Collapsible Advanced Heterogeneous Slots */}
                    <div className="pt-1 border-t border-[var(--border-subtle)]">
                      <button
                        type="button"
                        onClick={() => setShowAdvancedSlots((v) => !v)}
                        className="inline-flex items-center gap-1 text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        {showAdvancedSlots ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                        分别指定记忆 / 写作模型（可选）
                      </button>

                      {showAdvancedSlots && (
                        <div className="mt-3 space-y-3 text-[12.5px]">
                          <label className="flex items-center gap-2 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={useSameForAll}
                              onChange={(e) => setUseSameForAll(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            <span>默认将主模型复用到对话、记忆整理与写作</span>
                          </label>

                          {!useSameForAll && (
                            <div className="space-y-3 pl-2 border-l-2 border-[var(--border-warm)]">
                              <div className="space-y-2">
                                <div className="font-medium text-[var(--text-primary)]">
                                  记忆整理模型（Memory Slot）
                                </div>
                                <div className="grid grid-cols-2 gap-2">
                                  <input
                                    value={memBaseUrl}
                                    onChange={(e) => setMemBaseUrl(e.target.value)}
                                    placeholder="Base URL（留空沿用主地址）"
                                    className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                  />
                                  <input
                                    value={memModel}
                                    onChange={(e) => setMemModel(e.target.value)}
                                    placeholder="模型名称"
                                    className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                  />
                                </div>
                                <input
                                  type="password"
                                  value={memApiKey}
                                  onChange={(e) => setMemApiKey(e.target.value)}
                                  placeholder="单独的 API Key（可选）"
                                  className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                />
                              </div>

                              <div className="space-y-2">
                                <label className="flex items-center gap-2 cursor-pointer font-medium text-[var(--text-primary)]">
                                  <input
                                    type="checkbox"
                                    checked={writeEnabled}
                                    onChange={(e) => setWriteEnabled(e.target.checked)}
                                    className="accent-[var(--accent)]"
                                  />
                                  单独指定写作模型（Writing Slot）
                                </label>
                                {writeEnabled && (
                                  <>
                                    <div className="grid grid-cols-2 gap-2">
                                      <input
                                        value={writeBaseUrl}
                                        onChange={(e) => setWriteBaseUrl(e.target.value)}
                                        placeholder="Base URL（留空沿用主地址）"
                                        className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                      />
                                      <input
                                        value={writeModel}
                                        onChange={(e) => setWriteModel(e.target.value)}
                                        placeholder="写作模型名称"
                                        className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                      />
                                    </div>
                                    <input
                                      type="password"
                                      value={writeApiKey}
                                      onChange={(e) => setWriteApiKey(e.target.value)}
                                      placeholder="单独的 API Key（可选）"
                                      className="w-full rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1.5"
                                    />
                                  </>
                                )}
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {modelError && (
                  <div className="rounded-xl bg-[var(--rose-soft)] px-3.5 py-2.5 text-[12.5px] text-[#9E3D36]">
                    {modelError}
                  </div>
                )}

                {testResult && (
                  <div
                    className={`rounded-2xl px-4 py-3 text-[13px] flex items-start gap-2.5 ${
                      testResult.ok
                        ? 'bg-[var(--sage-soft)] text-[var(--sage)]'
                        : 'bg-[var(--rose-soft)] text-[#9E3D36]'
                    }`}
                  >
                    {testResult.ok ? (
                      <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0" />
                    ) : (
                      <XCircle className="h-4 w-4 mt-0.5 shrink-0" />
                    )}
                    <div>
                      <div className="font-medium">{testResult.message}</div>
                      {testResult.latency_ms > 0 && (
                        <div className="text-[11.5px] opacity-80 mt-0.5">
                          耗时 {testResult.latency_ms} ms
                        </div>
                      )}
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <button
                    type="button"
                    disabled={testing}
                    onClick={() => void handleTest()}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)] px-4 py-2 text-[13px] font-medium text-[var(--text-primary)] cursor-pointer"
                  >
                    {testing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    测试连接
                  </button>

                  <div className="flex items-center gap-2">
                    {isOnboarding && provider !== 'mock' && (
                      <button
                        type="button"
                        onClick={() => void handleSaveModel('mock')}
                        className="px-4 py-2 rounded-full text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        先离线试玩
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={savingModel}
                      onClick={() => void handleSaveModel()}
                      className="rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-[var(--accent-fg)] px-5 py-2 text-[13px] font-medium cursor-pointer"
                    >
                      {savingModel ? '保存中…' : '保存并使用'}
                    </button>
                  </div>
                </div>
              </>
            )}

            {/* TAB 2: 伴侣偏好（人话开关） */}
            {tab === 'preferences' && (
              <div className="space-y-4">
                {!features ? (
                  <div className="text-[13px] text-[var(--text-muted)]">请先选择一位伴侣</div>
                ) : (
                  <>
                    <div className="space-y-2.5">
                      {[
                        {
                          key: 'multi_bubble_pacing' as const,
                          title: '分条发消息',
                          desc: '像熟人发微信一样拆成自然短气泡，不一次吐一大段',
                        },
                        {
                          key: 'relationship_friction' as const,
                          title: '慢慢熟悉（关系阻力）',
                          desc: '保留真实的分寸感，不会一上来就过度亲密或盲目顺从',
                        },
                        {
                          key: 'temporal_awareness' as const,
                          title: '感知时间流逝',
                          desc: '隔了几天再聊或深夜未睡时，TA 会自然留意到时间差',
                        },
                        {
                          key: 'character_lorebook' as const,
                          title: '角色背景世界书',
                          desc: '聊到相关设定关键词时自动唤起角色背景细节',
                        },
                        {
                          key: 'mental_crisis_guard' as const,
                          title: '心理关怀保护',
                          desc: '遇到情绪极度低落或危机时温和破壁，提供现实支持信息',
                        },
                      ].map((item) => (
                        <label
                          key={item.key}
                          className="flex items-center justify-between gap-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] px-4 py-3 cursor-pointer"
                        >
                          <div>
                            <div className="text-[13.5px] font-medium text-[var(--text-primary)]">
                              {item.title}
                            </div>
                            <div className="text-[12px] text-[var(--text-muted)] mt-0.5">
                              {item.desc}
                            </div>
                          </div>
                          <input
                            type="checkbox"
                            checked={features[item.key]}
                            onChange={(e) =>
                              void handlePatchFeature({ [item.key]: e.target.checked })
                            }
                            className="h-4 w-4 accent-[var(--accent)] shrink-0"
                          />
                        </label>
                      ))}
                    </div>

                    <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 flex items-center justify-between gap-3">
                      <div>
                        <div className="text-[13.5px] font-medium text-[var(--text-primary)]">
                          撤销最近一次关系/情绪状态变化
                        </div>
                        <div className="text-[12px] text-[var(--text-muted)] mt-0.5">
                          觉得刚刚的相处状态变化不合适时，可以一键回到上一个版本
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleUndoLatestState()}
                        className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)] px-3.5 py-1.5 text-[12.5px] text-[var(--text-primary)] shrink-0 cursor-pointer"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        撤销最近状态
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}

            {/* TAB 3: 外观与配色 */}
            {tab === 'appearance' && (
              <div className="space-y-6">
                <div className="space-y-3">
                  <div className="text-[13px] font-medium text-[var(--text-secondary)]">
                    明暗外观模式
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    {[
                      { id: 'light' as const, label: '纯净白', icon: Sun, preview: '#FFFFFF' },
                      { id: 'dark' as const, label: '深邃黑', icon: Moon, preview: '#111113' },
                      {
                        id: 'system' as const,
                        label: '跟随系统',
                        icon: Palette,
                        preview: 'linear-gradient(135deg,#FFFFFF 50%,#111113 50%)',
                      },
                    ].map((opt) => {
                      const Icon = opt.icon;
                      const active = theme === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => onChangeTheme(opt.id)}
                          className={`rounded-2xl border p-4 text-left space-y-3 cursor-pointer transition-all ${
                            active
                              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                              : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/50'
                          }`}
                        >
                          <div
                            className="h-10 w-full rounded-xl border border-[var(--border-warm)]"
                            style={{ background: opt.preview }}
                          />
                          <div className="flex items-center gap-1.5 text-[13px] font-medium text-[var(--text-primary)]">
                            <Icon className="h-4 w-4 text-[var(--accent)]" />
                            <span>{opt.label}</span>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text-secondary)]">
                      主题强调色
                    </div>
                    <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                      默认使用克制的极简黑白无彩色，你也可以随时切换喜欢的点缀色。
                    </div>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                    {ACCENT_OPTIONS.map((opt) => {
                      const active = accent === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => onChangeAccent(opt.id)}
                          className={`rounded-2xl border px-3.5 py-3 text-left flex items-center gap-3 cursor-pointer transition-all ${
                            active
                              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                              : 'border-[var(--border-warm)] bg-[var(--bg-page)] hover:border-[var(--accent)]/50'
                          }`}
                        >
                          <span
                            className="h-7 w-7 rounded-full shrink-0 flex items-center justify-center ring-1 ring-black/10"
                            style={{ backgroundColor: opt.swatch }}
                          >
                            {active && <Check className="h-3.5 w-3.5 text-white" />}
                          </span>
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-[var(--text-primary)] truncate">
                              {opt.label}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)] truncate">
                              {opt.desc}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            )}

            {/* TAB 4: 高级与实验室（默认关闭的开发者模式） */}
            {tab === 'lab' && (
              <div className="space-y-4">
                <label className="flex items-center justify-between gap-4 rounded-2xl border border-[var(--border-warm)] bg-[var(--bg-page)] p-4 cursor-pointer">
                  <div>
                    <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                      开发者模式
                    </div>
                    <div className="text-[12px] text-[var(--text-muted)] mt-0.5 leading-relaxed">
                      开启后解锁 Context X-Ray 透视、Time-Travel 时间快进、手动 Auto Dream、原始 Markdown 源码编辑、重建 SQLite 索引与 state.json 版本回滚。
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={devMode}
                    onChange={(e) => onChangeDevMode(e.target.checked)}
                    className="h-5 w-5 accent-[var(--accent)] shrink-0"
                  />
                </label>

                {devMode && companionId && (
                  <div className="space-y-4 animate-bubble">
                    {features && (
                      <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
                        <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                          底层引擎参数
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12.5px]">
                          <div>
                            <label className="block text-[var(--text-muted)] mb-1">
                              连发防抖窗口（ms）
                            </label>
                            <input
                              type="number"
                              min={0}
                              max={10000}
                              step={100}
                              value={features.input_debounce_ms}
                              onChange={(e) =>
                                void handlePatchFeature({
                                  input_debounce_ms: Number(e.target.value) || 0,
                                })
                              }
                              className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1.5"
                            />
                          </div>
                          <div>
                            <label className="block text-[var(--text-muted)] mb-1">
                              去 AI 味策略（character_strategy）
                            </label>
                            <select
                              value={features.character_strategy}
                              onChange={(e) =>
                                void handlePatchFeature({
                                  character_strategy: e.target
                                    .value as FeaturesConfig['character_strategy'],
                                })
                              }
                              className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3 py-1.5"
                            >
                              <option value="skill_injected">skill_injected（推荐）</option>
                              <option value="soul_plus_anchors">soul_plus_anchors</option>
                              <option value="raw_persona">raw_persona</option>
                            </select>
                          </div>
                        </div>
                      </div>
                    )}

                    <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={async () => {
                          await api.runAutoDream(companionId);
                          onNotify('Auto Dream 已执行完成');
                        }}
                        className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] px-3.5 py-1.5 text-[12.5px] font-medium cursor-pointer"
                      >
                        <MoonStar className="h-3.5 w-3.5" />
                        立即执行 Auto Dream
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await api.rebuildIndex(companionId);
                          onNotify('SQLite 索引已从 Markdown 真相源重建');
                        }}
                        className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-[12.5px] text-[var(--text-primary)] cursor-pointer"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        重建 SQLite 索引
                      </button>
                    </div>

                    {statePayload && (
                      <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-page)] p-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                            state.json 快照与版本回滚
                          </div>
                          <div className="flex items-center gap-2">
                            <select
                              value={rollbackVer}
                              onChange={(e) => setRollbackVer(Number(e.target.value))}
                              className="rounded-lg border border-[var(--border-warm)] bg-[var(--bg-surface)] px-2.5 py-1 text-[12px]"
                            >
                              {statePayload.versions.map((v) => (
                                <option key={v.version} value={v.version}>
                                  v{v.version} · {v.reason}
                                </option>
                              ))}
                            </select>
                            <button
                              type="button"
                              disabled={rollbackVer === ''}
                              onClick={async () => {
                                if (rollbackVer === '') return;
                                await api.rollbackState(companionId, Number(rollbackVer));
                                const refreshed = await api.getCompanionState(companionId);
                                setStatePayload(refreshed);
                                onNotify(`已回滚至版本 v${rollbackVer}`);
                              }}
                              className="px-3 py-1 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] cursor-pointer"
                            >
                              回滚
                            </button>
                          </div>
                        </div>
                        <pre className="rounded-xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] p-3 text-[11.5px] overflow-x-auto max-h-44">
                          {JSON.stringify(statePayload.state, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
