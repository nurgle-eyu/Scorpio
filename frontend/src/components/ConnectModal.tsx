import { KeyRound, Sparkles } from 'lucide-react';
import { useState } from 'react';

interface ConnectModalProps {
  open: boolean;
  error: string | null;
  connecting: boolean;
  onConnect: (token: string) => void;
}

export function ConnectModal({ open, error, connecting, onConnect }: ConnectModalProps) {
  const [token, setToken] = useState('');

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 backdrop-blur-xs p-4">
      <div className="w-full max-w-md rounded-3xl border border-[var(--border-warm)] bg-[var(--bg-surface)] p-7 shadow-[var(--shadow-float)] animate-bubble">
        <div className="flex items-center gap-3 mb-4">
          <div className="h-10 w-10 rounded-2xl bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h2 className="font-serif-warm text-lg font-semibold text-[var(--text-primary)]">
              连接本地 Companion 服务
            </h2>
            <p className="text-[12.5px] text-[var(--text-muted)]">
              浏览器访问需要填入本地访问口令（桌面客户端会自动免密连接）
            </p>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (token.trim()) onConnect(token.trim());
          }}
          className="space-y-4"
        >
          <div>
            <label className="block text-[12.5px] font-medium text-[var(--text-secondary)] mb-1.5">
              本地访问令牌（.env 中的 COMPANION_SERVER_TOKEN）
            </label>
            <div className="relative">
              <KeyRound className="h-4 w-4 text-[var(--text-muted)] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                type="password"
                autoFocus
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="粘贴本地访问令牌…"
                className="w-full rounded-xl border border-[var(--border-warm)] bg-[var(--bg-page)] pl-10 pr-3.5 py-2.5 text-[14px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
              />
            </div>
          </div>

          {error && (
            <div className="rounded-xl bg-[var(--rose-soft)] px-3.5 py-2.5 text-[12.5px] text-[#9E3D36]">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={connecting || !token.trim()}
            className="w-full rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-[var(--accent-fg)] py-2.5 text-[14px] font-medium transition-colors cursor-pointer"
          >
            {connecting ? '正在连接…' : '进入空间'}
          </button>
        </form>
      </div>
    </div>
  );
}
