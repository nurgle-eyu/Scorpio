"""Dual-view CCv2/CCv3 regex script pipeline with ReDoS protection and HTML sanitization.

Separates:
  - `raw_content`: stored in DB (`raw_messages`, `conversation_nodes`) and fed to the LLM
  - `display_content`: rendered for frontend display (pure HTML/CSS status bars + quick actions)
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from companion_core.core.types import InteractionMode
from companion_core.memory.bundle import SoulBundleManager

MAX_REGEX_SCRIPTS = 64
MAX_PATTERN_LENGTH = 500
MAX_REPLACE_LENGTH = 8192
MAX_INPUT_LENGTH = 65536
MAX_OUTPUT_LENGTH = 65536

_SLASH_REGEX_RE = re.compile(r"^/(.+)/([gimsuy]*)$", re.DOTALL)

# Static ReDoS detectors: nested quantifiers, quantified backrefs & overlapping groups
_NESTED_QUANTIFIER_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Group containing quantifier followed by outer quantifier: (a+)+, ([a-z]*)*, (.+?){2,}
    re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*?]|\{\d*,?\d*\})"),
    # Nested group with inner quantified brace: (a{1,5})+
    re.compile(r"\((?:[^()\\]|\\.)*\{\d+,\d*\}(?:[^()\\]|\\.)*\)\s*(?:[+*?]|\{\d*,?\d*\})"),
    # Repeated adjacent wildcards like .*.* or .+.+
    re.compile(r"(?:\.\*|\.\+)\s*(?:\.\*|\.\+)"),
    # Adjacent unbounded quantifiers on same token e.g. a++ or a**
    re.compile(r"[+*]\s*[+*]"),
    # Quantified alternation with overlapping single-char or prefix branches e.g. (a|aa)+, (a|a)+
    re.compile(
        r"\((?:\?:)?([A-Za-z0-9_.\[\]-]+)\|\1[A-Za-z0-9_.\[\]-]*\)\s*(?:[+*]|\{\d+,\d*\})"
    ),
    # Backreference followed by quantifier e.g. (\1)+
    re.compile(r"\\[1-9]\s*(?:[+*]|\{\d+,\d*\})"),
    # Variable-length lookbehind (?<=...+) or (?<!...*)
    re.compile(r"\(\?<[=!][^)]*[+*][^)]*\)"),
)

_PLACEMENT_MAP: dict[Any, str] = {
    1: "user_input",
    "1": "user_input",
    "user_input": "user_input",
    "user": "user_input",
    2: "ai_output",
    "2": "ai_output",
    "ai_output": "ai_output",
    "assistant": "ai_output",
    3: "slash_command",
    "3": "slash_command",
    "slash_command": "slash_command",
    5: "world_info",
    "5": "world_info",
    "world_info": "world_info",
    6: "reasoning",
    "6": "reasoning",
    "reasoning": "reasoning",
}

_JS_BACKREF_RE = re.compile(r"\$(\$|&|\d{1,2})")
_HTML_TAG_DETECT_RE = re.compile(r"<[a-zA-Z!/][^>]*>")

# Strict HTML/CSS whitelist for server-side defense-in-depth (paired with frontend DOMPurify)
_ALLOWED_HTML_TAGS: frozenset[str] = frozenset(
    {
        "div",
        "section",
        "article",
        "header",
        "footer",
        "aside",
        "details",
        "summary",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "span",
        "p",
        "strong",
        "b",
        "em",
        "i",
        "u",
        "s",
        "del",
        "mark",
        "small",
        "sub",
        "sup",
        "br",
        "hr",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "code",
        "pre",
        "blockquote",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "button",
        "progress",
        "meter",
    }
)
_VOID_HTML_TAGS: frozenset[str] = frozenset({"br", "hr"})
_DROP_CONTENT_TAGS: frozenset[str] = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "applet",
        "svg",
        "math",
        "noscript",
        "template",
        "textarea",
        "title",
        "head",
        "link",
        "meta",
        "base",
        "form",
        "input",
        "select",
        "option",
        "audio",
        "video",
        "source",
        "img",
        "picture",
    }
)
_ALLOWED_ATTRS: frozenset[str] = frozenset(
    {
        "class",
        "style",
        "title",
        "role",
        "open",
        "colspan",
        "rowspan",
        "value",
        "max",
        "min",
        "type",
        "data-quick-action",
        "data-prompt",
        "data-label",
        "data-action",
        "data-status",
        "data-key",
        "data-value",
        "aria-label",
        "aria-expanded",
        "aria-hidden",
    }
)
_ALLOWED_CSS_PROPS: frozenset[str] = frozenset(
    {
        "display",
        "flex",
        "flex-direction",
        "flex-wrap",
        "align-items",
        "justify-content",
        "gap",
        "row-gap",
        "column-gap",
        "grid-template-columns",
        "grid-column",
        "width",
        "min-width",
        "max-width",
        "height",
        "min-height",
        "max-height",
        "margin",
        "margin-top",
        "margin-right",
        "margin-bottom",
        "margin-left",
        "padding",
        "padding-top",
        "padding-right",
        "padding-bottom",
        "padding-left",
        "color",
        "background",
        "background-color",
        "border",
        "border-top",
        "border-right",
        "border-bottom",
        "border-left",
        "border-color",
        "border-radius",
        "box-shadow",
        "opacity",
        "font-size",
        "font-weight",
        "font-style",
        "font-family",
        "line-height",
        "letter-spacing",
        "text-align",
        "text-decoration",
        "text-transform",
        "white-space",
        "overflow",
        "overflow-x",
        "overflow-y",
        "text-overflow",
        "vertical-align",
        "border-collapse",
        "list-style",
        "cursor",
    }
)
_UNSAFE_CSS_VALUE_RE = re.compile(
    r"(?:url\s*\(|@import|expression\s*\(|javascript\s*:|vbscript\s*:|data\s*:|behavior\s*:|-moz-binding|\\|</)",
    re.IGNORECASE,
)
_UNSAFE_ATTR_VALUE_RE = re.compile(
    r"(?:javascript\s*:|vbscript\s*:|data\s*:\s*text/html)",
    re.IGNORECASE,
)


class RegexSafetyError(ValueError):
    """Raised when a regex script violates ReDoS or structural safety bounds."""


class RegexScript(BaseModel):
    """Normalized CCv2/CCv3/SillyTavern `extensions.regex_scripts` entry."""

    script_id: str
    name: str = ""
    find_regex: str
    replace_string: str = ""
    trim_strings: list[str] = Field(default_factory=list)
    placement: list[str] = Field(default_factory=lambda: ["ai_output"])
    disabled: bool = False
    markdown_only: bool = True
    prompt_only: bool = False
    run_on_edit: bool = True
    min_depth: int | None = None
    max_depth: int | None = None


class DualViewResult(BaseModel):
    """Result of applying dual-view regex scripts to a message."""

    raw_content: str
    display_content: str
    applied_script_ids: list[str] = Field(default_factory=list)
    skipped_unsafe_ids: list[str] = Field(default_factory=list)
    quick_actions: list[dict[str, str]] = Field(default_factory=list)
    has_rich_html: bool = False


def _strip_slash_delimiters(pattern: str) -> tuple[str, int, bool]:
    """Parse `/pattern/flags` or raw pattern into `(raw_pattern, re_flags, global_flag)`."""
    stripped = pattern.strip()
    m = _SLASH_REGEX_RE.match(stripped)
    if m:
        raw_pat = m.group(1)
        flag_str = m.group(2)
        flags = 0
        if "i" in flag_str:
            flags |= re.IGNORECASE
        if "m" in flag_str:
            flags |= re.MULTILINE
        if "s" in flag_str:
            flags |= re.DOTALL
        is_global = "g" in flag_str or True  # default global in ST unless explicitly single
        return raw_pat, flags, is_global
    return stripped, re.DOTALL, True


def is_safe_regex_pattern(pattern: str) -> tuple[bool, str | None]:
    """Check whether a regex pattern is safe from common ReDoS constructs."""
    if not pattern or not pattern.strip():
        return False, "Empty regex pattern."
    raw_pat, _, _ = _strip_slash_delimiters(pattern)
    if not raw_pat:
        return False, "Empty regex body."
    if len(raw_pat) > MAX_PATTERN_LENGTH:
        return False, f"Regex pattern exceeds {MAX_PATTERN_LENGTH} character safety cap."
    if raw_pat.count("(") > 20 or raw_pat.count("{") > 12:
        return False, "Regex pattern complexity exceeds safety cap."

    # Check bounded quantifier upper limits like {1,100000}
    for brace in re.finditer(r"\{(\d+)(?:,(\d*))?\}", raw_pat):
        low = int(brace.group(1))
        high = int(brace.group(2)) if brace.group(2) else low
        if low > 200 or high > 200:
            return False, "Regex quantifier range exceeds safety cap (200)."

    for bad_re in _NESTED_QUANTIFIER_PATTERNS:
        if bad_re.search(raw_pat):
            return False, "Potential ReDoS construct detected (nested or ambiguous quantifier)."

    # Track nested group quantifiers manually across balanced parentheses
    depth_has_quantifier: list[bool] = []
    escaped = False
    in_charclass = False
    i = 0
    while i < len(raw_pat):
        ch = raw_pat[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == "[" and not in_charclass:
            in_charclass = True
            i += 1
            continue
        if ch == "]" and in_charclass:
            in_charclass = False
            i += 1
            continue
        if not in_charclass:
            if ch == "(":
                depth_has_quantifier.append(False)
            elif ch == ")":
                had_inner_q = depth_has_quantifier.pop() if depth_has_quantifier else False
                next_ch = raw_pat[i + 1] if i + 1 < len(raw_pat) else ""
                if had_inner_q and next_ch in ("+", "*", "{"):
                    return False, "Nested quantified group rejected for ReDoS protection."
                if had_inner_q and depth_has_quantifier:
                    depth_has_quantifier[-1] = True
            elif ch in ("+", "*", "{") and depth_has_quantifier:
                depth_has_quantifier[-1] = True
        i += 1

    try:
        re.compile(raw_pat)
    except re.error as exc:
        return False, f"Invalid regex syntax: {exc}"
    return True, None


def _sanitize_style(style_str: str) -> str:
    """Keep strictly safe pure-CSS declarations (no url(), @import, expression(), external refs)."""
    if not style_str or _UNSAFE_CSS_VALUE_RE.search(style_str):
        # Filter declaration by declaration so one bad rule doesn't leak
        pass
    safe_decls: list[str] = []
    for part in style_str.split(";"):
        if ":" not in part:
            continue
        prop_raw, val_raw = part.split(":", 1)
        prop = prop_raw.strip().lower()
        val = val_raw.strip()
        if prop not in _ALLOWED_CSS_PROPS:
            continue
        if not val or len(val) > 120:
            continue
        if _UNSAFE_CSS_VALUE_RE.search(val):
            continue
        safe_decls.append(f"{prop}: {val}")
    return "; ".join(safe_decls)


class _StrictHTMLSanitizer(HTMLParser):
    """Strict allowlist HTML/CSS sanitizer blocking scripts, event handlers, and external loads."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._drop_depth: int = 0
        self._open_stack: list[str] = []
        self.quick_actions: list[dict[str, str]] = []
        self._current_button: dict[str, str] | None = None
        self._current_button_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if t in _DROP_CONTENT_TAGS:
                self._drop_depth += 1
            return
        if t in _DROP_CONTENT_TAGS:
            self._drop_depth = 1
            return
        if t not in _ALLOWED_HTML_TAGS:
            return

        clean_attrs: list[str] = []
        attr_map: dict[str, str] = {}
        for raw_name, raw_val in attrs:
            name = raw_name.lower().strip()
            if name.startswith("on") or name not in _ALLOWED_ATTRS:
                continue
            val = "" if raw_val is None else str(raw_val)
            if _UNSAFE_ATTR_VALUE_RE.search(val):
                continue
            if name == "style":
                val = _sanitize_style(val)
                if not val:
                    continue
            elif name == "type":
                if t == "button":
                    val = "button"
                else:
                    continue
            attr_map[name] = val
            escaped_val = html.escape(val, quote=True)
            clean_attrs.append(f'{name}="{escaped_val}"')

        if t == "button":
            if "type" not in attr_map:
                clean_attrs.append('type="button"')
            prompt = attr_map.get("data-quick-action") or attr_map.get("data-prompt") or ""
            if prompt:
                self._current_button = {
                    "prompt": prompt,
                    "label": attr_map.get("data-label", ""),
                }
                self._current_button_text = []

        attr_str = (" " + " ".join(clean_attrs)) if clean_attrs else ""
        self.parts.append(f"<{t}{attr_str}>")
        if t not in _VOID_HTML_TAGS:
            self._open_stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if t in _DROP_CONTENT_TAGS:
                self._drop_depth -= 1
            return
        if t not in _ALLOWED_HTML_TAGS or t in _VOID_HTML_TAGS:
            return
        if t == "button" and self._current_button is not None:
            label = (
                self._current_button.get("label")
                or "".join(self._current_button_text).strip()
                or self._current_button["prompt"]
            )
            self.quick_actions.append({"label": label, "prompt": self._current_button["prompt"]})
            self._current_button = None
            self._current_button_text = []
        if t in self._open_stack:
            while self._open_stack:
                top = self._open_stack.pop()
                self.parts.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str) -> None:
        if self._drop_depth > 0:
            return
        if self._current_button is not None:
            self._current_button_text.append(data)
        self.parts.append(html.escape(data, quote=False))

    def handle_comment(self, data: str) -> None:
        # Strip HTML comments to avoid parser differential attacks
        return

    def get_html(self) -> str:
        while self._open_stack:
            top = self._open_stack.pop()
            self.parts.append(f"</{top}>")
        return "".join(self.parts)


