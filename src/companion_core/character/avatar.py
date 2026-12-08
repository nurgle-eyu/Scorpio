"""Companion avatar management: custom uploads, offline SVG presets, & safety checks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from companion_core.memory.bundle import SoulBundleManager
from companion_core.safety.sandbox import resolve_sandboxed_path

MAX_AVATAR_BYTES = 5 * 1024 * 1024  # 5 MB

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"
_WEBP_RIFF = b"RIFF"
_WEBP_TAG = b"WEBP"


class AvatarValidationError(ValueError):
    """Raised when an uploaded avatar or preset ID fails validation."""


@dataclass(frozen=True)
class AvatarPreset:
    preset_id: str
    label: str
    accent: str
    svg: str


AVATAR_PRESETS: dict[str, AvatarPreset] = {
    "warm_tea": AvatarPreset(
        preset_id="warm_tea",
        label="暖茶杯",
        accent="#C97352",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#F5EAE1"/>
  <circle cx="60" cy="60" r="46" fill="#EFE0D2"/>
  <path d="M46 34c0 6 4 6 4 12M60 30c0 7 4 7 4 14M74 34c0 6 4 6 4 12"
    stroke="#C97352" stroke-width="3.2" stroke-linecap="round" fill="none" opacity="0.7"/>
  <rect x="34" y="52" width="46" height="34" rx="14" fill="#C97352"/>
  <path d="M80 58h6a9 9 0 0 1 0 18h-6"
    fill="none" stroke="#C97352" stroke-width="5" stroke-linecap="round"/>
  <ellipse cx="57" cy="56" rx="18" ry="4.5" fill="#E8B89E"/>
  <path d="M32 91h56" stroke="#B68B73" stroke-width="4" stroke-linecap="round"/>
</svg>""",
    ),
    "starlight_cat": AvatarPreset(
        preset_id="starlight_cat",
        label="星光小猫",
        accent="#D18A56",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#F6EFE5"/>
  <path d="M34 52L40 30L56 44Z" fill="#D99B66"/>
  <path d="M86 52L80 30L64 44Z" fill="#D99B66"/>
  <circle cx="60" cy="66" r="28" fill="#E6B27E"/>
  <circle cx="50" cy="64" r="3.4" fill="#3B312B"/>
  <circle cx="70" cy="64" r="3.4" fill="#3B312B"/>
  <circle cx="43" cy="70" r="4" fill="#E5988B" opacity="0.55"/>
  <circle cx="77" cy="70" r="4" fill="#E5988B" opacity="0.55"/>
  <path d="M56 71q4 4 8 0" stroke="#3B312B" stroke-width="2.6" stroke-linecap="round" fill="none"/>
  <circle cx="88" cy="34" r="3" fill="#D99B66"/>
</svg>""",
    ),
    "paper_crane": AvatarPreset(
        preset_id="paper_crane",
        label="温柔纸鹤",
        accent="#7D9681",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#EDF2EC"/>
  <circle cx="60" cy="60" r="45" fill="#E1EAE0"/>
  <polygon points="28,62 62,48 56,74" fill="#7D9681"/>
  <polygon points="62,48 92,36 74,64" fill="#9BB39E"/>
  <polygon points="56,74 74,64 88,82" fill="#68826C"/>
  <polygon points="40,56 54,32 62,48" fill="#B5C9B7"/>
</svg>""",
    ),
    "moon_rabbit": AvatarPreset(
        preset_id="moon_rabbit",
        label="月亮小兔",
        accent="#8B7DA8",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#F1EEF6"/>
  <ellipse cx="48" cy="38" rx="7" ry="18" fill="#DDD5EA" transform="rotate(-10 48 38)"/>
  <ellipse cx="72" cy="38" rx="7" ry="18" fill="#DDD5EA" transform="rotate(10 72 38)"/>
  <ellipse cx="48" cy="39" rx="3.4" ry="11" fill="#E9C7CE" transform="rotate(-10 48 39)"/>
  <ellipse cx="72" cy="39" rx="3.4" ry="11" fill="#E9C7CE" transform="rotate(10 72 39)"/>
  <circle cx="60" cy="68" r="26" fill="#FAF8FC"/>
  <circle cx="51" cy="66" r="3" fill="#463E57"/>
  <circle cx="69" cy="66" r="3" fill="#463E57"/>
  <circle cx="60" cy="72" r="2.2" fill="#D99BA8"/>
  <path d="M55 76q5 3 10 0" stroke="#463E57" stroke-width="2.2" stroke-linecap="round" fill="none"/>
</svg>""",
    ),
    "ink_quill": AvatarPreset(
        preset_id="ink_quill",
        label="墨羽执笔",
        accent="#5E7B94",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#EAEFF4"/>
  <circle cx="60" cy="60" r="45" fill="#DEE7EF"/>
  <path d="M84 30C62 34 48 52 40 84c18-6 36-18 44-54Z" fill="#5E7B94"/>
  <path d="M40 84L76 42" stroke="#EDF2F7" stroke-width="2.6" stroke-linecap="round"/>
  <path d="M34 90l9-9" stroke="#3E556B" stroke-width="4" stroke-linecap="round"/>
  <path d="M52 88h32" stroke="#8CA4B8" stroke-width="3.2" stroke-linecap="round"/>
</svg>""",
    ),
    "cloud_bear": AvatarPreset(
        preset_id="cloud_bear",
        label="云朵小熊",
        accent="#B88864",
        svg="""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="60" fill="#F5EFE8"/>
  <circle cx="40" cy="44" r="12" fill="#C99F7D"/>
  <circle cx="80" cy="44" r="12" fill="#C99F7D"/>
  <circle cx="40" cy="44" r="6" fill="#E9D2BE"/>
  <circle cx="80" cy="44" r="6" fill="#E9D2BE"/>
  <circle cx="60" cy="66" r="27" fill="#D4AC8B"/>
  <ellipse cx="60" cy="73" rx="11" ry="8.5" fill="#F3E5D7"/>
  <circle cx="50" cy="62" r="3.2" fill="#3B2F28"/>
  <circle cx="70" cy="62" r="3.2" fill="#3B2F28"/>
  <ellipse cx="60" cy="70" rx="3.4" ry="2.4" fill="#544034"/>
  <path d="M56 75q4 3 8 0" stroke="#544034" stroke-width="2.2" stroke-linecap="round" fill="none"/>
</svg>""",
    ),
}

