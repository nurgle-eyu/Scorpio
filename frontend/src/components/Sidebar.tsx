import { PanelLeftClose, PanelLeftOpen, Plus, Settings, Sparkles } from 'lucide-react';
import type { CompanionApiClient } from '../api';
import type { AvatarPreset, CompanionSummary } from '../types';
import { AvatarImg } from './AvatarImg';

interface SidebarProps {
  api: CompanionApiClient;
  collapsed: boolean;
  onToggleCollapse: () => void;
  companions: CompanionSummary[];
  activeCompanionId: string | null;
  presets: AvatarPreset[];
  onSelectCompanion: (id: string) => void;
  onOpenCreate: () => void;
  onOpenSettings: () => void;
  modelLabel: string;
  devMode: boolean;
}

export function Sidebar({
  api,
  collapsed,
  onToggleCollapse,
  companions,
  activeCompanionId,
  presets,
  onSelectCompanion,
  onOpenCreate,
  onOpenSettings,
  modelLabel,
  devMode,
}: SidebarProps) {
  return (
    <aside
      className={`h-full shrink-0 border-r border-[var(--border-warm)] bg-[var(--bg-sidebar)] flex flex-col transition-all duration-200 ${
        collapsed ? 'w-[68px]' : 'w-[264px] max-sm:absolute max-sm:inset-y-0 max-sm:left-0 max-sm:z-30 max-sm:max-w-[85vw] max-sm:shadow-[var(--shadow-float)]'
      }`}
    >
      {/* Top Brand + Collapse */}
      <div className="h-14 px-3.5 flex items-center justify-between border-b border-[var(--border-subtle)]">
        {!collapsed && (
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-7 w-7 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center shrink-0 shadow-xs">
              <Sparkles className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <div className="text-[14px] font-semibold tracking-tight text-[var(--text-primary)] truncate">
                Companion
              </div>
              {devMode && (
                <div className="text-[10px] font-medium text-[var(--accent)] leading-tight">
                  开发者模式
                </div>
              )}
            </div>
          </div>
        )}
        <button
          type="button"
          onClick={onToggleCollapse}
          title={collapsed ? '展开边栏' : '收起边栏'}
          className={`h-8 w-8 rounded-lg flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)] hover:text-[var(--text-primary)] transition-colors cursor-pointer ${
            collapsed ? 'mx-auto' : ''
          }`}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>

      {/* New Companion Button */}
      <div className="p-3">
        <button
          type="button"
          onClick={onOpenCreate}
          title="新建伴侣"
          className={`w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-surface)] hover:border-[var(--accent)]/50 hover:bg-[var(--accent-soft)]/50 text-[var(--text-primary)] transition-all flex items-center justify-center gap-2 cursor-pointer shadow-2xs ${
            collapsed ? 'h-10 px-0' : 'h-10 px-3 text-[13px] font-medium'
          }`}
        >
          <Plus className="h-4 w-4 text-[var(--accent)] shrink-0" />
          {!collapsed && <span>新建伴侣</span>}
        </button>
      </div>

      {/* Companions List */}
      <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1">
        {!collapsed && (
          <div className="px-2 pt-1 pb-1.5 text-[11px] font-medium text-[var(--text-muted)]">
            我的伴侣
          </div>
        )}
        {companions.length === 0 ? (
          !collapsed && (
            <div className="px-3 py-6 text-center text-[12px] text-[var(--text-muted)] leading-relaxed">
              还没有伴侣哦，点上方「新建伴侣」认识第一位吧
            </div>
          )
        ) : (
          companions.map((comp) => {
            const active = comp.companion_id === activeCompanionId;
            return (
              <button
                key={comp.companion_id}
                type="button"
                onClick={() => onSelectCompanion(comp.companion_id)}
                title={comp.display_name}
                className={`w-full flex items-center gap-2.5 rounded-xl transition-all cursor-pointer text-left ${
                  collapsed ? 'justify-center p-1.5' : 'px-2.5 py-2'
                } ${
                  active
                    ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-[var(--shadow-card)] ring-1 ring-[var(--border-warm)]'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)] hover:text-[var(--text-primary)]'
                }`}
              >
                <AvatarImg
                  api={api}
                  companionId={comp.companion_id}
                  displayName={comp.display_name}
                  avatar={comp.avatar}
                  presets={presets}
                  size="sm"
                />
                {!collapsed && (
                  <div className="min-w-0 flex-1">
                    <div className="text-[13.5px] font-medium truncate leading-snug">
                      {comp.display_name}
                    </div>
                    {comp.tagline && (
                      <div className="text-[11.5px] text-[var(--text-muted)] truncate mt-0.5">
                        {comp.tagline}
                      </div>
                    )}
                  </div>
                )}
              </button>
            );
          })
        )}
      </div>

      {/* Bottom Discreet Settings Entry */}
      <div className="p-2.5 border-t border-[var(--border-subtle)]">
        <button
          type="button"
          onClick={onOpenSettings}
          title="设置"
          className={`w-full rounded-xl flex items-center gap-2.5 text-[var(--text-secondary)] hover:bg-[var(--bg-surface-soft)] hover:text-[var(--text-primary)] transition-colors cursor-pointer ${
            collapsed ? 'justify-center h-10 px-0' : 'px-3 py-2.5'
          }`}
        >
          <Settings className="h-4 w-4 shrink-0" />
          {!collapsed && (
            <div className="min-w-0 flex-1 text-left">
              <div className="text-[13px] font-medium leading-tight">设置</div>
              <div className="text-[11px] text-[var(--text-muted)] truncate mt-0.5">
                {modelLabel}
              </div>
            </div>
          )}
        </button>
      </div>
    </aside>
  );
}
