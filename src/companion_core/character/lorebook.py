"""Lorebook / World Info trigger engine (CCv2 / CCv3 / SillyTavern compatible).

v0.3 S2 enhancements:
  - Recursive triggering (`max_recursion_depth=3`) with strict cycle protection
  - Sticky / Cooldown / Delay / Probability stateful scheduling per session/scope
  - Controlled AST condition evaluation over MVU `workspace_vars` (zero `eval()`)
  - Exact `depth` insertion metadata without polluting Prompt Cache Segments 1 & 2
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from companion_core.character.condition_eval import (
    UnsafeConditionError,
    evaluate_condition,
    parse_safe_condition,
)
from companion_core.character.regex_pipeline import is_safe_regex_pattern
from companion_core.core.types import LoreEntry
from companion_core.memory.bundle import SoulBundleManager

MAX_RECURSION_DEPTH_CAP = 3
_SLASH_REGEX_RE = re.compile(r"^/(.+)/([ims]*)$")


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_chars = len(text) - cjk_chars
    return max(1, int(cjk_chars * 1.15 + other_chars * 0.35))


class LorebookValidationError(ValueError):
    """Raised when a Lorebook payload violates structural or safety limits."""


def _is_safe_regex(pattern: str) -> bool:
    safe, _ = is_safe_regex_pattern(pattern)
    return safe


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


def _normalize_probability(raw_prob: Any) -> float:
    if raw_prob is None:
        return 1.0
    try:
        val = float(raw_prob)
    except (TypeError, ValueError):
        return 1.0
    if val > 1.0:
        val = val / 100.0
    return max(0.0, min(1.0, val))


def _normalize_role(raw_role: Any) -> str:
    if isinstance(raw_role, int):
        return {0: "system", 1: "user", 2: "assistant"}.get(raw_role, "system")
    val = str(raw_role or "system").strip().lower()
    return val if val in ("system", "user", "assistant") else "system"


def parse_lorebook_entries(
    raw_book: Any,
    *,
    max_entries: int = 500,
    strict_conditions: bool = False,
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
        position = str(raw.get("position") or extensions.get("position") or "before_char")
        group = str(raw.get("group") or extensions.get("group") or "").strip()

        sticky = max(0, min(50, int(raw.get("sticky", extensions.get("sticky", 0)) or 0)))
        cooldown = max(0, min(50, int(raw.get("cooldown", extensions.get("cooldown", 0)) or 0)))
        delay = max(0, min(200, int(raw.get("delay", extensions.get("delay", 0)) or 0)))
        probability = _normalize_probability(
            raw.get("probability", extensions.get("probability", 1.0))
        )
        prevent_recursion = bool(
            raw.get(
                "prevent_recursion",
                raw.get("preventRecursion", extensions.get("prevent_recursion", False)),
            )
        )
        exclude_recursion = bool(
            raw.get(
                "exclude_recursion",
                raw.get("excludeRecursion", extensions.get("exclude_recursion", False)),
            )
        )
        role = _normalize_role(raw.get("role", extensions.get("role", "system")))

        raw_cond = raw.get("condition", extensions.get("condition"))
        condition: str | None = (
            str(raw_cond).strip() if isinstance(raw_cond, str) and raw_cond.strip() else None
        )
        if condition is not None and strict_conditions:
            try:
                parse_safe_condition(condition)
            except UnsafeConditionError as exc:
                raise LorebookValidationError(
                    f"Unsafe condition in lore entry '{entry_id}': {exc}"
                ) from exc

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
                group=group,
                sticky=sticky,
                cooldown=cooldown,
                delay=delay,
                probability=probability,
                condition=condition,
                prevent_recursion=prevent_recursion,
                exclude_recursion=exclude_recursion,
                role=role,  # type: ignore[arg-type]
            )
        )
    return parsed


def serialize_lorebook(entries: Sequence[LoreEntry], *, name: str = "Lorebook") -> dict[str, Any]:
    """Serialize LoreEntry list into canonical CCv3-compatible lorebook.json structure."""
    return {
        "name": name,
        "entries": [entry.model_dump() for entry in entries],
    }


@dataclass
class _LoreSessionState:
    turn_counter: int = 0
    sticky_until: dict[str, int] = field(default_factory=dict)
    cooldown_until: dict[str, int] = field(default_factory=dict)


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
        self._sessions: dict[tuple[str, str], _LoreSessionState] = {}

    def restore_session(self, companion_id: str, session_key: str, snapshot: dict | None) -> None:
        if snapshot is None:
            self.reset_session(companion_id, session_key)
        else:
            self._sessions[companion_id, session_key] = _LoreSessionState(
                turn_counter=snapshot["turn_counter"],
                sticky_until=dict(snapshot["sticky_until"]),
                cooldown_until=dict(snapshot["cooldown_until"]),
            )

    def reset_session(self, companion_id: str, session_key: str | None = None) -> None:
        """Reset sticky/cooldown/delay counters for a session (or all sessions of a companion)."""
        if session_key is None:
            keys = [k for k in self._sessions if k[0] == companion_id]
            for k in keys:
                self._sessions.pop(k, None)
        else:
            self._sessions.pop((companion_id, session_key), None)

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
        for entry in entries:
            if entry.condition:
                try:
                    parse_safe_condition(entry.condition)
                except UnsafeConditionError as exc:
                    raise LorebookValidationError(
                        f"Unsafe condition in lore entry '{entry.entry_id}': {exc}"
                    ) from exc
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
        """Return enabled unconditional constant Lorebook entries fitting within `token_budget`."""
        entries = [
            e
            for e in self.load_entries(companion_id)
            if e.enabled and e.constant and not e.condition
        ]
        entries.sort(key=lambda e: (-e.priority, e.insertion_order, e.entry_id))
        selected = self._select_within_budget(entries, token_budget)
        selected.sort(key=lambda e: (e.insertion_order, e.entry_id))
        return selected

    @staticmethod
    def _matches_keywords(entry: LoreEntry, haystack: str) -> bool:
        if not entry.keys:
            return False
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
            return False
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
                return False
        return True

    @staticmethod
    def _passes_condition(
        entry: LoreEntry,
        workspace_vars: Mapping[str, Any],
        blocked_unsafe: list[str],
    ) -> bool:
        if not entry.condition:
            return True
        try:
            return evaluate_condition(entry.condition, workspace_vars)
        except UnsafeConditionError:
            blocked_unsafe.append(entry.entry_id)
            return False

    def match(
        self,
        companion_id: str,
        text: str,
        token_budget: int,
        *,
        recent_texts: Sequence[str] = (),
        include_constant: bool = False,
        workspace_vars: Mapping[str, Any] | None = None,
        session_key: str | None = None,
        turn_index: int | None = None,
        max_recursion_depth: int = MAX_RECURSION_DEPTH_CAP,
        rng: random.Random | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> list[LoreEntry]:
        """Match Lorebook entries with recursion (<=3), sticky/cooldown/delay/prob & AST gates."""
        all_entries = [e for e in self.load_entries(companion_id) if e.enabled]
        if not all_entries:
            return []

        vars_map: Mapping[str, Any] = workspace_vars or {}
        eff_recursion_cap = max(0, min(int(max_recursion_depth), MAX_RECURSION_DEPTH_CAP))
        roller = rng or random.Random()

        # Resolve per-session stateful scheduler (sticky / cooldown / delay)
        sess_state: _LoreSessionState | None = None
        if session_key is not None:
            sess_state = self._sessions.setdefault((companion_id, session_key), _LoreSessionState())
            if turn_index is None:
                sess_state.turn_counter += 1
                eff_turn = sess_state.turn_counter
            else:
                eff_turn = int(turn_index)
                sess_state.turn_counter = max(sess_state.turn_counter, eff_turn)
        else:
            eff_turn = int(turn_index) if turn_index is not None else 1

        scan_parts = list(recent_texts[-self.scan_depth :]) if recent_texts else []
        if text:
            scan_parts.append(text)
        base_haystack = "\n".join(scan_parts)

        matched_by_id: dict[str, LoreEntry] = {}
        newly_triggered_ids: set[str] = set()
        sticky_carried_ids: list[str] = []
        cooldown_skipped_ids: list[str] = []
        delay_skipped_ids: list[str] = []
        condition_failed_ids: list[str] = []
        unsafe_condition_ids: list[str] = []
        recursion_hits: dict[int, list[str]] = {}

        # Step 1: Constant (including conditional constants) & active sticky entries
        for entry in all_entries:
            eid = entry.entry_id
            if entry.constant:
                if entry.condition:
                    # Conditional constants are evaluated dynamically (never cached in Seg 1)
                    if self._passes_condition(entry, vars_map, unsafe_condition_ids):
                        matched_by_id[eid] = entry
                    else:
                        condition_failed_ids.append(eid)
                elif include_constant:
                    matched_by_id[eid] = entry
                continue

            if sess_state is not None and sess_state.sticky_until.get(eid, 0) >= eff_turn:
                if self._passes_condition(entry, vars_map, unsafe_condition_ids):
                    matched_by_id[eid] = entry
                    sticky_carried_ids.append(eid)
                else:
                    condition_failed_ids.append(eid)

        # Step 2: Depth 0..max_recursion_depth keyword/regex matching with cycle guard
        current_haystack = base_haystack
        for rec_depth in range(eff_recursion_cap + 1):
            if not current_haystack:
                break
            round_hits: list[LoreEntry] = []
            for entry in all_entries:
                eid = entry.entry_id
                if eid in matched_by_id or entry.constant:
                    continue
                if rec_depth > 0 and entry.exclude_recursion:
                    continue
                if not entry.keys:
                    continue
                if eff_turn < entry.delay:
                    if rec_depth == 0:
                        delay_skipped_ids.append(eid)
                    continue
                if sess_state is not None and sess_state.cooldown_until.get(eid, 0) >= eff_turn:
                    if rec_depth == 0:
                        cooldown_skipped_ids.append(eid)
                    continue
                if not self._matches_keywords(entry, current_haystack):
                    continue
                if not self._passes_condition(entry, vars_map, unsafe_condition_ids):
                    condition_failed_ids.append(eid)
                    continue
                if entry.probability < 1.0 and roller.random() > entry.probability:
                    continue

                matched_by_id[eid] = entry
                newly_triggered_ids.add(eid)
                round_hits.append(entry)

            if not round_hits:
                break
            recursion_hits[rec_depth] = [e.entry_id for e in round_hits]

            # Build next recursion haystack strictly from entries without `prevent_recursion`
            next_texts = [e.content for e in round_hits if not e.prevent_recursion and e.content]
            current_haystack = "\n".join(next_texts)

        # Step 3: Budget selection by priority, then order by depth & insertion_order
        candidates = list(matched_by_id.values())
        candidates.sort(key=lambda e: (-e.priority, e.insertion_order, e.entry_id))
        selected = self._select_within_budget(candidates, token_budget)
        selected.sort(key=lambda e: (e.depth, e.insertion_order, e.entry_id))

        # Step 4: Update sticky & cooldown timers strictly for selected newly-triggered entries
        if sess_state is not None:
            for entry in selected:
                eid = entry.entry_id
                if eid in newly_triggered_ids:
                    if entry.sticky > 0:
                        sess_state.sticky_until[eid] = eff_turn + entry.sticky
                    if entry.cooldown > 0:
                        end_active = eff_turn + entry.sticky
                        sess_state.cooldown_until[eid] = end_active + entry.cooldown

        if diagnostics is not None:
            if sess_state is not None:
                diagnostics["scheduler"] = asdict(sess_state)
            diagnostics.update(
                {
                    "turn_index": eff_turn,
                    "recursion_hits": recursion_hits,
                    "sticky_carried_ids": sticky_carried_ids,
                    "cooldown_skipped_ids": cooldown_skipped_ids,
                    "delay_skipped_ids": delay_skipped_ids,
                    "condition_failed_ids": condition_failed_ids,
                    "unsafe_condition_ids": unsafe_condition_ids,
                }
            )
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
