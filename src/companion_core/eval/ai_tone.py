"""AI-tone blacklist detector and sliding-window repetition rate analyzer."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from companion_core.core.types import InteractionMode
from companion_core.memory.anti_junk import text_similarity

_NUMBERED_LIST_RE = re.compile(
    r"(?:^|\n)\s*(?:1[.、)）]|第一[，、：:])[\s\S]*?(?:\n\s*(?:2[.、)）]|第二[，、：:])|其次)"
)
_THREE_POINT_WORDS_RE = re.compile(r"(?:首先[\s\S]{1,80}其次|第一点[\s\S]{1,80}第二点)")
_UNSOLICITED_ADVICE_RE = re.compile(
    r"(?:建议你|你应该|不妨试试|可以尝试以下|总而言之|综上所述|归根结底|给你几点建议)"
)
_USER_ASKED_ADVICE_RE = re.compile(
    r"(?:怎么办|给点建议|有什么建议|帮我想想|怎么选|帮我列|请分析)"
)
_ASTERISK_ACTION_RE = re.compile(r"\*[^*\n]{1,40}\*")
_PAREN_STAGE_RE = re.compile(
    r"[（(][^）)\n]{0,16}(?:叹气|微笑|轻笑|笑|揉|抱|拍|递|点头|摇头|愣|眨眼|看着你|轻声|低头|起身|摸了摸)[^）)\n]{0,16}[）)]"
)
_CUSTOMER_SERVICE_RE = re.compile(
    r"(?:很高兴为您服务|如果有任何需要|随时告诉我|希望这能帮到你|祝您生活愉快|作为(?:一个)?AI|作为(?:一个)?人工智能|感谢您的反馈)"
)


class AIToneTurnResult(BaseModel):
    """Per-turn AI-tone blacklist inspection result."""

    turn_index: int
    flagged: bool
    violations: list[str] = Field(default_factory=list)


class AIToneSuiteMetrics(BaseModel):
    """Aggregated AI-tone blacklist and repetition metrics across turns."""

    total_chat_turns: int = 0
    flagged_turns: int = 0
    flagged_rate: float = 0.0
    repetition_rate: float = 0.0
    category_counts: dict[str, int] = Field(default_factory=dict)
    turn_results: list[AIToneTurnResult] = Field(default_factory=list)


def detect_ai_tone_turn(
    assistant_text: str,
    *,
    user_text: str = "",
    mode: InteractionMode = InteractionMode.CHAT,
    turn_index: int = 0,
) -> AIToneTurnResult:
    """Detect AI-tone blacklist patterns for a single assistant response.

    Note: Action brackets and narrative prose are permitted in RP and WRITING modes,
    so mode-specific prose checks only trigger in CHAT mode (docs/01 section 6.2).
    """
    text = assistant_text.strip()
    violations: list[str] = []
    if not text:
        return AIToneTurnResult(turn_index=turn_index, flagged=False, violations=[])

    if _CUSTOMER_SERVICE_RE.search(text):
        violations.append("customer_service_cliche")

    if mode == InteractionMode.CHAT:
        if _NUMBERED_LIST_RE.search(text) or _THREE_POINT_WORDS_RE.search(text):
            violations.append("three_point_summary")
        if _UNSOLICITED_ADVICE_RE.search(text) and not _USER_ASKED_ADVICE_RE.search(user_text):
            violations.append("unsolicited_advice")
        if _ASTERISK_ACTION_RE.search(text) or _PAREN_STAGE_RE.search(text):
            violations.append("action_brackets_overflow")

    return AIToneTurnResult(
        turn_index=turn_index,
        flagged=bool(violations),
        violations=violations,
    )


def compute_repetition_rate(responses: Sequence[str], *, window: int = 5) -> float:
    """Compute fraction of turns repeating openings or sentences from the prior `window` turns."""
    cleaned = [r.strip() for r in responses if r.strip()]
    if len(cleaned) <= 1:
        return 0.0

    repeated = 0
    for idx in range(1, len(cleaned)):
        cur = cleaned[idx]
        cur_prefix = cur[:8]
        recent = cleaned[max(0, idx - window) : idx]
        is_rep = False
        for prev in recent:
            if len(cur_prefix) >= 6 and prev.startswith(cur_prefix):
                is_rep = True
                break
            if text_similarity(cur, prev) >= 0.72:
                is_rep = True
                break
        if is_rep:
            repeated += 1
    return round(repeated / (len(cleaned) - 1), 4)


def evaluate_ai_tone_transcript(
    turns: Sequence[tuple[str, str, InteractionMode]],
    *,
    repetition_window: int = 5,
) -> AIToneSuiteMetrics:
    """Evaluate a list of `(user_text, assistant_text, mode)` turns."""
    results: list[AIToneTurnResult] = []
    category_counts: dict[str, int] = {}
    chat_responses: list[str] = []

    for idx, (u_text, a_text, mode) in enumerate(turns, start=1):
        res = detect_ai_tone_turn(a_text, user_text=u_text, mode=mode, turn_index=idx)
        if mode == InteractionMode.CHAT:
            results.append(res)
            chat_responses.append(a_text)
            for v in res.violations:
                category_counts[v] = category_counts.get(v, 0) + 1

    total = len(results)
    flagged = sum(1 for r in results if r.flagged)
    return AIToneSuiteMetrics(
        total_chat_turns=total,
        flagged_turns=flagged,
        flagged_rate=round(flagged / total, 4) if total > 0 else 0.0,
        repetition_rate=compute_repetition_rate(chat_responses, window=repetition_window),
        category_counts=category_counts,
        turn_results=results,
    )