_PRESET_ORDER = tuple(AVATAR_PRESETS.keys())


def list_avatar_presets() -> list[dict[str, str]]:
    """Return metadata & inline SVG for all built-in offline avatar presets."""
    return [
        {
            "preset_id": preset.preset_id,
            "label": preset.label,
            "accent": preset.accent,
            "svg": preset.svg,
        }
        for preset in AVATAR_PRESETS.values()
    ]


def default_preset_for_companion(companion_id: str) -> str:
    """Pick a deterministic, pleasant default preset for a companion ID."""
    lower = companion_id.lower()
    if any(k in lower for k in ("novel", "write", "shenyan", "story", "author")):
        return "ink_quill"
    if any(k in lower for k in ("linwan", "daily", "tea", "warm")):
        return "warm_tea"
    digest = hashlib.sha256(companion_id.encode("utf-8")).digest()[0]
    return _PRESET_ORDER[digest % len(_PRESET_ORDER)]


def detect_image_format(data: bytes) -> tuple[str, str]:
    """Validate image magic bytes and size; return `(extension, media_type)`."""
    if not data:
        raise AvatarValidationError("头像文件不能为空。")
    if len(data) > MAX_AVATAR_BYTES:
        raise AvatarValidationError("头像文件不能超过 5MB。")
    if data.startswith(_PNG_MAGIC):
        return "png", "image/png"
    if data.startswith(_JPEG_MAGIC):
        return "jpg", "image/jpeg"
    if len(data) >= 12 and data[:4] == _WEBP_RIFF and data[8:12] == _WEBP_TAG:
        return "webp", "image/webp"
    raise AvatarValidationError("仅支持 PNG、JPG 或 WebP 格式的图片。")


def _assets_dir(bundle: SoulBundleManager, companion_id: str) -> Path:
    return bundle.resolve_companion_file(companion_id, "assets")


def _meta_path(bundle: SoulBundleManager, companion_id: str) -> Path:
    return bundle.resolve_companion_file(companion_id, "assets", "avatar.json")


def _remove_custom_avatar_files(bundle: SoulBundleManager, companion_id: str) -> None:
    assets_dir = _assets_dir(bundle, companion_id)
    if assets_dir.is_dir():
        for ext in ("png", "jpg", "jpeg", "webp"):
            candidate = resolve_sandboxed_path(assets_dir, f"avatar.{ext}")
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
    legacy = bundle.resolve_companion_file(companion_id, "avatar.png")
    if legacy.is_file():
        legacy.unlink(missing_ok=True)


