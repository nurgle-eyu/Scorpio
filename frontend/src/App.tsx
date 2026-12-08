import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CompanionApiClient,
  detectDesktopBootstrap,
  getSavedToken,
  saveSessionToken,
} from './api';
import { ChatStage } from './components/ChatStage';
import { ConnectModal } from './components/ConnectModal';
import { CreateCompanionModal } from './components/CreateCompanionModal';
import { LorebookManager } from './components/LorebookManager';
import { PresetDrawer } from './components/PresetDrawer';
import { RightDrawer } from './components/RightDrawer';
import { SettingsModal } from './components/SettingsModal';
import { Sidebar } from './components/Sidebar';
import { VarsPanel } from './components/VarsPanel';
import { WritingStudio } from './components/WritingStudio';
import { XRayModal } from './components/XRayModal';
import type {
  AccentPalette,
  AvatarPreset,
  ChatConnectionStatus,
  ChatMessageItem,
  CompanionGreeting,
  CompanionSummary,
  ConversationTreePayload,
  DrawerTab,
  InteractionMode,
  ModelSettings,
  QuickActionItem,
  RecalledNote,
  SwipeSiblingSummary,
  ThemeMode,
  ToolConfirmCard,
} from './types';

const THEME_KEY = 'companion_core_theme';
const ACCENT_KEY = 'companion_core_accent';
const DEV_MODE_KEY = 'companion_core_dev_mode';
const ONBOARDING_DISMISSED_KEY = 'companion_core_onboarding_done';
const VALID_ACCENTS: AccentPalette[] = ['graphite', 'indigo', 'emerald', 'violet', 'rose', 'amber'];