def sanitize_display_html(raw_html: str) -> tuple[str, list[dict[str, str]]]:
    """Sanitize HTML/CSS status bar markup and extract declarative quick-action buttons."""
    parser = _StrictHTMLSanitizer()
    parser.feed(raw_html)
    parser.close()
    return parser.get_html(), parser.quick_actions


def parse_regex_scripts(
    raw_scripts: Any,
    *,
    strict: bool = False,
) -> tuple[list[RegexScript], list[str]]:
    """Parse CCv2/CCv3 `extensions.regex_scripts` payload with ReDoS & bounds validation."""
    if not raw_scripts:
        return [], []
    if isinstance(raw_scripts, dict):
        items = list(raw_scripts.values())
    elif isinstance(raw_scripts, list):
        items = raw_scripts
    else:
        if strict:
            raise RegexSafetyError("regex_scripts must be a JSON list or object.")
        return [], ["Invalid regex_scripts container ignored."]

    if len(items) > MAX_REGEX_SCRIPTS:
        if strict:
            raise RegexSafetyError(
                f"regex_scripts count {len(items)} exceeds limit {MAX_REGEX_SCRIPTS}."
            )
        items = items[:MAX_REGEX_SCRIPTS]

    parsed: list[RegexScript] = []
    warnings: list[str] = []

    for idx, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        script_id = str(
            raw.get("script_id") or raw.get("id") or f"regex_{idx}"
        ).strip() or f"regex_{idx}"
        name = str(raw.get("name") or raw.get("scriptName") or script_id).strip()
        find_regex = str(raw.get("find_regex") or raw.get("findRegex") or "").strip()
        replace_string = str(
            raw.get("replace_string")
            if "replace_string" in raw
            else raw.get("replaceString", "")
        )
        if len(replace_string) > MAX_REPLACE_LENGTH:
            msg = f"Regex script '{script_id}' replaceString exceeds length limit."
            if strict:
                raise RegexSafetyError(msg)
            warnings.append(msg)
            continue

        safe, reason = is_safe_regex_pattern(find_regex)
        if not safe:
            msg = f"Regex script '{script_id}' rejected: {reason}"
            if strict:
                raise RegexSafetyError(msg)
            warnings.append(msg)
            continue

        raw_placement = raw.get("placement")
        placements: list[str] = []
        if isinstance(raw_placement, list):
            for p in raw_placement:
                mapped = _PLACEMENT_MAP.get(p)
                if mapped and mapped not in placements:
                    placements.append(mapped)
        elif raw_placement in _PLACEMENT_MAP:
            placements.append(_PLACEMENT_MAP[raw_placement])
        if not placements:
            placements = ["ai_output"]

        trim_raw = raw.get("trim_strings") if "trim_strings" in raw else raw.get("trimStrings")
        trim_strings = (
            [str(s) for s in trim_raw if isinstance(s, str) and s]
            if isinstance(trim_raw, list)
            else []
        )

        prompt_only = bool(raw.get("prompt_only", raw.get("promptOnly", False)))
        markdown_only = bool(
            raw.get("markdown_only", raw.get("markdownOnly", not prompt_only))
        )
        min_depth = raw.get("min_depth", raw.get("minDepth"))
        max_depth = raw.get("max_depth", raw.get("maxDepth"))

        parsed.append(
            RegexScript(
                script_id=script_id,
                name=name,
                find_regex=find_regex,
                replace_string=replace_string,
                trim_strings=trim_strings,
                placement=placements,
                disabled=bool(raw.get("disabled", False)),
                markdown_only=markdown_only,
                prompt_only=prompt_only,
                run_on_edit=bool(raw.get("run_on_edit", raw.get("runOnEdit", True))),
                min_depth=int(min_depth) if isinstance(min_depth, int) else None,
                max_depth=int(max_depth) if isinstance(max_depth, int) else None,
            )
        )
    return parsed, warnings


