import { useEffect, useMemo, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { AvatarInfo, AvatarPreset } from '../types';

interface AvatarImgProps {
  api: CompanionApiClient;
  companionId: string;
  displayName: string;
  avatar?: AvatarInfo;
  presets?: AvatarPreset[];
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl';
  className?: string;
}

const SIZE_CLASSES: Record<NonNullable<AvatarImgProps['size']>, string> = {
  xs: 'h-6 w-6 text-xs',
  sm: 'h-8 w-8 text-xs',
  md: 'h-10 w-10 text-sm',
  lg: 'h-14 w-14 text-base',
  xl: 'h-20 w-20 text-xl',
};

export function AvatarImg({
  api,
  companionId,
  displayName,
  avatar,
  presets = [],
  size = 'md',
  className = '',
}: AvatarImgProps) {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);

  const inlinePresetSvg = useMemo(() => {
    if (!avatar || avatar.kind === 'custom' || !avatar.preset_id) return null;
    const hit = presets.find((p) => p.preset_id === avatar.preset_id);
    if (!hit) return null;
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(hit.svg)}`;
  }, [avatar, presets]);

  const cacheKey = avatar?.url || `${avatar?.kind || 'default'}_${avatar?.preset_id || 'none'}`;

  useEffect(() => {
    if (inlinePresetSvg) {
      setBlobUrl(null);
      return;
    }
    if (!companionId || !api.getToken()) return;
    let active = true;
    api
      .fetchAvatarObjectUrl(companionId, cacheKey)
      .then((url) => {
        if (active) setBlobUrl(url);
      })
      .catch(() => {
        if (active) setBlobUrl(null);
      });
    return () => {
      active = false;
    };
  }, [api, companionId, cacheKey, inlinePresetSvg]);

  const src = inlinePresetSvg || blobUrl;
  const initial = (displayName || companionId || 'C').slice(0, 1).toUpperCase();

  return (
    <div
      className={`relative shrink-0 overflow-hidden rounded-full border border-[var(--border-warm)] bg-[var(--accent-soft)] flex items-center justify-center font-medium text-[var(--accent)] select-none ${SIZE_CLASSES[size]} ${className}`}
    >
      {src ? (
        <img
          src={src}
          alt={displayName}
          className="h-full w-full object-cover"
          draggable={false}
        />
      ) : (
        <span>{initial}</span>
      )}
    </div>
  );
}