export function App() {
  const [api] = useState(() => new CompanionApiClient(getSavedToken()));
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [isDesktopMode, setIsDesktopMode] = useState(false);

  // Theme, Accent Palette & Developer Mode (default: light + graphite monochrome, dev OFF)
  const [theme, setTheme] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem(THEME_KEY);
    return saved === 'dark' || saved === 'light' || saved === 'system' ? saved : 'light';
  });
  const [accent, setAccent] = useState<AccentPalette>(() => {
    const saved = localStorage.getItem(ACCENT_KEY);
    return saved && VALID_ACCENTS.includes(saved as AccentPalette)
      ? (saved as AccentPalette)
      : 'graphite';
  });
  const [devMode, setDevMode] = useState<boolean>(() => {
    return localStorage.getItem(DEV_MODE_KEY) === 'true';
  });

  // Layout state
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => window.matchMedia('(max-width: 639px)').matches
  );
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<DrawerTab>('profile');
  const [presetDrawerOpen, setPresetDrawerOpen] = useState(false);
  const [varsDrawerOpen, setVarsDrawerOpen] = useState(false);
  const [lorebookDrawerOpen, setLorebookDrawerOpen] = useState(false);
  const [varsRefreshKey, setVarsRefreshKey] = useState(0);
  const [createOpen, setCreateOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [isOnboarding, setIsOnboarding] = useState(false);
  const [xrayTurnId, setXrayTurnId] = useState<string | null>(null);

  // Domain state
  const [companions, setCompanions] = useState<CompanionSummary[]>([]);
  const [presets, setPresets] = useState<AvatarPreset[]>([]);
  const [activeCompanionId, setActiveCompanionId] = useState<string | null>(null);
  const [mode, setMode] = useState<InteractionMode>('chat');
  const [activeWorkspaceId, setActiveWorkspaceId] = useState('story_01');
  const [modelSettings, setModelSettings] = useState<ModelSettings | null>(null);
  const [virtualClock, setVirtualClock] = useState('');
  const [greetings, setGreetings] = useState<CompanionGreeting[]>([]);
  const [activeGreetingIndex, setActiveGreetingIndex] = useState(0);
  const [siblingsByGroup, setSiblingsByGroup] = useState<Record<string, SwipeSiblingSummary[]>>(
    {}
  );

  // Chat & WS state
  const [messagesByCompanion, setMessagesByCompanion] = useState<Record<string, ChatMessageItem[]>>(
    {}
  );
  const [connectionStatus, setConnectionStatus] = useState<ChatConnectionStatus>('connecting');
  const [isGenerating, setIsGenerating] = useState(false);
  const [pendingTools, setPendingTools] = useState<ToolConfirmCard[]>([]);
  const [toast, setToast] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectRef = useRef<(() => void) | null>(null);
  const activeTurnsRef = useRef(new Set<string>());
  const toastTimerRef = useRef<number | null>(null);
  const sessionIdRef = useRef<string>('main_desktop');

  useEffect(() => {
    const narrow = window.matchMedia('(max-width: 639px)');
    const update = () => setSidebarCollapsed(narrow.matches);
    narrow.addEventListener('change', update);
    return () => narrow.removeEventListener('change', update);
  }, []);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3200);
  }, []);

  // Apply pure-white light or deep-dark theme + accent palette
  useEffect(() => {
    localStorage.setItem(THEME_KEY, theme);
    const root = document.documentElement;
    const apply = () => {
      const dark =
        theme === 'dark' ||
        (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
      root.classList.toggle('dark', dark);
    };
    apply();
    if (theme === 'system') {
      const mq = window.matchMedia('(prefers-color-scheme: dark)');
      mq.addEventListener('change', apply);
      return () => mq.removeEventListener('change', apply);
    }
  }, [theme]);

  useEffect(() => {
    localStorage.setItem(ACCENT_KEY, accent);
    document.documentElement.dataset.accent = accent;
  }, [accent]);

  const handleToggleDevMode = useCallback((enabled: boolean) => {
    setDevMode(enabled);
    localStorage.setItem(DEV_MODE_KEY, enabled ? 'true' : 'false');
    showToast(enabled ? '已开启开发者模式' : '已切换回简洁普通模式');
  }, [showToast]);

  const refreshCompanions = useCallback(
    async (selectId?: string) => {
      const list = await api.listCompanions();
      setCompanions(list);
      setActiveCompanionId((prev) => {
        if (selectId && list.some((c) => c.companion_id === selectId)) return selectId;
        if (prev && list.some((c) => c.companion_id === prev)) return prev;
        return list[0]?.companion_id ?? null;
      });
    },
    [api]
  );

  const bootstrapSession = useCallback(
    async (token: string, persistToSession = true) => {
      setConnecting(true);
      setConnectError(null);
      api.setToken(token);
      try {
        const [compList, presetList, modelCfg] = await Promise.all([
          api.listCompanions(),
          api.listAvatarPresets(),
          api.getModelSettings().catch(() => null),
        ]);
        if (persistToSession) saveSessionToken(token);
        setCompanions(compList);
        setPresets(presetList);
        setModelSettings(modelCfg);
        setActiveCompanionId((prev) =>
          prev && compList.some((c) => c.companion_id === prev)
            ? prev
            : (compList[0]?.companion_id ?? null)
        );
        setConnected(true);

        if (
          modelCfg?.needs_onboarding &&
          localStorage.getItem(ONBOARDING_DISMISSED_KEY) !== 'true'
        ) {
          setIsOnboarding(true);
          setSettingsOpen(true);
        }
      } catch (err) {
        api.setToken('');
        saveSessionToken('');
        setConnected(false);
        setConnectError(
          err instanceof Error ? err.message : '连接失败，请核对本地访问口令'
        );
      } finally {
        setConnecting(false);
      }
    },
    [api]
  );

  // Auto-connect via desktop pywebview bridge OR saved session token
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const desktop = await detectDesktopBootstrap();
      if (cancelled) return;
      if (desktop?.token) {
        setIsDesktopMode(true);
        await bootstrapSession(desktop.token, false);
        return;
      }
      const saved = getSavedToken();
      if (saved) {
        await bootstrapSession(saved, true);
        return;
      }
      setConnecting(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [bootstrapSession]);

  // Connect WebSocket for active companion
  useEffect(() => {
    if (!connected || !activeCompanionId) return;

    let retryTimer: number | undefined;
    let retryDelay = 1000;

    const endActiveTurns = () => {
      const turns = new Set(activeTurnsRef.current);
      activeTurnsRef.current.clear();
      setIsGenerating(false);
      setPendingTools([]);
      if (turns.size > 0) {
        setMessagesByCompanion((prev) => ({
          ...prev,
          [activeCompanionId]: (prev[activeCompanionId] || []).map((msg) =>
            msg.turnId && turns.has(msg.turnId) ? { ...msg, streaming: false } : msg
          ),
        }));
      }
    };

    const handleMessage = (ev: MessageEvent) => {
      if (ev.currentTarget !== wsRef.current) return;
      try {
        const data = JSON.parse(String(ev.data)) as Record<string, unknown>;
        const evType = String(data.type || '');
        const cid = activeCompanionId;

        if (evType === 'turn_started') {
          const turnId = String(data.turn_id || '');
          activeTurnsRef.current.add(turnId);
          setIsGenerating(true);
        } else if (evType === 'bubble_delta') {
          const turnId = String(data.turn_id || '');
          const bubbleIdx = Number(data.bubble_index ?? 0);
          const delta = String(data.delta || '');
          setMessagesByCompanion((prev) => {
            const list = [...(prev[cid] || [])];
            const existingIdx = list.findIndex(
              (m) => m.role === 'assistant' && m.turnId === turnId
            );
            if (existingIdx === -1) {
              const bubbles: string[] = [];
              bubbles[bubbleIdx] = delta;
              list.push({
                id: `asst_${turnId}`,
                role: 'assistant',
                turnId,
                bubbles: bubbles.map((b) => b || ''),
                timestamp: new Date().toISOString(),
                streaming: true,
              });
            } else {
              const target = { ...list[existingIdx], bubbles: [...list[existingIdx].bubbles] };
              target.bubbles[bubbleIdx] = (target.bubbles[bubbleIdx] || '') + delta;
              list[existingIdx] = target;
            }
            return { ...prev, [cid]: list };
          });
        } else if (evType === 'bubble_done') {
          const turnId = String(data.turn_id || '');
          const bubbleIdx = Number(data.bubble_index ?? 0);
          const content = String(data.content || '');
          const displayContent =
            typeof data.display_content === 'string' ? data.display_content : content;
          setMessagesByCompanion((prev) => {
            const list = [...(prev[cid] || [])];
            const existingIdx = list.findIndex(
              (m) => m.role === 'assistant' && m.turnId === turnId
            );
            if (existingIdx === -1) {
              const bubbles: string[] = [];
              const displayBubbles: string[] = [];
              bubbles[bubbleIdx] = content;
              displayBubbles[bubbleIdx] = displayContent;
              list.push({
                id: `asst_${turnId}`,
                role: 'assistant',
                turnId,
                bubbles: bubbles.map((b) => b || ''),
                displayBubbles: displayBubbles.map((b) => b || ''),
                timestamp: new Date().toISOString(),
                streaming: true,
              });
            } else {
              const target = {
                ...list[existingIdx],
                bubbles: [...list[existingIdx].bubbles],
                displayBubbles: [
                  ...(list[existingIdx].displayBubbles || list[existingIdx].bubbles),
                ],
              };
              target.bubbles[bubbleIdx] = content;
              target.displayBubbles[bubbleIdx] = displayContent;
              list[existingIdx] = target;
            }
            return { ...prev, [cid]: list };
          });
        } else if (evType === 'turn_completed') {
          const turnId = String(data.turn_id || '');
          const summary = (data.trace_summary || {}) as Record<string, unknown>;
          const treeMeta = (data.tree || {}) as Record<string, unknown>;
          const recalled = Array.isArray(summary.recalled_notes)
            ? (summary.recalled_notes as RecalledNote[])
            : [];
          const finalBubbles = Array.isArray(data.bubbles)
            ? data.bubbles.map((b) => String(b ?? '')).filter((b) => b.length > 0)
            : null;
          const finalDisplayBubbles = Array.isArray(data.display_bubbles)
            ? data.display_bubbles.map((b) => String(b ?? ''))
            : null;
          const quickActions = Array.isArray(data.quick_actions)
            ? (data.quick_actions as QuickActionItem[])
            : [];
          const userNodeId =
            typeof treeMeta.user_node_id === 'string' ? treeMeta.user_node_id : undefined;
          const asstNodeId =
            typeof treeMeta.assistant_node_id === 'string'
              ? treeMeta.assistant_node_id
              : undefined;
          const asstSwipeGroupId =
            typeof treeMeta.swipe_group_id === 'string' ? treeMeta.swipe_group_id : undefined;
          const asstSwipeIndex =
            typeof treeMeta.swipe_index === 'number' ? treeMeta.swipe_index : 0;
          const asstStateVer =
            typeof treeMeta.state_version === 'number' ? treeMeta.state_version : null;

          activeTurnsRef.current.delete(turnId);
          setIsGenerating(activeTurnsRef.current.size > 0);
          setVarsRefreshKey((k) => k + 1);
          setMessagesByCompanion((prev) => {
            const current = [...(prev[cid] || [])];
            if (userNodeId) {
              for (let i = current.length - 1; i >= 0; i -= 1) {
                if (current[i].role === 'user' && !current[i].nodeId) {
                  current[i] = {
                    ...current[i],
                    nodeId: userNodeId,
                    swipeGroupId: `sg_${userNodeId}`,
                    swipeIndex: 0,
                  };
                  break;
                }
              }
            }
            const exists = current.some((m) => m.role === 'assistant' && m.turnId === turnId);
            if (!exists && finalBubbles && finalBubbles.length > 0) {
              return {
                ...prev,
                [cid]: [
                  ...current,
                  {
                    id: `asst_${turnId}`,
                    role: 'assistant',
                    turnId,
                    nodeId: asstNodeId,
                    swipeGroupId: asstSwipeGroupId,
                    swipeIndex: asstSwipeIndex,
                    stateVersion: asstStateVer,
                    bubbles: finalBubbles,
                    displayBubbles: finalDisplayBubbles || finalBubbles,
                    quickActions,
                    timestamp: new Date().toISOString(),
                    streaming: false,
                    recalledNotes: recalled,
                    crisisTriggered: Boolean(summary.crisis_triggered),
                  },
                ],
              };
            }
            const list = current.map((m) =>
              m.role === 'assistant' && m.turnId === turnId
                ? {
                    ...m,
                    nodeId: asstNodeId ?? m.nodeId,
                    swipeGroupId: asstSwipeGroupId ?? m.swipeGroupId,
                    swipeIndex: asstSwipeIndex,
                    stateVersion: asstStateVer,
                    bubbles: finalBubbles && finalBubbles.length > 0 ? finalBubbles : m.bubbles,
                    displayBubbles:
                      finalDisplayBubbles && finalDisplayBubbles.length > 0
                        ? finalDisplayBubbles
                        : m.displayBubbles,
                    quickActions,
                    streaming: false,
                    recalledNotes: recalled,
                    crisisTriggered: Boolean(summary.crisis_triggered),
                  }
                : m
            );
            return { ...prev, [cid]: list };
          });
        } else if (evType === 'turn_interrupted') {
          const turnId = String(data.turn_id || '');
          activeTurnsRef.current.delete(turnId);
          setIsGenerating(activeTurnsRef.current.size > 0);
          setPendingTools((prev) => prev.filter((tool) => tool.turn_id !== turnId));
          setMessagesByCompanion((prev) => ({
            ...prev,
            [cid]: (prev[cid] || []).map((msg) =>
              msg.turnId === turnId ? { ...msg, streaming: false } : msg
            ),
          }));
          showToast('已停止生成');
        } else if (evType === 'tool_event') {
          const callId = String(data.call_id || '');
          const toolName = String(data.tool_name || '');
          const status = String(data.status || '');
          const detail = String(data.detail || '');
          if (status === 'confirm_required' || status === 'pending_confirm') {
            setPendingTools((prev) => [
              ...prev.filter((t) => t.call_id !== callId),
              {
                call_id: callId,
                turn_id: String(data.turn_id || ''),
                tool_name: toolName,
                detail,
                status: 'pending',
              },
            ]);
          } else {
            setPendingTools((prev) => prev.filter((t) => t.call_id !== callId));
          }
        } else if (evType === 'dream_notice') {
          const message = String(data.message || '刚刚整理好了日记本');
          showToast(`🌙 ${message}`);
        } else if (evType === 'error') {
          showToast(String(data.detail || '发生了一点小问题'));
        }
      } catch {
        // ignore malformed frames
      }
    };

    const connect = () => {
      window.clearTimeout(retryTimer);
      if (wsRef.current) return;
      setConnectionStatus('connecting');
      const ws = api.buildWebSocket(activeCompanionId, sessionIdRef.current);
      wsRef.current = ws;
      ws.onmessage = handleMessage;
      ws.onopen = () => {
        if (wsRef.current !== ws) return;
        retryDelay = 1000;
        setConnectionStatus('connected');
      };
      ws.onclose = (event) => {
        if (wsRef.current !== ws) return;
        wsRef.current = null;
        endActiveTurns();
        setConnectionStatus('disconnected');
        if (event.code !== 1008) {
          retryTimer = window.setTimeout(connect, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 8000);
        }
      };
    };

    reconnectRef.current = connect;
    connect();
    return () => {
      window.clearTimeout(retryTimer);
      reconnectRef.current = null;
      const ws = wsRef.current;
      wsRef.current = null;
      ws?.close();
      endActiveTurns();
    };
  }, [api, connected, activeCompanionId, showToast]);

  // Fetch virtual clock when devMode is active
  useEffect(() => {
    if (!connected || !activeCompanionId || !devMode) return;
    api
      .getDebugTime(activeCompanionId)
      .then((t) => setVirtualClock(t))
      .catch(() => {});
  }, [api, connected, activeCompanionId, devMode]);

  const activeWorkspaceScope = mode === 'rp' || mode === 'writing' ? activeWorkspaceId : undefined;

  const applyTreeToMessages = useCallback(
    (cid: string, tree: ConversationTreePayload) => {
      const greetingPrefix = `greeting:${tree.session_id}:${tree.scope}`;
      setSiblingsByGroup(tree.siblings_by_group || {});
      const mapped: ChatMessageItem[] = (tree.active_path || []).map((n) => ({
        id: n.node_id,
        role: n.role,
        bubbles: [n.content],
        displayBubbles: [n.display_content ?? n.content],
        quickActions: n.quick_actions || [],
        turnId: n.turn_id || undefined,
        nodeId: n.node_id,
        swipeGroupId: n.swipe_group_id,
        swipeIndex: n.swipe_index,
        stateVersion: n.state_version ?? null,
        isGreeting: n.swipe_group_id === greetingPrefix,
        timestamp: n.created_at,
        streaming: false,
      }));
      setVarsRefreshKey((k) => k + 1);
      if (mapped.length > 0) {
        const root = tree.active_path[0];
        if (root && root.swipe_group_id === greetingPrefix) {
          setActiveGreetingIndex(root.swipe_index);
        }
        setMessagesByCompanion((prev) => ({ ...prev, [cid]: mapped }));
      }
    },
    []
  );

  // Load greetings & conversation tree when companion/mode/workspace changes
  useEffect(() => {
    if (!connected || !activeCompanionId) return;
    let cancelled = false;
    Promise.all([
      api.getGreetings(activeCompanionId, sessionIdRef.current, activeWorkspaceScope, mode),
      api.getConversationTree(activeCompanionId, sessionIdRef.current, activeWorkspaceScope, mode),
    ])
      .then(([greetRes, treeRes]) => {
        if (cancelled) return;
        setGreetings(greetRes.greetings || []);
        setActiveGreetingIndex(greetRes.active_index || 0);
        setSiblingsByGroup(treeRes.siblings_by_group || {});
        if (treeRes.active_path && treeRes.active_path.length > 0) {
          applyTreeToMessages(activeCompanionId, treeRes);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setGreetings([]);
          setSiblingsByGroup({});
        }
      });
    return () => {
      cancelled = true;
    };
  }, [api, connected, activeCompanionId, activeWorkspaceScope, mode, applyTreeToMessages]);

  const handleSelectGreeting = useCallback(
    async (index: number) => {
      if (!activeCompanionId) return;
      try {
        const res = await api.selectGreeting(
          activeCompanionId,
          index,
          sessionIdRef.current,
          activeWorkspaceScope,
          mode
        );
        setActiveGreetingIndex(res.active_index);
        applyTreeToMessages(activeCompanionId, res.tree);
        showToast(`已切换至开场白 #${res.active_index + 1}`);
      } catch (err) {
        showToast(err instanceof Error ? err.message : '切换开场白失败');
      }
    },
    [api, activeCompanionId, activeWorkspaceScope, mode, applyTreeToMessages, showToast]
  );

  const handleSwipeSwitch = useCallback(
    async (nodeId: string, swipeIndex: number) => {
      if (!activeCompanionId) return;
      try {
        const res = await api.swipeNode(activeCompanionId, nodeId, {
          action: 'switch',
          swipe_index: swipeIndex,
          mode,
        });
        applyTreeToMessages(activeCompanionId, res.tree);
        showToast('已切换分支并同步回滚状态');
      } catch (err) {
        showToast(err instanceof Error ? err.message : '切换 Swipe 失败');
      }
    },
    [api, activeCompanionId, mode, applyTreeToMessages, showToast]
  );

  const handleSwipeRegenerate = useCallback(
    async (nodeId: string) => {
      if (!activeCompanionId) return;
      setIsGenerating(true);
      try {
        const res = await api.swipeNode(activeCompanionId, nodeId, {
          action: 'regenerate',
          mode,
        });
        applyTreeToMessages(activeCompanionId, res.tree);
        showToast('已生成新的 Swipe 回复');
      } catch (err) {
        showToast(err instanceof Error ? err.message : '重生成失败');
      } finally {
        setIsGenerating(false);
      }
    },
    [api, activeCompanionId, mode, applyTreeToMessages, showToast]
  );

  const handleEditNode = useCallback(
    async (nodeId: string, content: string, regenerate: boolean) => {
      if (!activeCompanionId) return;
      if (regenerate) setIsGenerating(true);
      try {
        const res = await api.editNode(activeCompanionId, nodeId, {
          content,
          mode,
          regenerate,
        });
        applyTreeToMessages(activeCompanionId, res.tree);
        showToast(regenerate ? '已创建新分支并重新生成回复' : '已保存楼层修改');
      } catch (err) {
        showToast(err instanceof Error ? err.message : '编辑楼层失败');
      } finally {
        if (regenerate) setIsGenerating(false);
      }
    },
    [api, activeCompanionId, mode, applyTreeToMessages, showToast]
  );

  const handleActivateBranch = useCallback(
    async (nodeId: string) => {
      if (!activeCompanionId) return;
      try {
        const res = await api.activateBranch(activeCompanionId, nodeId);
        applyTreeToMessages(activeCompanionId, res.tree);
        showToast(
          res.restored_from_version != null
            ? `已回溯分支并恢复状态 v${res.restored_from_version}`
            : '已切换至该分支'
        );
      } catch (err) {
        showToast(err instanceof Error ? err.message : '分支回溯失败');
      }
    },
    [api, activeCompanionId, applyTreeToMessages, showToast]
  );

  const activeCompanion = useMemo(
    () => companions.find((c) => c.companion_id === activeCompanionId) ?? null,
    [companions, activeCompanionId]
  );

  const activeMessages = activeCompanionId ? messagesByCompanion[activeCompanionId] || [] : [];

  const handleSendMessage = (content: string) => {
    const ws = wsRef.current;
    if (!activeCompanionId || !ws || ws.readyState !== WebSocket.OPEN) return false;
    const msgId = `msg_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
    ws.send(
      JSON.stringify({
        type: 'user_message',
        msg_id: msgId,
        content,
        mode,
        workspace_id: mode === 'rp' || mode === 'writing' ? activeWorkspaceId : undefined,
      })
    );
    setMessagesByCompanion((prev) => ({
      ...prev,
      [activeCompanionId]: [
        ...(prev[activeCompanionId] || []),
        {
          id: msgId,
          role: 'user',
          bubbles: [content],
          timestamp: new Date().toISOString(),
        },
      ],
    }));

    return true;
  };

  const handleInterrupt = () => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    const turnId = Array.from(activeTurnsRef.current).at(-1);
    if (!turnId) return;
    wsRef.current.send(
      JSON.stringify({
        type: 'interrupt',
        turn_id: turnId,
      })
    );
  };

  const handleToolDecision = (callId: string, approved: boolean) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'tool_confirm', call_id: callId, approved }));
    }
    setPendingTools((prev) => prev.filter((t) => t.call_id !== callId));
  };

  const handleCorrectRecalledMemory = async (memId: string, newContent: string) => {
    if (!activeCompanionId) return;
    const updated = await api.editMemory(activeCompanionId, memId, newContent);
    setMessagesByCompanion((prev) => {
      const list = (prev[activeCompanionId] || []).map((msg) => ({
        ...msg,
        recalledNotes: msg.recalledNotes?.map((n) =>
          n.id === memId ? { ...n, id: updated.id, content: updated.content } : n
        ),
      }));
      return { ...prev, [activeCompanionId]: list };
    });
    showToast('已经帮 TA 更正这条记忆啦');
  };

  const handleTimeTravel = async (payload: {
    offset_seconds?: number;
    fixed_time?: string;
    reset?: boolean;
  }) => {
    if (!activeCompanionId) return;
    const next = await api.timeTravel(activeCompanionId, payload);
    setVirtualClock(next);
    showToast(`虚拟时钟已调整至 ${next.replace('T', ' ').slice(0, 16)}`);
  };

  const modelLabel = useMemo(() => {
    if (!modelSettings) return '配置模型与偏好';
    if (modelSettings.provider === 'mock') return '离线试玩模式';
    if (modelSettings.provider === 'ollama') return `Ollama · ${modelSettings.model}`;
    return modelSettings.model || '在线 API';
  }, [modelSettings]);

  const chatStageNode = (
    <ChatStage
      api={api}
      companion={activeCompanion}
      presets={presets}
      mode={mode}
      onChangeMode={(next) => {
        setMode(next);
        if (next === 'chat') {
          setPresetDrawerOpen(false);
          setVarsDrawerOpen(false);
          setLorebookDrawerOpen(false);
          if (drawerTab === 'workspace') {
            setDrawerTab('profile');
          }
        } else if (next === 'writing') {
          setPresetDrawerOpen(false);
          setVarsDrawerOpen(false);
          if (drawerOpen && drawerTab === 'workspace') {
            setDrawerOpen(false);
            setDrawerTab('profile');
          }
        }
      }}
      messages={activeMessages}
      isGenerating={isGenerating}
      connectionStatus={connectionStatus}
      onReconnect={() => reconnectRef.current?.()}
      pendingTools={pendingTools}
      onSendMessage={handleSendMessage}
      onInterrupt={handleInterrupt}
      onToolDecision={handleToolDecision}
      onCorrectRecalledMemory={handleCorrectRecalledMemory}
      drawerOpen={drawerOpen}
      onToggleDrawer={(preferred) => {
        setPresetDrawerOpen(false);
        setVarsDrawerOpen(false);
        setLorebookDrawerOpen(false);
        if (drawerOpen && (!preferred || drawerTab === preferred)) {
          setDrawerOpen(false);
        } else {
          if (preferred) setDrawerTab(preferred);
          setDrawerOpen(true);
        }
      }}
      presetDrawerOpen={presetDrawerOpen}
      onTogglePresetDrawer={() => {
        setDrawerOpen(false);
        setVarsDrawerOpen(false);
        setLorebookDrawerOpen(false);
        setPresetDrawerOpen((v) => !v);
      }}
      varsDrawerOpen={varsDrawerOpen}
      onToggleVarsDrawer={() => {
        setDrawerOpen(false);
        setPresetDrawerOpen(false);
        setLorebookDrawerOpen(false);
        setVarsDrawerOpen((v) => !v);
      }}
      lorebookDrawerOpen={lorebookDrawerOpen}
      onToggleLorebookDrawer={() => {
        setDrawerOpen(false);
        setPresetDrawerOpen(false);
        setVarsDrawerOpen(false);
        setLorebookDrawerOpen((v) => !v);
      }}
      greetings={greetings}
      activeGreetingIndex={activeGreetingIndex}
      onSelectGreeting={handleSelectGreeting}
      siblingsByGroup={siblingsByGroup}
      onSwipeSwitch={handleSwipeSwitch}
      onSwipeRegenerate={handleSwipeRegenerate}
      onEditNode={handleEditNode}
      onActivateBranch={handleActivateBranch}
      devMode={devMode}
      onInspectTurn={(turnId) => setXrayTurnId(turnId)}
      virtualClock={virtualClock}
      onTimeTravel={(payload) => void handleTimeTravel(payload)}
      onOpenCreate={() => setCreateOpen(true)}
    />
  );

  return (
    <div className="relative h-dvh w-screen overflow-hidden flex bg-[var(--bg-page)] text-[var(--text-primary)]">
      {/* Left Collapsible Sidebar */}
      <Sidebar
        api={api}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
        companions={companions}
        activeCompanionId={activeCompanionId}
        presets={presets}
        onSelectCompanion={(id) => {
          setActiveCompanionId(id);
          setPendingTools([]);
          if (window.matchMedia('(max-width: 639px)').matches) setSidebarCollapsed(true);
        }}
        onOpenCreate={() => setCreateOpen(true)}
        onOpenSettings={() => {
          setIsOnboarding(false);
          setSettingsOpen(true);
        }}
        modelLabel={modelLabel}
        devMode={devMode}
      />

      {/* Center Pure Chat Stage OR Writing Studio Left-Right Split */}
      {mode === 'writing' && activeCompanion ? (
        <WritingStudio
          api={api}
          companionId={activeCompanion.companion_id}
          sessionId={sessionIdRef.current}
          activeWorkspaceId={activeWorkspaceId}
          onChangeWorkspaceId={setActiveWorkspaceId}
          onNotify={showToast}
          chatPane={chatStageNode}
        />
      ) : (
        chatStageNode
      )}

      {/* Right Slide-Over Drawer (Collapsed by default) */}
      {activeCompanionId && (
        <RightDrawer
          key={activeCompanionId}
          api={api}
          open={drawerOpen}
          activeTab={drawerTab}
          onSelectTab={setDrawerTab}
          onClose={() => setDrawerOpen(false)}
          companionId={activeCompanionId}
          mode={mode}
          presets={presets}
          devMode={devMode}
          activeWorkspaceId={activeWorkspaceId}
          onChangeWorkspaceId={setActiveWorkspaceId}
          onProfileChanged={() => void refreshCompanions()}
          onNotify={showToast}
        />
      )}

      {/* Modular Preset Drawer (RP mode / manually expanded, hidden in minimal chat mode) */}
      {activeCompanionId && (
        <PresetDrawer
          api={api}
          open={presetDrawerOpen}
          onClose={() => setPresetDrawerOpen(false)}
          companionId={activeCompanionId}
          mode={mode}
          onNotify={showToast}
        />
      )}

      {/* MVU Workspace Variables Drawer (RP mode) */}
      {activeCompanionId && (
        <VarsPanel
          api={api}
          open={varsDrawerOpen}
          onClose={() => setVarsDrawerOpen(false)}
          companionId={activeCompanionId}
          workspaceId={activeWorkspaceId}
          refreshKey={varsRefreshKey}
          onNotify={showToast}
        />
      )}

      {/* Advanced Lorebook Manager Drawer (RP / Writing mode) */}
      {activeCompanionId && (
        <LorebookManager
          api={api}
          open={lorebookDrawerOpen}
          onClose={() => setLorebookDrawerOpen(false)}
          companionId={activeCompanionId}
          onNotify={showToast}
        />
      )}

      {/* Modals */}
      <ConnectModal
        open={!connected && !isDesktopMode && !connecting}
        error={connectError}
        connecting={connecting}
        onConnect={(tok) => void bootstrapSession(tok, true)}
      />

      <CreateCompanionModal
        api={api}
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(cid) => void refreshCompanions(cid)}
        onNotify={showToast}
      />

      <SettingsModal
        api={api}
        open={settingsOpen}
        isOnboarding={isOnboarding}
        companionId={activeCompanionId}
        theme={theme}
        onChangeTheme={setTheme}
        accent={accent}
        onChangeAccent={setAccent}
        devMode={devMode}
        onChangeDevMode={handleToggleDevMode}
        onClose={() => {
          if (isOnboarding) {
            localStorage.setItem(ONBOARDING_DISMISSED_KEY, 'true');
            setIsOnboarding(false);
          }
          setSettingsOpen(false);
        }}
        onModelUpdated={(updated) => {
          setModelSettings(updated);
          localStorage.setItem(ONBOARDING_DISMISSED_KEY, 'true');
          setIsOnboarding(false);
        }}
        onNotify={showToast}
      />

      <XRayModal
        api={api}
        companionId={activeCompanionId}
        initialTurnId={xrayTurnId}
        open={devMode && xrayTurnId !== null}
        onClose={() => setXrayTurnId(null)}
      />

      {/* Subtle Floating Toast */}
      {toast && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 rounded-full border border-[var(--border-warm)] bg-[var(--bg-surface)] px-4 py-2 text-[13px] text-[var(--text-primary)] shadow-[var(--shadow-float)] animate-bubble">
          {toast}
        </div>
      )}
    </div>
  );
}
export default App;