def _render_js_replacement(template: str, match: re.Match[str], trim_strings: Sequence[str]) -> str:
    """Apply SillyTavern `{{match}}` and JS `$1`..`$9` / `$&` substitution safely."""
    matched_text = match.group(0)
    for ts in trim_strings:
        if ts:
            matched_text = matched_text.replace(ts, "")

    rendered = template.replace("{{match}}", matched_text)

    def _sub_backref(bm: re.Match[str]) -> str:
        token = bm.group(1)
        if token == "$":
            return "$"
        if token == "&":
            return matched_text
        idx = int(token)
        if idx == 0:
            return matched_text
        if match.lastindex is not None and idx <= match.lastindex:
            grp = match.group(idx) or ""
            for ts in trim_strings:
                if ts:
                    grp = grp.replace(ts, "")
            return grp
        return ""

    return _JS_BACKREF_RE.sub(_sub_backref, rendered)


def apply_regex_scripts(
    text: str,
    scripts: Sequence[RegexScript],
    *,
    placement: Literal["user_input", "ai_output", "world_info", "reasoning"] = "ai_output",
    view: Literal["display", "prompt"] = "display",
    depth: int = 0,
    is_edit: bool = False,
) -> tuple[str, list[str], list[str]]:
    """Execute validated regex scripts safely with output length caps."""
    if not text or not scripts:
        return text, [], []
    if len(text) > MAX_INPUT_LENGTH:
        text = text[:MAX_INPUT_LENGTH]

    current = text
    applied: list[str] = []
    skipped_unsafe: list[str] = []

    for script in scripts:
        if script.disabled:
            continue
        if placement not in script.placement:
            continue
        if is_edit and not script.run_on_edit:
            continue
        if view == "display" and script.prompt_only and not script.markdown_only:
            continue
        if view == "prompt" and script.markdown_only and not script.prompt_only:
            continue
        if script.min_depth is not None and depth < script.min_depth:
            continue
        if script.max_depth is not None and depth > script.max_depth:
            continue

        safe, _ = is_safe_regex_pattern(script.find_regex)
        if not safe:
            skipped_unsafe.append(script.script_id)
            continue

        raw_pat, flags, _ = _strip_slash_delimiters(script.find_regex)
        try:
            compiled = re.compile(raw_pat, flags)
        except re.error:
            skipped_unsafe.append(script.script_id)
            continue

        def _repl(m: re.Match[str], sc: RegexScript = script) -> str:
            return _render_js_replacement(sc.replace_string, m, sc.trim_strings)

        candidate = compiled.sub(_repl, current)
        if len(candidate) > MAX_OUTPUT_LENGTH:
            skipped_unsafe.append(script.script_id)
            continue
        if candidate != current:
            current = candidate
            applied.append(script.script_id)

    return current, applied, skipped_unsafe


