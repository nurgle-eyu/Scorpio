"""CCv2 / CCv3 Character Card importer (PNG tEXt/iTXt, JSON, and .charx ZIP).

Enforces strict security bounds:
  - Input payload byte cap
  - ZIP total decompressed cap, per-entry byte cap, entry count cap, compression ratio cap
  - Rejects path traversal, absolute paths, Windows drive paths, symlinks, and local file URIs
  - Atomic staging directory: failed imports leave zero partial writes and preserve existing data
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
import shutil
import stat
import struct
import tempfile
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from companion_core.character.lorebook import (
    LorebookValidationError,
    parse_lorebook_entries,
    serialize_lorebook,
)
from companion_core.character.regex_pipeline import (
    RegexScript,
    parse_regex_scripts,
)
from companion_core.config import ImportLimitsConfig
from companion_core.core.mvu import (
    MVUValidationError,
    extract_initial_vars_from_schema,
    normalize_var_schema,
    validate_var_value,
    validate_workspace_scope,
)
from companion_core.core.types import CharacterImportResult, CompanionState, LoreEntry
from companion_core.memory.bundle import SoulBundleManager
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_UNSAFE_URI_PREFIXES = ("file://", "http://", "https://", "ftp://", "\\\\")
_SLUG_INVALID_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_EXAMPLE_LINE_RE = re.compile(r"^\s*\{\{(?:user|char)\}\}\s*[:：]\s*(.+)$", re.IGNORECASE)


class CardImportError(ValueError):
    """Raised when a character card fails parsing, validation, or security bounds."""


@dataclass
class NormalizedCard:
    """Canonical in-memory representation extracted from CCv2, CCv3, PNG, or .charx."""

    name: str
    spec: str
    description: str = ""
    personality: str = ""
    scenario: str = ""
    first_mes: str = ""
    alternate_greetings: list[str] = field(default_factory=list)
    mes_example: str = ""
    system_prompt: str = ""
    creator_notes: str = ""
    tags: list[str] = field(default_factory=list)
    lore_entries: list[LoreEntry] = field(default_factory=list)
    regex_scripts: list[RegexScript] = field(default_factory=list)
    var_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    initial_workspace_vars: dict[str, dict[str, Any]] = field(default_factory=dict)
    raw_ccv3: dict[str, Any] = field(default_factory=dict)
    avatar_bytes: bytes | None = None
    warnings: list[str] = field(default_factory=list)


def _derive_companion_id(name: str, fallback: str = "imported_companion") -> str:
    ascii_slug = _SLUG_INVALID_RE.sub("_", name.strip()).strip("_-").lower()
    if ascii_slug and ascii_slug[0].isalnum():
        return ascii_slug[:64]
    # Deterministic safe ASCII slug for pure CJK names
    digest = zlib.crc32(name.encode("utf-8")) & 0xFFFFFFFF
    return f"{fallback}_{digest:08x}"[:64]


def _validate_archive_member_path(member_name: str) -> PurePosixPath:
    if not member_name or "\x00" in member_name:
        raise CardImportError(f"Invalid archive member path: {member_name!r}")
    if "\\" in member_name:
        raise CardImportError(f"Backslash path forbidden in archive: {member_name!r}")
    if member_name.startswith("/") or ":" in member_name:
        raise CardImportError(f"Absolute or drive path forbidden in archive: {member_name!r}")
    lowered = member_name.lower()
    if any(lowered.startswith(prefix) for prefix in _UNSAFE_URI_PREFIXES):
        raise CardImportError(f"External URI forbidden in archive: {member_name!r}")
    posix_path = PurePosixPath(member_name)
    if posix_path.is_absolute() or any(part in ("..", "") for part in posix_path.parts):
        raise CardImportError(f"Path traversal forbidden in archive: {member_name!r}")
    return posix_path


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_single: int,
    remaining_total: int,
) -> bytes:
    buf = io.BytesIO()
    read_bytes = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            read_bytes += len(chunk)
            if read_bytes > max_single:
                raise CardImportError(
                    f"Archive entry '{info.filename}' exceeds single-entry limit ({max_single})."
                )
            if read_bytes > remaining_total:
                raise CardImportError("Archive total decompressed size exceeds security limit.")
            buf.write(chunk)
    return buf.getvalue()


def _decompress_bounded(data: bytes, max_bytes: int) -> bytes:
    decomp = zlib.decompressobj()
    out = decomp.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or decomp.unconsumed_tail:
        raise CardImportError(f"Compressed PNG text chunk exceeds {max_bytes} bytes.")
    tail = decomp.flush(max_bytes - len(out) + 1)
    if len(out) + len(tail) > max_bytes:
        raise CardImportError(f"Compressed PNG text chunk exceeds {max_bytes} bytes.")
    return out + tail


def parse_png_card_chunks(
    payload: bytes, limits: ImportLimitsConfig | None = None
) -> dict[str, Any]:
    """Extract CCv3 (`ccv3`) or CCv2 (`chara`) base64 JSON metadata from a PNG byte stream."""
    cfg = limits or ImportLimitsConfig()
    if len(payload) > cfg.max_input_bytes:
        raise CardImportError(
            f"PNG payload size {len(payload)} exceeds limit {cfg.max_input_bytes}."
        )
    if not payload.startswith(_PNG_SIGNATURE):
        raise CardImportError("Invalid PNG signature.")

    pos = len(_PNG_SIGNATURE)
    found_chunks: dict[str, str] = {}
    seen_ihdr = False
    seen_iend = False

    while pos + 8 <= len(payload):
        chunk_len, chunk_type = struct.unpack(">I4s", payload[pos : pos + 8])
        pos += 8
        if pos + chunk_len + 4 > len(payload):
            raise CardImportError("Truncated PNG chunk.")
        chunk_data = payload[pos : pos + chunk_len]
        pos += chunk_len + 4  # skip CRC32

        if chunk_type == b"IHDR":
            seen_ihdr = True
        elif chunk_type == b"IEND":
            seen_iend = True
            break
        elif chunk_type == b"tEXt":
            nul_idx = chunk_data.find(b"\x00")
            if nul_idx > 0:
                keyword = chunk_data[:nul_idx].decode("latin-1", errors="ignore").lower()
                if keyword in ("ccv3", "chara"):
                    if len(chunk_data) > cfg.max_single_entry_bytes:
                        raise CardImportError("PNG text chunk exceeds size limit.")
                    found_chunks[keyword] = chunk_data[nul_idx + 1 :].decode(
                        "latin-1", errors="strict"
                    )
        elif chunk_type == b"iTXt":
            nul_idx = chunk_data.find(b"\x00")
            if nul_idx > 0 and nul_idx + 3 <= len(chunk_data):
                keyword = chunk_data[:nul_idx].decode("latin-1", errors="ignore").lower()
                if keyword in ("ccv3", "chara"):
                    comp_flag = chunk_data[nul_idx + 1]
                    rest = chunk_data[nul_idx + 3 :]
                    # skip language tag \x00 and translated keyword \x00
                    lang_end = rest.find(b"\x00")
                    if lang_end >= 0:
                        rest2 = rest[lang_end + 1 :]
                        trans_end = rest2.find(b"\x00")
                        if trans_end >= 0:
                            text_bytes = rest2[trans_end + 1 :]
                            if comp_flag == 1:
                                text_bytes = _decompress_bounded(
                                    text_bytes, cfg.max_single_entry_bytes
                                )
                            elif len(text_bytes) > cfg.max_single_entry_bytes:
                                raise CardImportError("PNG iTXt chunk exceeds size limit.")
                            found_chunks[keyword] = text_bytes.decode("utf-8", errors="strict")

    if not seen_ihdr or not seen_iend:
        raise CardImportError("Malformed PNG file (missing IHDR or IEND).")

    encoded = found_chunks.get("ccv3") or found_chunks.get("chara")
    if not encoded:
        raise CardImportError("PNG contains neither 'ccv3' nor 'chara' character card metadata.")

    try:
        decoded_bytes = base64.b64decode(encoded.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CardImportError(f"Invalid base64 character metadata in PNG: {exc}") from exc

    if len(decoded_bytes) > cfg.max_uncompressed_bytes:
        raise CardImportError("Decoded PNG character JSON exceeds size limit.")

    try:
        parsed = json.loads(decoded_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CardImportError(f"Invalid JSON inside PNG card metadata: {exc}") from exc
    if not isinstance(parsed, dict):
        raise CardImportError("PNG character card JSON root must be an object.")
    return parsed


def _make_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def build_minimal_png() -> bytes:
    """Create a valid 1x1 RGBA PNG image in pure Python."""
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    raw_scanline = b"\x00\x88\x99\xaa\xff"
    idat = zlib.compress(raw_scanline)
    return (
        _PNG_SIGNATURE
        + _make_png_chunk(b"IHDR", ihdr)
        + _make_png_chunk(b"IDAT", idat)
        + _make_png_chunk(b"IEND", b"")
    )


def build_png_with_card(
    card_data: dict[str, Any],
    *,
    keyword: str = "ccv3",
    base_png: bytes | None = None,
) -> bytes:
    """Embed a CCv2 (`chara`) or CCv3 (`ccv3`) JSON card into a PNG `tEXt` chunk."""
    png = base_png if base_png is not None else build_minimal_png()
    if not png.startswith(_PNG_SIGNATURE):
        raise CardImportError("Base PNG has invalid signature.")
    encoded_json = base64.b64encode(
        json.dumps(card_data, ensure_ascii=False).encode("utf-8")
    )
    text_chunk = _make_png_chunk(b"tEXt", keyword.encode("latin-1") + b"\x00" + encoded_json)

    # Insert text_chunk right before IEND
    pos = len(_PNG_SIGNATURE)
    out = bytearray(_PNG_SIGNATURE)
    inserted = False
    while pos + 8 <= len(png):
        chunk_len, chunk_type = struct.unpack(">I4s", png[pos : pos + 8])
        chunk_end = pos + 8 + chunk_len + 4
        if chunk_type == b"IEND":
            out.extend(text_chunk)
            inserted = True
        out.extend(png[pos:chunk_end])
        pos = chunk_end
    if not inserted:
        raise CardImportError("Base PNG missing IEND chunk.")
    return bytes(out)


def extract_charx_archive(
    payload: bytes, limits: ImportLimitsConfig | None = None
) -> tuple[dict[str, Any], bytes | None, list[dict[str, Any]]]:
    """Safely extract `card.json`, optional avatar PNG, and lorebook JSON from a `.charx` ZIP."""
    cfg = limits or ImportLimitsConfig()
    if len(payload) > cfg.max_input_bytes:
        raise CardImportError(
            f".charx payload size {len(payload)} exceeds limit {cfg.max_input_bytes}."
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(payload), "r")
    except zipfile.BadZipFile as exc:
        raise CardImportError(f"Invalid .charx ZIP archive: {exc}") from exc

    card_json: dict[str, Any] | None = None
    avatar_bytes: bytes | None = None
    extra_lorebooks: list[dict[str, Any]] = []
    total_uncompressed = 0

    with zf:
        infos = zf.infolist()
        if len(infos) > cfg.max_archive_entries:
            raise CardImportError(
                f".charx archive has {len(infos)} entries, exceeding limit "
                f"{cfg.max_archive_entries}."
            )

        for info in infos:
            if _is_zip_symlink(info):
                raise CardImportError(f"Symlink entry forbidden in .charx: {info.filename!r}")
            if info.is_dir():
                _validate_archive_member_path(info.filename.rstrip("/"))
                continue

            member_path = _validate_archive_member_path(info.filename)
            if info.file_size > cfg.max_single_entry_bytes:
                raise CardImportError(
                    f"Archive entry '{info.filename}' declared size exceeds limit."
                )
            if info.compress_size > 0 and info.file_size > 4096:
                ratio = info.file_size / info.compress_size
                if ratio > cfg.max_compression_ratio:
                    raise CardImportError(
                        f"Archive entry '{info.filename}' rejected due to suspicious "
                        f"compression ratio ({ratio:.1f}x)."
                    )

            remaining = cfg.max_uncompressed_bytes - total_uncompressed
            if remaining <= 0:
                raise CardImportError("Archive total decompressed size exceeds security limit.")

            raw_bytes = _read_zip_member_bounded(
                zf,
                info,
                max_single=cfg.max_single_entry_bytes,
                remaining_total=remaining,
            )
            total_uncompressed += len(raw_bytes)

            lowered = member_path.as_posix().lower()
            if lowered == "card.json":
                try:
                    parsed = json.loads(raw_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise CardImportError(f"Invalid card.json in .charx: {exc}") from exc
                if not isinstance(parsed, dict):
                    raise CardImportError("card.json root must be an object.")
                card_json = parsed
            elif lowered in ("lorebook.json", "world_info.json") or lowered.endswith(
                "/lorebook.json"
            ):
                try:
                    lore_obj = json.loads(raw_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise CardImportError(f"Invalid lorebook JSON in .charx: {exc}") from exc
                if isinstance(lore_obj, dict):
                    extra_lorebooks.append(lore_obj)
            elif (
                (
                    (lowered.endswith(".png") and raw_bytes.startswith(_PNG_SIGNATURE))
                    or (
                        lowered.endswith((".jpg", ".jpeg"))
                        and raw_bytes.startswith(b"\xff\xd8\xff")
                    )
                    or (
                        lowered.endswith(".webp")
                        and len(raw_bytes) >= 12
                        and raw_bytes[:4] == b"RIFF"
                        and raw_bytes[8:12] == b"WEBP"
                    )
                )
                and (avatar_bytes is None or "icon" in lowered or "avatar" in lowered)
            ):
                avatar_bytes = raw_bytes

    if card_json is None:
        raise CardImportError(".charx archive missing required 'card.json'.")
    return card_json, avatar_bytes, extra_lorebooks


def _validate_card_assets(assets: Any) -> None:
    """Reject unsafe external/local-file URIs embedded in CCv3 `data.assets`."""
    if not isinstance(assets, list):
        return
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        uri = str(asset.get("uri") or "").strip()
        if not uri:
            continue
        low = uri.lower()
        if low.startswith(("file://", "\\\\")) or ".." in uri or (
            len(uri) >= 2 and uri[1] == ":" and uri[0].isalpha()
        ):
            raise CardImportError(f"Unsafe asset URI rejected: {uri!r}")
        if low.startswith("embeded://") or low.startswith("embedded://"):
            inner = uri.split("://", 1)[1]
            _validate_archive_member_path(inner)


def _distill_voice_anchors(name: str, mes_example: str, first_mes: str) -> str:
    """Extract concise spoken style anchors from CCv2/CCv3 `mes_example` or `first_mes`."""
    lines = ["# Voice Anchors（口语风格锚点）", ""]
    extracted_pairs: list[str] = []
    if mes_example.strip():
        for raw_line in mes_example.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.upper() == "<START>":
                continue
            cleaned = stripped.replace("{{char}}", name).replace("{{user}}", "用户")
            if _EXAMPLE_LINE_RE.match(stripped) or ":" in cleaned or "：" in cleaned:
                extracted_pairs.append(f"- {cleaned}")
            if len(extracted_pairs) >= 8:
                break
    if not extracted_pairs and first_mes.strip():
        snippet = first_mes.strip().splitlines()[0][:120]
        snippet = snippet.replace("{{char}}", name).replace("{{user}}", "你")
        extracted_pairs.append(f"- {name}：{snippet}")

    if extracted_pairs:
        lines.extend(extracted_pairs)
    else:
        lines.append("- 用户：今天忙了一整天，总算歇下来了。")
        lines.append(f"  {name}：辛苦啦，先喝口水喘口气，别急着想明天。")
    return "\n".join(lines).rstrip() + "\n"


def _distill_soul_md(card: NormalizedCard) -> str:
    parts: list[str] = [f"# SOUL — {card.name}", ""]
    parts.append("## 身份与核心设定")
    parts.append(f"- 名字：{card.name}")
    if card.personality:
        parts.append(f"- 性格特质：{card.personality}")
    if card.description:
        parts.append("")
        parts.append("## 角色档案")
        parts.append(card.description)
    if card.scenario:
        parts.append("")
        parts.append("## 默认相处背景")
        parts.append(card.scenario)
    if card.system_prompt:
        parts.append("")
        parts.append("## 角色专属规则")
        parts.append(card.system_prompt)
    parts.append("")
    parts.append("## 表达原则")
    parts.append("- 以用户的经历和感受为中心，自然口语回应，不编造未执行成功的工具操作。")
    return "\n".join(parts).rstrip() + "\n"


def normalize_card_payload(
    raw_card: dict[str, Any],
    *,
    limits: ImportLimitsConfig | None = None,
    avatar_bytes: bytes | None = None,
    extra_lorebooks: list[dict[str, Any]] | None = None,
) -> NormalizedCard:
    """Normalize CCv3, CCv2, or legacy V1 card JSON into `NormalizedCard`."""
    cfg = limits or ImportLimitsConfig()
    spec_raw = str(raw_card.get("spec") or "").strip().lower()
    if spec_raw == "chara_card_v3" and isinstance(raw_card.get("data"), dict):
        spec = "ccv3"
        data = dict(raw_card["data"])
    elif (
        spec_raw == "chara_card_v2" and isinstance(raw_card.get("data"), dict)
    ) or (isinstance(raw_card.get("data"), dict) and raw_card["data"].get("name")):
        spec = "ccv2"
        data = dict(raw_card["data"])
    elif raw_card.get("name"):
        spec = "ccv1"
        data = dict(raw_card)
    else:
        raise CardImportError("Unrecognized character card structure (missing 'name' or 'data').")

    name = str(data.get("name") or "").strip()
    if not name:
        raise CardImportError("Character card 'name' must be non-empty.")

    _validate_card_assets(data.get("assets"))

    lore_entries: list[LoreEntry] = []
    if data.get("character_book"):
        try:
            lore_entries.extend(
                parse_lorebook_entries(
                    data["character_book"], max_entries=cfg.max_lore_entries
                )
            )
        except LorebookValidationError as exc:
            raise CardImportError(str(exc)) from exc

    for extra_lb in extra_lorebooks or []:
        try:
            lore_entries.extend(
                parse_lorebook_entries(extra_lb, max_entries=cfg.max_lore_entries)
            )
        except LorebookValidationError as exc:
            raise CardImportError(str(exc)) from exc

    if len(lore_entries) > cfg.max_lore_entries:
        raise CardImportError(
            f"Combined Lorebook entries ({len(lore_entries)}) exceed limit "
            f"{cfg.max_lore_entries}."
        )

    tags_raw = data.get("tags")
    tags = (
        [str(t).strip() for t in tags_raw if str(t).strip()]
        if isinstance(tags_raw, list)
        else []
    )

    first_mes = str(data.get("first_mes") or "").strip()
    alt_raw = data.get("alternate_greetings")
    alternate_greetings = (
        [str(g).strip() for g in alt_raw if isinstance(g, str) and g.strip()]
        if isinstance(alt_raw, list)
        else []
    )

    canonical_data = dict(data)
    canonical_data["name"] = name
    canonical_data["first_mes"] = first_mes
    canonical_data["alternate_greetings"] = alternate_greetings
    canonical_ccv3 = {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": canonical_data,
    }

    # Extract CCv2/CCv3 `extensions.regex_scripts` (ReDoS validated)
    warnings: list[str] = []
    extensions_obj = data.get("extensions") if isinstance(data.get("extensions"), dict) else {}
    regex_scripts: list[RegexScript] = []
    if extensions_obj.get("regex_scripts"):
        regex_scripts, regex_warnings = parse_regex_scripts(
            extensions_obj["regex_scripts"], strict=False
        )
        warnings.extend(regex_warnings)

    # Extract optional MVU schema & initial workspace variables from `extensions.mvu`
    var_schemas: dict[str, dict[str, Any]] = {}
    initial_workspace_vars: dict[str, dict[str, Any]] = {}
    mvu_ext = extensions_obj.get("mvu") if isinstance(extensions_obj.get("mvu"), dict) else None
    cc_ext = (
        extensions_obj.get("companion_core")
        if isinstance(extensions_obj.get("companion_core"), dict)
        else {}
    )
    default_ws_id = str(
        (mvu_ext or {}).get("workspace_id")
        or cc_ext.get("default_workspace_id")
        or "default_rp"
    ).strip()

    if mvu_ext is not None:
        raw_schema = mvu_ext.get("schema") or mvu_ext.get("var_schema") or mvu_ext.get("variables")
        if isinstance(raw_schema, dict) and raw_schema:
            try:
                norm_schema = normalize_var_schema(raw_schema)
                ws_scope = validate_workspace_scope(f"workspace:{default_ws_id}")
                var_schemas["default"] = norm_schema
                var_schemas[ws_scope] = norm_schema
                init_vals = extract_initial_vars_from_schema(norm_schema)
                raw_init = mvu_ext.get("initial_vars")
                if isinstance(raw_init, dict):
                    props = norm_schema.get("properties", {})
                    for k, v in raw_init.items():
                        init_vals[str(k)] = validate_var_value(str(k), v, props.get(str(k)))
                if init_vals:
                    initial_workspace_vars[ws_scope] = init_vals
            except MVUValidationError as exc:
                warnings.append(f"MVU schema ignored: {exc}")

    return NormalizedCard(
        name=name,
        spec=spec,
        description=str(data.get("description") or "").strip(),
        personality=str(data.get("personality") or "").strip(),
        scenario=str(data.get("scenario") or "").strip(),
        first_mes=first_mes,
        alternate_greetings=alternate_greetings,
        mes_example=str(data.get("mes_example") or "").strip(),
        system_prompt=str(data.get("system_prompt") or "").strip(),
        creator_notes=str(data.get("creator_notes") or "").strip(),
        tags=tags,
        lore_entries=lore_entries,
        regex_scripts=regex_scripts,
        var_schemas=var_schemas,
        initial_workspace_vars=initial_workspace_vars,
        raw_ccv3=canonical_ccv3,
        avatar_bytes=avatar_bytes,
        warnings=warnings,
    )


def parse_character_card_bytes(
    payload: bytes,
    filename: str,
    *,
    limits: ImportLimitsConfig | None = None,
) -> NormalizedCard:
    """Parse raw bytes of `.png`, `.json`, or `.charx` into a validated `NormalizedCard`."""
    cfg = limits or ImportLimitsConfig()
    if not payload:
        raise CardImportError("Empty character card payload.")
    if len(payload) > cfg.max_input_bytes:
        raise CardImportError(
            f"Input payload size {len(payload)} exceeds limit {cfg.max_input_bytes}."
        )

    lower_name = filename.strip().lower()
    if lower_name.endswith(".png") or payload.startswith(_PNG_SIGNATURE):
        raw_card = parse_png_card_chunks(payload, limits=cfg)
        return normalize_card_payload(raw_card, limits=cfg, avatar_bytes=payload)

    if lower_name.endswith(".charx") or lower_name.endswith(".zip") or payload[:4] == b"PK\x03\x04":
        raw_card, avatar_bytes, extra_lbs = extract_charx_archive(payload, limits=cfg)
        return normalize_card_payload(
            raw_card,
            limits=cfg,
            avatar_bytes=avatar_bytes,
            extra_lorebooks=extra_lbs,
        )

    if lower_name.endswith(".json") or payload.lstrip().startswith(b"{"):
        try:
            raw_card = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CardImportError(f"Invalid JSON character card: {exc}") from exc
        if not isinstance(raw_card, dict):
            raise CardImportError("JSON character card root must be an object.")
        return normalize_card_payload(raw_card, limits=cfg)

    raise CardImportError(f"Unsupported character card format: {filename!r}")


def import_character_card(
    bundle: SoulBundleManager,
    payload: bytes,
    filename: str,
    *,
    companion_id: str | None = None,
    limits: ImportLimitsConfig | None = None,
    overwrite: bool = False,
) -> CharacterImportResult:
    """Atomically import a CCv2/CCv3 PNG, JSON, or `.charx` card into a Portable Soul Bundle.

    Guarantees zero partial writes on failure and preserves existing companions and external files.
    """
    cfg = limits or ImportLimitsConfig()
    normalized = parse_character_card_bytes(payload, filename, limits=cfg)

    raw_id = companion_id if companion_id is not None else _derive_companion_id(normalized.name)
    try:
        valid_id = validate_identifier(raw_id, label="companion_id")
    except SandboxViolationError as exc:
        raise CardImportError(str(exc)) from exc

    target_root = bundle.companion_root(valid_id)
    if target_root.exists() and not overwrite:
        raise CardImportError(
            f"Companion '{valid_id}' already exists. Pass overwrite=True to replace."
        )

    bundle.data_dir.mkdir(parents=True, exist_ok=True)
    stage_parent = Path(tempfile.mkdtemp(prefix=".import_stage_", dir=str(bundle.data_dir)))
    backup_dir: Path | None = None

    try:
        stage_root = stage_parent / valid_id
        stage_bundle = SoulBundleManager(
            stage_parent,
            bundle.global_dir,
            memory_md_max_lines=bundle.memory_md_max_lines,
            global_memory_shared=bundle.global_memory_shared,
        )
        soul_md = _distill_soul_md(normalized)
        voice_anchors_md = _distill_voice_anchors(
            normalized.name, normalized.mes_example, normalized.first_mes
        )
        stage_bundle.init_companion(
            valid_id,
            display_name=normalized.name,
            soul_md=soul_md,
            voice_anchors_md=voice_anchors_md,
            overwrite=True,
        )

        # Write canonical CCv3 character.json
        extensions = normalized.raw_ccv3["data"].setdefault("extensions", {})
        if isinstance(extensions, dict):
            extensions["companion_core"] = {
                "companion_id": valid_id,
                "source_spec": normalized.spec,
            }
        (stage_root / "character.json").write_text(
            json.dumps(normalized.raw_ccv3, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        initial_state = CompanionState(
            var_schemas=dict(normalized.var_schemas),
            workspace_vars={
                scope: dict(vals) for scope, vals in normalized.initial_workspace_vars.items()
            },
        )
        (stage_root / "state.json").write_text(
            initial_state.model_dump_json(indent=2),
            encoding="utf-8",
        )

        if normalized.regex_scripts:
            (stage_root / "regex_scripts.json").write_text(
                json.dumps(
                    {"scripts": [s.model_dump() for s in normalized.regex_scripts]},
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        if normalized.lore_entries:
            lore_payload = serialize_lorebook(
                normalized.lore_entries, name=f"{normalized.name} Lorebook"
            )
            (stage_root / "lorebook.json").write_text(
                json.dumps(lore_payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        if normalized.avatar_bytes is not None:
            assets_dir = stage_root / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)
            if normalized.avatar_bytes.startswith(_PNG_SIGNATURE):
                avatar_ext, avatar_mime = "png", "image/png"
                (stage_root / "avatar.png").write_bytes(normalized.avatar_bytes)
            elif normalized.avatar_bytes.startswith(b"\xff\xd8\xff"):
                avatar_ext, avatar_mime = "jpg", "image/jpeg"
            else:
                avatar_ext, avatar_mime = "webp", "image/webp"
            avatar_filename = f"avatar.{avatar_ext}"
            (assets_dir / avatar_filename).write_bytes(normalized.avatar_bytes)
            (assets_dir / "avatar.json").write_text(
                json.dumps(
                    {
                        "kind": "custom",
                        "filename": avatar_filename,
                        "media_type": avatar_mime,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        # Atomic commit into target_root with backup rollback on overwrite
        if target_root.exists():
            backup_dir = stage_parent / f".backup_{valid_id}"
            shutil.move(str(target_root), str(backup_dir))
        try:
            shutil.move(str(stage_root), str(target_root))
        except Exception:
            if backup_dir is not None and backup_dir.exists() and not target_root.exists():
                shutil.move(str(backup_dir), str(target_root))
            raise
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)

    greetings_total = (1 if normalized.first_mes else 0) + len(normalized.alternate_greetings)
    mvu_vars_count = sum(len(v) for v in normalized.initial_workspace_vars.values())
    return CharacterImportResult(
        companion_id=valid_id,
        name=normalized.name,
        spec=normalized.spec,
        lore_entries_count=len(normalized.lore_entries),
        greetings_count=greetings_total,
        regex_scripts_count=len(normalized.regex_scripts),
        mvu_vars_count=mvu_vars_count,
        has_avatar=normalized.avatar_bytes is not None,
        skills_count=1,
        warnings=normalized.warnings,
    )


def read_companion_greetings(
    bundle: SoulBundleManager,
    companion_id: str,
    *,
    user_name: str = "你",
) -> list[dict[str, Any]]:
    """Read `first_mes` + `alternate_greetings` from a companion's `character.json`."""
    char_path = bundle.resolve_companion_file(companion_id, "character.json")
    if not char_path.is_file():
        return []
    try:
        raw = json.loads(char_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, dict):
        return []
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    char_name = str(data.get("name") or companion_id).strip() or companion_id

    def _render(text: str) -> str:
        return (
            text.replace("{{char}}", char_name)
            .replace("{{CHAR}}", char_name)
            .replace("{{user}}", user_name)
            .replace("{{USER}}", user_name)
            .strip()
        )

    greetings: list[dict[str, Any]] = []
    first_mes = str(data.get("first_mes") or "").strip()
    if first_mes:
        greetings.append(
            {
                "index": 0,
                "label": "默认开场白",
                "is_primary": True,
                "content": _render(first_mes),
                "raw_content": first_mes,
            }
        )
    alt_raw = data.get("alternate_greetings")
    if isinstance(alt_raw, list):
        for alt in alt_raw:
            if isinstance(alt, str) and alt.strip():
                idx = len(greetings)
                greetings.append(
                    {
                        "index": idx,
                        "label": f"备用开场白 #{idx}",
                        "is_primary": False,
                        "content": _render(alt),
                        "raw_content": alt.strip(),
                    }
                )
    return greetings