def _read_avatar_meta(bundle: SoulBundleManager, companion_id: str) -> dict[str, Any] | None:
    path = _meta_path(bundle, companion_id)
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_avatar_meta(bundle: SoulBundleManager, companion_id: str, meta: dict[str, Any]) -> None:
    path = _meta_path(bundle, companion_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_custom_avatar(
    bundle: SoulBundleManager,
    companion_id: str,
    data: bytes,
) -> dict[str, Any]:
    """Validate and save a custom uploaded PNG/JPG/WebP avatar under `assets/avatar.<ext>`."""
    ext, media_type = detect_image_format(data)
    assets_dir = _assets_dir(bundle, companion_id)
    assets_dir.mkdir(parents=True, exist_ok=True)

    _remove_custom_avatar_files(bundle, companion_id)
    filename = f"avatar.{ext}"
    target = resolve_sandboxed_path(assets_dir, filename)
    target.write_bytes(data)

    _write_avatar_meta(
        bundle,
        companion_id,
        {"kind": "custom", "filename": filename, "media_type": media_type},
    )
    return get_avatar_info(bundle, companion_id)


def set_preset_avatar(
    bundle: SoulBundleManager,
    companion_id: str,
    preset_id: str,
) -> dict[str, Any]:
    """Select one of the built-in offline SVG avatar presets for a companion."""
    clean_id = preset_id.strip()
    if clean_id not in AVATAR_PRESETS:
        raise AvatarValidationError(f"未知的预设头像：{clean_id}")
    _remove_custom_avatar_files(bundle, companion_id)
    _write_avatar_meta(bundle, companion_id, {"kind": "preset", "preset_id": clean_id})
    return get_avatar_info(bundle, companion_id)


def reset_avatar(bundle: SoulBundleManager, companion_id: str) -> dict[str, Any]:
    """Clear custom upload and preset override, falling back to deterministic default preset."""
    _remove_custom_avatar_files(bundle, companion_id)
    meta_path = _meta_path(bundle, companion_id)
    if meta_path.is_file():
        meta_path.unlink(missing_ok=True)
    return get_avatar_info(bundle, companion_id)


def _locate_custom_avatar(bundle: SoulBundleManager, companion_id: str) -> tuple[Path, str] | None:
    assets_dir = _assets_dir(bundle, companion_id)
    meta = _read_avatar_meta(bundle, companion_id)
    if meta and meta.get("kind") == "custom":
        filename = str(meta.get("filename") or "")
        if filename in ("avatar.png", "avatar.jpg", "avatar.webp"):
            candidate = resolve_sandboxed_path(assets_dir, filename)
            if candidate.is_file():
                ext = filename.rsplit(".", 1)[-1]
                mt = {
                    "png": "image/png",
                    "jpg": "image/jpeg",
                    "webp": "image/webp",
                }[ext]
                return candidate, mt
    if assets_dir.is_dir():
        for filename, mt in (
            ("avatar.png", "image/png"),
            ("avatar.jpg", "image/jpeg"),
            ("avatar.webp", "image/webp"),
        ):
            candidate = resolve_sandboxed_path(assets_dir, filename)
            if candidate.is_file():
                return candidate, mt
    legacy = bundle.resolve_companion_file(companion_id, "avatar.png")
    if legacy.is_file():
        return legacy, "image/png"
    return None


def get_avatar_info(bundle: SoulBundleManager, companion_id: str) -> dict[str, Any]:
    """Return structured metadata describing the companion's active avatar."""
    custom = _locate_custom_avatar(bundle, companion_id)
    if custom is not None:
        path, media_type = custom
        mtime = int(path.stat().st_mtime)
        return {
            "kind": "custom",
            "preset_id": None,
            "media_type": media_type,
            "url": f"/api/v1/companions/{companion_id}/avatar?v={mtime}",
        }

    meta = _read_avatar_meta(bundle, companion_id)
    if meta and meta.get("kind") == "preset":
        preset_id = str(meta.get("preset_id") or "")
        if preset_id in AVATAR_PRESETS:
            return {
                "kind": "preset",
                "preset_id": preset_id,
                "media_type": "image/svg+xml",
                "url": f"/api/v1/companions/{companion_id}/avatar?v={preset_id}",
            }

    fallback_preset = default_preset_for_companion(companion_id)
    return {
        "kind": "default",
        "preset_id": fallback_preset,
        "media_type": "image/svg+xml",
        "url": f"/api/v1/companions/{companion_id}/avatar?v={fallback_preset}",
    }


def load_avatar_bytes(bundle: SoulBundleManager, companion_id: str) -> tuple[bytes, str]:
    """Read the companion's active avatar bytes and MIME media type."""
    custom = _locate_custom_avatar(bundle, companion_id)
    if custom is not None:
        path, media_type = custom
        return path.read_bytes(), media_type

    info = get_avatar_info(bundle, companion_id)
    preset_id = str(info.get("preset_id") or default_preset_for_companion(companion_id))
    preset = AVATAR_PRESETS.get(preset_id) or AVATAR_PRESETS["warm_tea"]
    return preset.svg.encode("utf-8"), "image/svg+xml"
