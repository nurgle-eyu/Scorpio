"""Recent-20-turn anti-repetition & AI-tone dynamic monitor (docs/01 section 6.2)."""

from __future__ import annotations

from collections import Counter, deque

from pydantic import BaseModel, Field

from companion_core.core.types import InteractionMode
from companion_core.eval.ai_tone import compute_repetition_rate, detect_ai_tone_turn
from companion_core.memory.anti_junk import text_similarity


class RepetitionAssessment(BaseModel):
    """Snapshot of repetition and cliché monitoring over recent assistant replies."""

    window_size: int
    sample_count: int
    repetition_rate: float = 0.0
    repeated_openings: list[str] = Field(default_factory=list)
    recent_ai_tone_violations: list[str] = Field(default_factory=list)
    flagged: bool = False
    diversity_hint: str | None = None


class AntiRepetitionMonitor:
    """Tracks the recent N (default 20) assistant turns and emits lightweight Segment 3 hints."""

    def __init__(
        self,
        *,
        window_size: int = 20,
        repetition_rate_threshold: float = 0.15,
        prefix_repeat_threshold: int = 3,
    ) -> None:
        self.window_size = max(5, window_size)
        self.repetition_rate_threshold = repetition_rate_threshold
        self.prefix_repeat_threshold = prefix_repeat_threshold
        self._history: dict[tuple[str, str], deque[tuple[str, str, InteractionMode]]] = {}

    def _bucket(
        self, companion_id: str, session_id: str
    ) -> deque[tuple[str, str, InteractionMode]]:
        key = (companion_id, session_id)
        dq = self._history.get(key)
        if dq is None:
            dq = deque(maxlen=self.window_size)
            self._history[key] = dq
        return dq

    def record_turn(
        self,
        companion_id: str,
        session_id: str,
        user_text: str,
        assistant_text: str,
        mode: InteractionMode = InteractionMode.CHAT,
    ) -> None:
        cleaned = assistant_text.strip()
        if not cleaned:
            return
        self._bucket(companion_id, session_id).append((user_text.strip(), cleaned, mode))

    def assess(self, companion_id: str, session_id: str) -> RepetitionAssessment:
        """Evaluate recent turns and generate a lightweight diversity hint if thresholds trip."""
        entries = list(self._bucket(companion_id, session_id))
        chat_entries = [(u, a) for u, a, m in entries if m == InteractionMode.CHAT]
        responses = [a for _, a in chat_entries]

        if len(responses) < 2:
            return RepetitionAssessment(
                window_size=self.window_size,
                sample_count=len(responses),
            )

        rep_rate = compute_repetition_rate(responses, window=min(5, len(responses)))

        # Detect overused opening prefixes across the full 20-turn window
        prefix_counts: Counter[str] = Counter()
        for resp in responses:
            prefix = resp[:6].strip()
            if len(prefix) >= 4:
                prefix_counts[prefix] += 1
        repeated_openings = [
            pref
            for pref, count in prefix_counts.most_common(3)
            if count >= self.prefix_repeat_threshold
        ]

        # Check consecutive high-similarity echo
        consecutive_repeat = False
        if len(responses) >= 2 and text_similarity(responses[-1], responses[-2]) >= 0.72:
            consecutive_repeat = True

        # Check recent AI-tone blacklist hits in the last 3 turns
        violations: list[str] = []
        for idx, (u_text, a_text) in enumerate(chat_entries[-3:], start=1):
            tone_res = detect_ai_tone_turn(
                a_text,
                user_text=u_text,
                mode=InteractionMode.CHAT,
                turn_index=idx,
            )
            for v in tone_res.violations:
                if v not in violations:
                    violations.append(v)

        flagged = bool(
            rep_rate >= self.repetition_rate_threshold
            or repeated_openings
            or consecutive_repeat
            or violations
        )

        hint_parts: list[str] = []
        if repeated_openings:
            joined = "、".join(f"「{p}」" for p in repeated_openings)
            hint_parts.append(
                f"近 {len(responses)} 轮高频重复开头 {joined}，本轮请换个更自然的起句方式。"
            )
        elif rep_rate >= self.repetition_rate_threshold or consecutive_repeat:
            hint_parts.append("近期回复句式偏重复，本轮请变换节奏与措辞，避免套话。")
        if violations:
            hint_parts.append(
                f"注意避开 AI 味表达（检测到: {', '.join(violations)}），保持简短口语。"
            )

        return RepetitionAssessment(
            window_size=self.window_size,
            sample_count=len(responses),
            repetition_rate=rep_rate,
            repeated_openings=repeated_openings,
            recent_ai_tone_violations=violations,
            flagged=flagged,
            diversity_hint=" ".join(hint_parts) if hint_parts else None,
        )
