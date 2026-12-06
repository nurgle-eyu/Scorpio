"""Natural multi-bubble conversational output pacing splitter (D-06)."""

from __future__ import annotations

import re

from companion_core.core.types import InteractionMode, OutputBubble

_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n{2,}")
# Split after Chinese/English sentence-ending punctuation when followed by next sentence
_SENTENCE_END_RE = re.compile(r"(?<=[。！？!?~～])\s*")


def _compute_delay_ms(bubble_index: int, content: str) -> int:
    if bubble_index == 0:
        return 0
    return min(900, max(250, len(content) * 28))


def _split_sentences(paragraph: str) -> list[str]:
    if _CODE_FENCE_RE.search(paragraph):
        return [paragraph]
    # Keep crisis helpline numbers or URLs intact
    if "http://" in paragraph or "https://" in paragraph or "400-" in paragraph:
        return [paragraph]
    raw_parts = [p.strip() for p in _SENTENCE_END_RE.split(paragraph) if p.strip()]
    if len(raw_parts) <= 1:
        return [paragraph]

    # Merge very short fragments (< 8 chars) with neighbor so bubbles feel natural
    merged: list[str] = []
    for part in raw_parts:
        if merged and len(part) < 8:
            merged[-1] = merged[-1] + part
        else:
            merged.append(part)
    return merged


def split_multi_bubbles(
    text: str,
    mode: InteractionMode,
    *,
    enabled: bool = True,
    max_bubbles: int = 4,
) -> list[OutputBubble]:
    """Split companion replies into natural chat bubbles in CHAT mode.

    In WRITING or RP mode, or when `enabled=False`, returns a single intact bubble.
    """
    cleaned = text.strip()
    if not cleaned:
        return [OutputBubble(bubble_index=0, content="", delay_ms=0)]

    if not enabled or mode != InteractionMode.CHAT:
        return [OutputBubble(bubble_index=0, content=cleaned, delay_ms=0)]

    if _CODE_FENCE_RE.search(cleaned):
        return [OutputBubble(bubble_index=0, content=cleaned, delay_ms=0)]

    paragraphs = [seg.strip() for seg in _PARAGRAPH_SPLIT_RE.split(cleaned) if seg.strip()]
    segments: list[str] = []
    if len(paragraphs) > 1:
        segments = paragraphs
    elif "\n" in cleaned:
        line_segs = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        segments = line_segs if len(line_segs) > 1 else [cleaned]
    elif len(cleaned) >= 36:
        segments = _split_sentences(cleaned)
    else:
        segments = [cleaned]

    # Cap total bubble count by merging trailing segments cleanly
    if len(segments) > max_bubbles:
        head = segments[: max_bubbles - 1]
        tail = " ".join(segments[max_bubbles - 1 :])
        segments = [*head, tail]

    return [
        OutputBubble(
            bubble_index=idx,
            content=seg,
            delay_ms=_compute_delay_ms(idx, seg),
        )
        for idx, seg in enumerate(segments)
    ]
