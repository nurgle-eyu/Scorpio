"""Lorebook / World Info trigger engine (CCv2 / CCv3 / SillyTavern compatible)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from companion_core.core.types import LoreEntry
from companion_core.memory.bundle import SoulBundleManager


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_chars = len(text) - cjk_chars
    return max(1, int(cjk_chars * 1.15 + other_chars * 0.35))

_MAX_REGEX_LENGTH = 200
_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")
_SLASH_REGEX_RE = re.compile(r"^/(.+)/([ims]*)$")


class LorebookValidationError(ValueError):
    """Raised when a Lorebook payload violates structural or safety limits."""


def _is_safe_regex(pattern: str) -> bool:
    if not pattern or len(pattern) > _MAX_REGEX_LENGTH:
        return False
    return _NESTED_QUANTIFIER_RE.search(pattern) is None


def _compile_key_regex(
    key: str, *, use_regex: bool, case_sensitive: bool
) -> re.Pattern[str] | None:
    """Compile a regex key safely, supporting both `use_regex=True` and `/pattern/flags`."""
    raw_pattern: str | None = None
    flags = 0 if case_sensitive else re.IGNORECASE

    slash_match = _SLASH_REGEX_RE.match(key.strip())
    if slash_match:
        raw_pattern = slash_match.group(1)
        flag_str = slash_match.group(2)
        flags = 0
        if "i" in flag_str:
            flags |= re.IGNORECASE
        if "m" in flag_str:
            flags |= re.MULTILINE
        if "s" in flag_str:
            flags |= re.DOTALL
    elif use_regex:
        raw_pattern = key

    if raw_pattern is None or not _is_safe_regex(raw_pattern):
        return None
    try:
        return re.compile(raw_pattern, flags)
    except re.error:
        return None


def _key_matches(
    key: str,
    haystack: str,
    *,
    use_regex: bool,
    case_sensitive: bool,
) -> bool:
    cleaned = key.strip()
    if not cleaned:
        return False
    pattern = _compile_key_regex(
        cleaned,
        use_regex=use_regex,
        case_sensitive=case_sensitive,
    )
    if pattern is not None:
        return pattern.search(haystack) is not None
    if use_regex or _SLASH_REGEX_RE.match(cleaned):
        # Unsafe or invalid regex key does not match
        return False
    if case_sensitive:
        return cleaned in haystack
    return cleaned.lower() in haystack.lower()


def _extract_string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def parse_lorebook_entries(
    raw_book: Any,
    *,
    max_entries: int = 500,
) -> list[LoreEntry]:
    """Parse CCv2/CCv3 `character_book` or standalone SillyTavern `lorebook.json`."""
    if not raw_book:
        return []
    if isinstance(raw_book, list):
        raw_entries: list[Any] = raw_book
    elif isinstance(raw_book, dict):
        entries_obj = raw_book.get("entries", [])
        if isinstance(entries_obj, dict):
            raw_entries = list(entries_obj.values())
        elif isinstance(entries_obj, list):
            raw_entries = entries_obj
        else:
            raise LorebookValidationError("Lorebook 'entries' must be a list or object.")
    else:
        raise LorebookValidationError("Lorebook payload must be a JSON object or list.")

    if len(raw_entries) > max_entries:
        raise LorebookValidationError(
            f"Lorebook contains {len(raw_entries)} entries, exceeding limit {max_entries}."
        )

    parsed: list[LoreEntry] = []
    for idx, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            continue
        content = str(raw.get("content") or "").strip()
        if not content:
            continue
        entry_id = str(raw.get("entry_id") or raw.get("id") or raw.get("uid") or f"lore_{idx}")
        title = str(raw.get("title") or raw.get("name") or raw.get("comment") or "").strip()
        keys = _extract_string_list(raw.get("keys") if "keys" in raw else raw.get("key"))
        secondary_keys = _extract_string_list(
            raw.get("secondary_keys")
            if "secondary_keys" in raw
            else raw.get("keysecondary")
        )
        enabled = bool(raw.get("enabled", not bool(raw.get("disable", False))))
        constant = bool(raw.get("constant", False))
        selective = bool(raw.get("selective", False))
        use_regex = bool(raw.get("use_regex", False))
        case_sensitive = bool(raw.get("case_sensitive", False))

        extensions = raw.get("extensions") if isinstance(raw.get("extensions"), dict) else {}
        priority = int(raw.get("priority", 100) or 100)
        insertion_order = int(
            raw.get("insertion_order", raw.get("order", 100)) or 100
        )
        depth = int(raw.get("depth", extensions.get("depth", 0)) or 0)
        position = str(raw.get("position") or "before_char")

        parsed.append(
            LoreEntry(
                entry_id=entry_id,
                title=title,
                content=content,
                constant=constant,
                keys=keys,
                secondary_keys=secondary_keys,
                selective=selective,
                use_regex=use_regex,
                case_sensitive=case_sensitive,
                enabled=enabled,
                priority=priority,
                insertion_order=insertion_order,
                depth=max(0, depth),
                position=position,
            )
        )
    return parsed


def serialize_lorebook(entries: Sequence[LoreEntry], *, name: str = "Lorebook") -> dict[str, Any]:
    """Serialize LoreEntry list into canonical CCv3-compatible lorebook.json structure."""
    return {
        "name": name,
        "entries": [entry.model_dump() for entry in entries],
    }


class LorebookEngine:
    """Loads companion Lorebooks and performs budget-bounded constant & dynamic matching."""

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        *,
        max_entries: int = 500,
        scan_depth: int = 4,
    ) -> None:
        self.bundle = bundle_manager
        self.max_entries = max_entries
        self.scan_depth = scan_depth

    def load_entries(self, companion_id: str) -> list[LoreEntry]:
        """Load Lorebook entries from `lorebook.json` (falling back to `character.json`)."""
        lore_path = self.bundle.resolve_companion_file(companion_id, "lorebook.json")
        if lore_path.exists():
            raw = json.loads(lore_path.read_text(encoding="utf-8"))
            return parse_lorebook_entries(raw, max_entries=self.max_entries)

        char_path = self.bundle.resolve_companion_file(companion_id, "character.json")
        if char_path.exists():
            raw_char = json.loads(char_path.read_text(encoding="utf-8"))
            data = raw_char.get("data") if isinstance(raw_char, dict) else None
            if isinstance(data, dict) and data.get("character_book"):
                return parse_lorebook_entries(
                    data["character_book"], max_entries=self.max_entries
                )
        return []

    def save_entries(
        self, companion_id: str, entries: Sequence[LoreEntry], *, name: str = "Lorebook"
    ) -> Path:
        if len(entries) > self.max_entries:
            raise LorebookValidationError(
                f"Lorebook entry count {len(entries)} exceeds limit {self.max_entries}."
            )
        payload = serialize_lorebook(entries, name=name)
        return self.bundle.write_text(
            companion_id,
            "lorebook.json",
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )

    def get_constant_entries(
        self,
        companion_id: str,
        *,
        token_budget: int = 1024,
    ) -> list[LoreEntry]:
        """Return enabled constant Lorebook entries fitting within `token_budget`."""
        entries = [e for e in self.load_entries(companion_id) if e.enabled and e.constant]
        entries.sort(key=lambda e: (-e.priority, e.insertion_order, e.entry_id))
        selected = self._select_within_budget(entries, token_budget)
        selected.sort(key=lambda e: (e.insertion_order, e.entry_id))
        return selected

    def match(
        self,
        companion_id: str,
        text: str,
        token_budget: int,
        *,
        recent_texts: Sequence[str] = (),
        include_constant: bool = False,
    ) -> list[LoreEntry]:
        """Match keyword/regex Lorebook entries against current + recent scan window."""
        all_entries = [e for e in self.load_entries(companion_id) if e.enabled]
        if not all_entries:
            return []

        scan_parts = list(recent_texts[-self.scan_depth :]) if recent_texts else []
        if text:
            scan_parts.append(text)
        haystack = "\n".join(scan_parts)

        matched: list[LoreEntry] = []
        for entry in all_entries:
            if entry.constant:
                if include_constant:
                    matched.append(entry)
                continue
            if not entry.keys:
                continue
            primary_hit = any(
                _key_matches(
                    k,
                    haystack,
                    use_regex=entry.use_regex,
                    case_sensitive=entry.case_sensitive,
                )
                for k in entry.keys
            )
            if not primary_hit:
                continue
            if entry.selective and entry.secondary_keys:
                secondary_hit = any(
                    _key_matches(
                        k,
                        haystack,
                        use_regex=entry.use_regex,
                        case_sensitive=entry.case_sensitive,
                    )
                    for k in entry.secondary_keys
                )
                if not secondary_hit:
                    continue
            matched.append(entry)

        # Prioritize highest priority first for budget selection, then order by depth & insertion
        matched.sort(key=lambda e: (-e.priority, e.insertion_order, e.entry_id))
        selected = self._select_within_budget(matched, token_budget)
        selected.sort(key=lambda e: (e.depth, e.insertion_order, e.entry_id))
        return selected

    @staticmethod
    def _select_within_budget(entries: Sequence[LoreEntry], token_budget: int) -> list[LoreEntry]:
        if token_budget <= 0:
            return []
        selected: list[LoreEntry] = []
        used = 0
        for entry in entries:
            cost = _estimate_tokens(f"{entry.title}\n{entry.content}")
            if used + cost > token_budget:
                continue
            selected.append(entry)
            used += cost
        return selected
