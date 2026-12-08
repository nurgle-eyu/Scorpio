"""Strict strip-only CoT (<thinking> / <cot>) cleaner.

Per docs/04_v03_super_fusion_plan.md:
  - <thinking> and <cot> tags are strictly stripped and discarded.
  - Never persisted as `cot_content`, never stored in raw_messages, conversation_nodes, or memory.
"""

from __future__ import annotations

import re

# Non-greedy paired blocks for <thinking>, <cot>, <thought> (case-insensitive, multiline)
_PAIRED_COT_RE = re.compile(
    r"<\s*(thinking|cot|thought)\b[^>]*>[\s\S]*?<\s*/\s*\1\s*>",
    re.IGNORECASE,
)

# Unclosed trailing opening tag (e.g. truncated by max_tokens) -> strip from opening tag to end
_UNCLOSED_COT_RE = re.compile(
    r"<\s*(thinking|cot|thought)\b[^>]*>[\s\S]*$",
    re.IGNORECASE,
)

# Stray closing tags left behind by malformed model output
_STRAY_CLOSING_COT_RE = re.compile(
    r"<\s*/\s*(thinking|cot|thought)\s*>",
    re.IGNORECASE,
)

_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def strip_cot_tags(text: str) -> tuple[str, bool]:
    """Remove all <thinking>/<cot>/<thought> blocks without storing CoT content.

    Returns:
        (cleaned_text, was_stripped)
    """
    if not text:
        return text, False

    original = text
    cleaned = _PAIRED_COT_RE.sub("", text)
    cleaned = _UNCLOSED_COT_RE.sub("", cleaned)
    cleaned = _STRAY_CLOSING_COT_RE.sub("", cleaned)

    if cleaned == original:
        return original, False

    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned).strip()
    return cleaned, True
