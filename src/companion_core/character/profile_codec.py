"""Lossless bidirectional codec between Markdown truth files and friendly profile/note cards."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, Field

from companion_core.character.avatar import get_avatar_info
from companion_core.memory.bundle import SoulBundleManager

_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_TITLE_RE = re.compile(r"^#\s+SOUL\s*[—\-–:]\s*(.+?)\s*$", re.IGNORECASE)
_TAG_SPLIT_RE = re.compile(r"[、,，/｜|]+")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_IDENTITY_TITLES = {"核心定位", "身份与性格", "身份与核心设定", "基础档案", "基础信息"}
_BACKSTORY_TITLES = {"背景故事与设定", "角色档案", "默认相处背景", "背景设定"}
_SOUL_FIELDS = {
    "display_name": ("名字", "昵称", "姓名"),
    "tagline": ("一句话简介", "定位", "简介"),
    "personality_tags": ("性格标签", "标签"),
}
_CALL_NAME_TITLES = {"基础信息", "TA 怎么称呼你"}
_NOTE_TITLES = {
    "likes_habits": ("你的喜好与习惯", "喜好与习惯"),
    "recent_focus": ("最近在忙的事", "近况与待办"),
    "boundaries": ("不想被提起的小雷区", "雷区"),
}


class SpeakingExample(BaseModel):
    user: str = ""
    assistant: str = ""


class UserNotesWall(BaseModel):
    call_name: str = ""
    likes_habits: list[str] = Field(default_factory=list)
    recent_focus: list[str] = Field(default_factory=list)
    boundaries: list[str] = Field(default_factory=list)
    extra_sections: str = ""


class CompanionProfilePayload(BaseModel):
    companion_id: str
    display_name: str
    tagline: str = ""
    personality_tags: list[str] = Field(default_factory=list)
    speaking_examples: list[SpeakingExample] = Field(default_factory=list)
    backstory: str = ""
    extra_soul_sections: str = ""
    user_notes: UserNotesWall = Field(default_factory=UserNotesWall)
    avatar: dict[str, Any] = Field(default_factory=dict)


class CompanionProfileUpdate(BaseModel):
    display_name: str = Field(default="", min_length=1, max_length=80)
    tagline: str = Field(default="", max_length=400)
    personality_tags: list[str] = Field(default_factory=list)
    speaking_examples: list[SpeakingExample] = Field(default_factory=list)
    backstory: str = Field(default="", max_length=6000)
    extra_soul_sections: str | None = None
    user_notes: UserNotesWall | None = None


def _outside_fences(lines: list[str]) -> Iterator[tuple[int, str]]:
    fence = ""
    for index, line in enumerate(lines):
        match = _FENCE_RE.match(line)
        if match:
            marker, trailing = match.groups()
            if not fence:
                fence = marker
                continue
            if marker.startswith(fence) and not trailing.strip():
                fence = ""
                continue
        if not fence:
            yield index, line


def _markdown_sections(md_text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    lines = md_text.splitlines(keepends=True)
    headings = [
        index
        for index, line in _outside_fences(lines)
        if _HEADING_RE.fullmatch(line.rstrip("\r\n"))
    ]
    ends = [*headings, len(lines)]
    return lines[: ends[0]], [
        (lines[start], lines[start + 1 : end])
        for start, end in zip(headings, ends[1:], strict=True)
    ]


def _heading_title(line: str) -> str:
    return line.strip()[2:].strip()


def _extract_bullet_kv(line: str) -> tuple[str, str] | None:
    if len(line) - len(line.lstrip(" ")) >= 4 or line.startswith("\t"):
        return None
    stripped = line.strip()
    if stripped.startswith(("- ", "* ")):
        body = stripped[2:].strip()
    else:
        return None
    for sep in ("：", ":"):
        if sep in body:
            k, v = body.split(sep, 1)
            key = k.strip(" *_`")
            val = v.strip()
            if key and len(key) <= 16:
                return key, val
    return None


def _clean_tags(raw_tags: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_tags:
        for piece in _TAG_SPLIT_RE.split(item):
            t = piece.strip(" 。.；;!！-·")
            if t and len(t) <= 24 and t not in seen:
                seen.add(t)
                cleaned.append(t)
    return cleaned[:16]


def _extract_tags_from_traits_sentence(text: str) -> list[str]:
    first_clause = re.split(r"[。；;]", text.strip())[0]
    parts = _TAG_SPLIT_RE.split(first_clause)
    tags: list[str] = []
    for part in parts:
        p = part.strip(" ，。、")
        if 1 <= len(p) <= 12:
            tags.append(p)
    return _clean_tags(tags)[:8]


def _parse_soul_md(companion_id: str, soul_md: str) -> tuple[str, str, list[str], str, str]:
    """Parse SOUL.md into `(display_name, tagline, tags, backstory, extra_soul_sections)`."""
    header, sections = _markdown_sections(soul_md)

    display_name = ""
    for _, line in _outside_fences(header):
        m = _TITLE_RE.match(line.strip())
        if m:
            raw_title = m.group(1).strip()
            display_name = re.split(r"[（(]", raw_title)[0].strip()
            break

    tagline: str | None = None
    tags: list[str] | None = None
    traits = ""
    backstory_parts: list[str] = []
    extra_blocks: list[str] = []

    for heading, lines in sections:
        title = _heading_title(heading)
        body_text = "".join(lines).strip()
        if title in _IDENTITY_TITLES:
            unmatched_lines = lines.copy()
            for index, raw in _outside_fences(lines):
                kv = _extract_bullet_kv(raw)
                if kv is None:
                    continue
                key, val = kv
                if key in _SOUL_FIELDS["display_name"]:
                    if val:
                        display_name = val
                elif key in _SOUL_FIELDS["tagline"]:
                    if tagline is None:
                        tagline = val
                elif key in _SOUL_FIELDS["personality_tags"]:
                    tags = [*(tags or []), *_clean_tags([val])]
                elif key in ("核心特质", "性格特质"):
                    traits = traits or val
                    continue
                else:
                    continue
                unmatched_lines[index] = ""
            unmatched_text = "".join(unmatched_lines).strip()
            if unmatched_text:
                extra_blocks.append(f"## {title}\n{unmatched_text}")
        elif title in _BACKSTORY_TITLES:
            if body_text:
                backstory_parts.append(body_text)
        else:
            if body_text:
                extra_blocks.append(f"## {title}\n{body_text}")

    if not display_name:
        display_name = companion_id

    return (
        display_name,
        tagline if tagline is not None else traits,
        _clean_tags(tags) if tags is not None else _extract_tags_from_traits_sentence(traits),
        "\n\n".join(backstory_parts).strip(),
        "\n\n".join(extra_blocks).strip(),
    )


def _append_section(lines: list[str], title: str, body: list[str]) -> None:
    if lines and not lines[-1].endswith("\n"):
        lines.append("\n")
    lines.extend([f"\n## {title}\n", *body])


def _patch_soul(md: str, changed: dict[str, Any]) -> str:
    header, sections = _markdown_sections(md)
    if "display_name" in changed:
        for index, line in _outside_fences(header):
            match = _TITLE_RE.fullmatch(line.rstrip("\r\n"))
            if match:
                old_name = re.split(r"[（(]", match[1])[0].rstrip()
                start = match.start(1)
                header[index] = (
                    line[:start] + changed["display_name"] + line[start + len(old_name) :]
                )
                break
    identity_values = {
        field: "、".join(changed[field]) if field == "personality_tags" else changed[field]
        for field in _SOUL_FIELDS
        if field in changed
    }
    remove_keys = {key for field in identity_values for key in _SOUL_FIELDS[field]}
    identity_entries = [
        f"- {_SOUL_FIELDS[field][0]}：{value}\n" for field, value in identity_values.items()
    ]
    backstory_changed = "backstory" in changed
    backstory = changed.get("backstory", "")
    result = header.copy()
    for heading, body in sections:
        title = _heading_title(heading)
        if title in _IDENTITY_TITLES and remove_keys:
            edited_lines = {
                index
                for index, line in _outside_fences(body)
                if (kv := _extract_bullet_kv(line)) is not None and kv[0] in remove_keys
            }
            body = [
                *identity_entries,
                *(line for i, line in enumerate(body) if i not in edited_lines),
            ]
            identity_entries = []
        elif title in _BACKSTORY_TITLES and backstory_changed:
            body = [f"{backstory}\n\n"] if backstory else []
            backstory = ""
        result.extend([heading + "\n" if body and not heading.endswith("\n") else heading, *body])
    if identity_entries:
        _append_section(result, "核心定位", identity_entries)
    if backstory:
        _append_section(result, "背景故事与设定", [f"{backstory}\n"])
    return "".join(result)


_VOICE_LINE = re.compile(r"^([ \t]*)([-*] )?([^：:\n]{1,80})[：:]\s*(.*)$")


def _voice_examples(voice_md: str, display_name: str) -> tuple[list[SpeakingExample], set[int]]:
    """Parse examples and return their line numbers so prose and style hints can stay in place."""
    examples: list[SpeakingExample] = []
    consumed: set[int] = set()
    lines = voice_md.splitlines(keepends=True)
    speakers = {display_name, "助手", "角色", "Assistant", "assistant"}
    if lines and lines[0].startswith("# Voice Anchors") and " — " in lines[0]:
        speakers.add(lines[0].rsplit(" — ", 1)[1].strip().rstrip("）)"))
    active: SpeakingExample | None = None
    role = ""
    last_line = -2
    for index, raw in _outside_fences(lines):
        if index != last_line + 1:
            active = None
        line = raw.rstrip("\r\n")
        match = _VOICE_LINE.fullmatch(line)
        if (
            active is not None
            and line.startswith("  ")
            and (line.startswith("    ") or match is None or match[3].strip() not in speakers)
        ):
            content = line[4:] if line.startswith("    ") else line[2:]
            setattr(active, role, getattr(active, role) + "\n" + content)
        else:
            if match is None:
                active = None
                continue
            indent, bullet, label, content = match.groups()
            label = label.strip()
            if not label or label == "风格提示" or not (bullet or (indent and active)):
                active = None
                continue
            if label in ("用户", "User", "user") and bullet:
                active = SpeakingExample(user=content)
                examples.append(active)
                role = "user"
            elif label in speakers:
                if active is None or role == "assistant":
                    active = SpeakingExample()
                    examples.append(active)
                active.assistant = content
                role = "assistant"
            else:
                active = None
                continue
        consumed.add(index)
        last_line = index
    return [
        example for example in examples if example.user.strip() or example.assistant.strip()
    ], consumed


def _patch_voice(md: str, existing_name: str, examples: list[SpeakingExample]) -> str:
    _, consumed = _voice_examples(md, existing_name)
    unchanged = [
        line for index, line in enumerate(md.splitlines(keepends=True)) if index not in consumed
    ]
    examples_md: list[str] = []
    for example in examples:
        for utterance, prefix in (
            (example.user, "- 用户："),
            (example.assistant, "  助手：" if example.user.strip() else "- 助手："),
        ):
            if utterance.strip():
                first, *continuation = utterance.strip().splitlines()
                examples_md.append(f"{prefix}{first}\n")
                examples_md.extend(f"    {line}\n" for line in continuation)
        if example.user.strip() or example.assistant.strip():
            examples_md.append("\n")
    if unchanged and not unchanged[-1].endswith("\n"):
        unchanged.append("\n")
    if not unchanged:
        unchanged.append("# Voice Anchors（口语风格锚点）\n")
    return "".join([*unchanged, "\n", *examples_md])


def _user_entries(title: str, lines: list[str]) -> dict[int, tuple[str, str]]:
    entries: dict[int, tuple[str, str]] = {}
    found_name = False
    for index, line in _outside_fences(lines):
        if len(line) - len(line.lstrip(" ")) >= 4 or line.startswith("\t"):
            continue
        bullet = line.strip()
        if not bullet.startswith(("- ", "* ")):
            continue
        kv = _extract_bullet_kv(line)
        value = bullet[2:]
        if title in _CALL_NAME_TITLES:
            if kv and kv[0] in ("称呼", "昵称", "名字"):
                entries[index] = ("call_name", kv[1])
                found_name = True
            elif kv and kv[0] in ("常见作息", "作息", "习惯", "喜好", "偏好"):
                entries[index] = ("likes_habits", kv[1])
            elif kv is None and not found_name:
                entries[index] = ("call_name", value)
                found_name = True
        elif title == "偏好与雷区":
            key, value = kv if kv else ("", value)
            boundary = any(word in key for word in ("雷区", "忌", "讨厌"))
            field = "boundaries" if boundary else "likes_habits"
            entries[index] = (field, value)
        else:
            for field, titles in _NOTE_TITLES.items():
                if title in titles:
                    entries[index] = (field, value)
                    break
    return entries


def _parse_user_md(user_md: str) -> UserNotesWall:
    _, sections = _markdown_sections(user_md)
    notes = UserNotesWall()
    extras: list[str] = []
    for heading, lines in sections:
        entries = _user_entries(_heading_title(heading), lines)
        for field, value in entries.values():
            if field == "call_name":
                notes.call_name = value
            else:
                bucket = getattr(notes, field)
                if value and value not in bucket:
                    bucket.append(value)
        unparsed = "".join(line for index, line in enumerate(lines) if index not in entries).strip()
        if unparsed:
            extras.append(f"{heading.rstrip()}\n{unparsed}")
    notes.extra_sections = "\n\n".join(extras)
    return notes


def _patch_user(md: str, changed: dict[str, Any]) -> str:
    header, sections = _markdown_sections(md)
    additions = {
        "基础信息": [f"- 称呼：{changed['call_name']}\n"] if "call_name" in changed else [],
        **{
            titles[0]: [f"- {value}\n" for value in changed.get(field, [])]
            for field, titles in _NOTE_TITLES.items()
        },
    }
    result = header.copy()
    for heading, lines in sections:
        title = _heading_title(heading)
        entries = _user_entries(title, lines)
        added = additions.pop(title, [])
        result.extend([heading + "\n" if added and not heading.endswith("\n") else heading, *added])
        result.extend(
            line
            for index, line in enumerate(lines)
            if index not in entries or entries[index][0] not in changed
        )
    for title, lines in additions.items():
        if lines:
            _append_section(result, title, lines)
    return "".join(result)


def read_companion_profile(
    bundle: SoulBundleManager,
    companion_id: str,
) -> CompanionProfilePayload:
    """Decode `SOUL.md`, `voice_anchors.md`, `USER.md`, and avatar info into structured JSON."""
    soul_md = bundle.read_soul(companion_id)
    voice_md = bundle.read_voice_anchors(companion_id)
    user_md = bundle.read_user(companion_id)

    display_name, tagline, tags, backstory, extra_soul = _parse_soul_md(companion_id, soul_md)
    examples, _ = _voice_examples(voice_md, display_name)
    user_notes = _parse_user_md(user_md)
    avatar = get_avatar_info(bundle, companion_id)

    return CompanionProfilePayload(
        companion_id=companion_id,
        display_name=display_name,
        tagline=tagline,
        personality_tags=tags,
        speaking_examples=examples,
        backstory=backstory,
        extra_soul_sections=extra_soul,
        user_notes=user_notes,
        avatar=avatar,
    )


def write_companion_profile(
    bundle: SoulBundleManager,
    companion_id: str,
    update: CompanionProfileUpdate,
) -> CompanionProfilePayload:
    """Losslessly write structured profile and user impression notes back to Markdown files."""
    existing = read_companion_profile(bundle, companion_id)

    # Friendly fields edit their recognized Markdown entries in place.
    soul_changes = {
        field: getattr(update, field)
        for field in (*_SOUL_FIELDS, "backstory")
        if field in update.model_fields_set and getattr(update, field) != getattr(existing, field)
    }
    if "display_name" in soul_changes:
        soul_changes["display_name"] = update.display_name.strip() or existing.display_name
    if "personality_tags" in soul_changes:
        soul_changes["personality_tags"] = _clean_tags(update.personality_tags)
    if soul_changes:
        soul_md = bundle.read_soul(companion_id)
        bundle.write_soul(companion_id, _patch_soul(soul_md, soul_changes))

    if (
        "speaking_examples" in update.model_fields_set
        and update.speaking_examples != existing.speaking_examples
    ):
        voice_md = bundle.read_voice_anchors(companion_id)
        new_voice = _patch_voice(voice_md, existing.display_name, update.speaking_examples)
        bundle.write_text(companion_id, "skills/voice_anchors.md", new_voice)

    if update.user_notes is not None:
        notes = update.user_notes
        note_changes = {
            field: getattr(notes, field)
            for field in ("call_name", *_NOTE_TITLES)
            if field in notes.model_fields_set
            and getattr(notes, field) != getattr(existing.user_notes, field)
        }
        if note_changes:
            user_md = bundle.read_user(companion_id)
            bundle.write_user(companion_id, _patch_user(user_md, note_changes))

    # Keep canonical character.json name synchronized if present
    char_json_path = bundle.resolve_companion_file(companion_id, "character.json")
    if "display_name" in soul_changes and char_json_path.is_file():
        try:
            raw_char = json.loads(char_json_path.read_text(encoding="utf-8"))
            if isinstance(raw_char, dict) and isinstance(raw_char.get("data"), dict):
                raw_char["data"]["name"] = soul_changes["display_name"]
                char_json_path.write_text(
                    json.dumps(raw_char, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        except (OSError, json.JSONDecodeError):
            pass

    return read_companion_profile(bundle, companion_id)