class RegexPipeline:
    """Manages companion regex scripts and produces safe `raw_content` / `display_content` views."""

    def __init__(self, bundle_manager: SoulBundleManager) -> None:
        self.bundle = bundle_manager

    def load_scripts(self, companion_id: str) -> list[RegexScript]:
        """Load scripts from `regex_scripts.json`, falling back to `character.json` extensions."""
        scripts_path = self.bundle.resolve_companion_file(companion_id, "regex_scripts.json")
        if scripts_path.is_file():
            try:
                raw = json.loads(scripts_path.read_text(encoding="utf-8"))
                raw_list = raw.get("scripts") if isinstance(raw, dict) else raw
                parsed, _ = parse_regex_scripts(raw_list, strict=False)
                return parsed
            except Exception:
                return []

        char_path = self.bundle.resolve_companion_file(companion_id, "character.json")
        if char_path.is_file():
            try:
                raw_char = json.loads(char_path.read_text(encoding="utf-8"))
                data = raw_char.get("data") if isinstance(raw_char, dict) else None
                ext = data.get("extensions") if isinstance(data, dict) else None
                if isinstance(ext, dict) and ext.get("regex_scripts"):
                    parsed, _ = parse_regex_scripts(ext["regex_scripts"], strict=False)
                    return parsed
            except Exception:
                return []
        return []

    def save_scripts(self, companion_id: str, scripts: Sequence[RegexScript]) -> Path:
        if len(scripts) > MAX_REGEX_SCRIPTS:
            raise RegexSafetyError(
                f"Regex scripts count {len(scripts)} exceeds limit {MAX_REGEX_SCRIPTS}."
            )
        for s in scripts:
            safe, reason = is_safe_regex_pattern(s.find_regex)
            if not safe:
                raise RegexSafetyError(f"Unsafe regex in '{s.script_id}': {reason}")
        payload = {"scripts": [s.model_dump() for s in scripts]}
        return self.bundle.write_text(
            companion_id,
            "regex_scripts.json",
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )

    def render_dual_view(
        self,
        companion_id: str,
        raw_content: str,
        *,
        mode: InteractionMode = InteractionMode.RP,
        placement: Literal["user_input", "ai_output", "world_info", "reasoning"] = "ai_output",
        depth: int = 0,
        is_edit: bool = False,
        extra_scripts: Sequence[RegexScript] = (),
    ) -> DualViewResult:
        """Produce `raw_content` (unchanged for DB/LLM) and safe `display_content` (for UI)."""
        # Only RP mode applies ST regex HTML status-bar cards; CHAT & WRITING stay clean
        if mode != InteractionMode.RP:
            return DualViewResult(
                raw_content=raw_content,
                display_content=raw_content,
            )

        scripts = [*self.load_scripts(companion_id), *extra_scripts]
        transformed, applied, skipped = apply_regex_scripts(
            raw_content,
            scripts,
            placement=placement,
            view="display",
            depth=depth,
            is_edit=is_edit,
        )

        # Strip <mvu_update>...</mvu_update> tags from display view if present
        transformed = re.sub(
            r"<mvu_update\b[^>]*>[\s\S]*?</mvu_update>",
            "",
            transformed,
            flags=re.IGNORECASE,
        ).strip()

        has_html = bool(_HTML_TAG_DETECT_RE.search(transformed))
        quick_actions: list[dict[str, str]] = []
        if has_html:
            sanitized, quick_actions = sanitize_display_html(transformed)
            display_content = sanitized.strip()
        else:
            display_content = transformed

        return DualViewResult(
            raw_content=raw_content,
            display_content=display_content,
            applied_script_ids=applied,
            skipped_unsafe_ids=skipped,
            quick_actions=quick_actions,
            has_rich_html=has_html,
        )
