"""Anti-Junk Ingest Gate: zero-LLM-cost filtering for fillers, echoes, and duplicates."""

from __future__ import annotations

import re
from collections.abc import Sequence
from difflib import SequenceMatcher

from pydantic import BaseModel

from companion_core.config import AntiJunkConfig
from companion_core.core.types import MemoryItemRecord


class AntiJunkDecision(BaseModel):
    """Result of evaluating a turn or candidate memory against Anti-Junk rules."""

    allowed: bool
    reason: str
    matched_memory_id: str | None = None
    similarity: float = 0.0


def _normalize_text(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text.lower(), flags=re.UNICODE)


def text_similarity(a: str, b: str) -> float:
    """Compute normalized character similarity in [0.0, 1.0]."""
    na = _normalize_text(a)
    nb = _normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


class AntiJunkGate:
    """Configurable ingest gate that blocks pure fillers, assistant echoes, and duplicates."""

    def __init__(self, config: AntiJunkConfig | None = None) -> None:
        self.config = config or AntiJunkConfig()
        self._compiled_fillers = [
            re.compile(pattern, re.IGNORECASE) for pattern in self.config.filler_patterns
        ]

    def _has_preserve_keyword(self, text: str) -> bool:
        return any(kw in text for kw in self.config.preserve_keywords)

    def evaluate_turn(
        self,
        user_content: str,
        *,
        previous_assistant_content: str | None = None,
    ) -> AntiJunkDecision:
        """Decide whether a user turn contains signal worth invoking memory extraction."""
        if not self.config.enabled:
            return AntiJunkDecision(allowed=True, reason="anti_junk_disabled")

        stripped = user_content.strip()
        if not stripped:
            return AntiJunkDecision(allowed=False, reason="empty_message")

        if previous_assistant_content:
            echo_sim = text_similarity(stripped, previous_assistant_content)
            if echo_sim >= self.config.echo_similarity_threshold:
                return AntiJunkDecision(
                    allowed=False,
                    reason="assistant_echo",
                    similarity=echo_sim,
                )

        if self._has_preserve_keyword(stripped):
            return AntiJunkDecision(allowed=True, reason="preserve_keyword_matched")

        for pattern in self._compiled_fillers:
            if pattern.match(stripped):
                return AntiJunkDecision(allowed=False, reason="pure_filler_pattern")

        # Handle coalesced multi-line burst messages where every single line is a pure filler
        lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
        if len(lines) > 1 and all(
            any(p.match(ln) for p in self._compiled_fillers) for ln in lines
        ):
            return AntiJunkDecision(allowed=False, reason="pure_filler_pattern")

        normalized = _normalize_text(stripped)
        if len(normalized) < self.config.min_meaningful_chars:
            return AntiJunkDecision(allowed=False, reason="too_short_low_information")

        return AntiJunkDecision(allowed=True, reason="passed")

    def evaluate_candidate(
        self,
        candidate_content: str,
        existing_active: Sequence[MemoryItemRecord],
        *,
        previous_assistant_content: str | None = None,
    ) -> AntiJunkDecision:
        """Evaluate a proposed candidate memory against fillers, echoes, and active duplicates."""
        if not self.config.enabled:
            return AntiJunkDecision(allowed=True, reason="anti_junk_disabled")

        stripped = candidate_content.strip()
        if not stripped:
            return AntiJunkDecision(allowed=False, reason="empty_candidate")

        if not self._has_preserve_keyword(stripped):
            for pattern in self._compiled_fillers:
                if pattern.match(stripped):
                    return AntiJunkDecision(allowed=False, reason="pure_filler_candidate")

        if previous_assistant_content:
            echo_sim = text_similarity(stripped, previous_assistant_content)
            if echo_sim >= self.config.echo_similarity_threshold:
                return AntiJunkDecision(
                    allowed=False,
                    reason="assistant_echo_candidate",
                    similarity=echo_sim,
                )

        best_sim = 0.0
        best_id: str | None = None
        for item in existing_active:
            sim = text_similarity(stripped, item.content)
            if sim > best_sim:
                best_sim = sim
                best_id = item.id

        if best_sim >= self.config.duplicate_similarity_threshold:
            return AntiJunkDecision(
                allowed=False,
                reason="duplicate_memory",
                matched_memory_id=best_id,
                similarity=best_sim,
            )

        return AntiJunkDecision(allowed=True, reason="passed", similarity=best_sim)
