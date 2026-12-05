"""Memory lifecycle helpers: relative-date normalization, 3-level decay, conflicts, extraction."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.core.protocols import ModelRouter
from companion_core.core.types import (
    CandidateMemoryInput,
    ChatMessage,
    MemoryItemRecord,
)
from companion_core.memory.anti_junk import text_similarity

logger = logging.getLogger(__name__)

_WEEKDAY_MAP: dict[str, int] = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

_RELATIVE_WEEKDAY_RE = re.compile(r"(上周|这周|本周|下周)(?:星期|周|礼拜)?([一二三四五六日天])")
_RELATIVE_DAY_OFFSETS: tuple[tuple[str, int], ...] = (
    ("大前天", -3),
    ("前天", -2),
    ("昨天", -1),
    ("昨日", -1),
    ("今天", 0),
    ("今日", 0),
    ("明天", 1),
    ("明日", 1),
    ("大后天", 3),
    ("后天", 2),
)
_RELATIVE_WEEK_RE = re.compile(r"(上周|这周|本周|下周)(?![一二三四五六日天])")
_EXPIRED_RELATIVE_CHECK_RE = re.compile(
    r"(?<!\d)(?:大前天|前天|昨天|昨日|今天|今日|明天|明日|后天|大后天|上周|这周|本周|下周)(?![\d（(])"
)

_NEGATION_MARKERS = (
    "不再",
    "不是",
    "不喝",
    "不吃",
    "讨厌",
    "过敏",
    "不耐受",
    "戒掉",
    "别再",
    "只喝",
    "改喝",
    "改成",
)
_POSITIVE_MARKERS = ("喜欢", "最爱", "爱喝", "爱吃", "偏好", "习惯")


def normalize_relative_dates(text: str, reference: datetime) -> tuple[str, int]:
    """Rewrite Chinese relative date expressions into explicit ISO dates (YYYY-MM-DD)."""
    replacements = 0
    result = text

    # 1. Resolve weekday expressions like 上周五 / 这周三 / 下周二 first
    def _replace_weekday(match: re.Match[str]) -> str:
        nonlocal replacements
        prefix, day_char = match.group(1), match.group(2)
        target_wd = _WEEKDAY_MAP[day_char]
        monday_this_week = reference - timedelta(days=reference.weekday())
        if prefix == "上周":
            week_start = monday_this_week - timedelta(days=7)
        elif prefix == "下周":
            week_start = monday_this_week + timedelta(days=7)
        else:
            week_start = monday_this_week
        target_date = (week_start + timedelta(days=target_wd)).strftime("%Y-%m-%d")
        replacements += 1
        return target_date

    result = _RELATIVE_WEEKDAY_RE.sub(_replace_weekday, result)

    # 2. Resolve relative day tokens (longest match first so 大前天/大后天 precede 前天/后天)
    for token, delta_days in _RELATIVE_DAY_OFFSETS:
        if token in result:
            target_date = (reference + timedelta(days=delta_days)).strftime("%Y-%m-%d")
            count = result.count(token)
            result = result.replace(token, target_date)
            replacements += count

    # 3. Resolve bare 上周 / 这周 / 本周 / 下周 to week-start ISO date range
    def _replace_bare_week(match: re.Match[str]) -> str:
        nonlocal replacements
        prefix = match.group(1)
        monday_this_week = reference - timedelta(days=reference.weekday())
        delta = -7 if prefix == "上周" else (7 if prefix == "下周" else 0)
        target_date = (monday_this_week + timedelta(days=delta)).strftime("%Y-%m-%d")
        replacements += 1
        return f"{target_date}当周"

    result = _RELATIVE_WEEK_RE.sub(_replace_bare_week, result)
    return result, replacements


def count_unresolved_relative_dates(text: str) -> int:
    """Count remaining unresolved relative date phrases (for Auto Dream & eval health)."""
    return len(_EXPIRED_RELATIVE_CHECK_RE.findall(text))


def compute_target_clarity(
    item: MemoryItemRecord,
    now: datetime,
    *,
    summary_days: float = 7.0,
    impression_days: float = 21.0,
) -> Literal["detail", "summary", "impression"]:
    """Compute 3-level clarity degradation (detail -> summary -> impression).

    High emotional salience (>= 0.8) and active promises are permanently exempt from decay.
    Reconsolidation (higher recall_count) extends the retention window.
    """
    if item.emotional_salience >= 0.8 or item.category == "promise":
        return "detail"

    ref_iso = item.last_recalled_at or item.recorded_at
    try:
        ref_dt = datetime.fromisoformat(ref_iso)
    except ValueError:
        return item.clarity_level
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=now.tzinfo or UTC)

    age_days = max(0.0, (now - ref_dt).total_seconds() / 86400.0)
    reconsolidation_factor = 1.0 + 0.35 * min(item.recall_count, 10)
    if age_days >= impression_days * reconsolidation_factor:
        return "impression"
    if age_days >= summary_days * reconsolidation_factor:
        return "summary"
    return "detail"


def reconsolidate_clarity(
    current: Literal["detail", "summary", "impression"],
) -> Literal["detail", "summary", "impression"]:
    """Reactivate degraded memory clarity by one tier upon recall."""
    if current == "impression":
        return "summary"
    if current == "summary":
        return "detail"
    return "detail"


def render_clarity_text(item: MemoryItemRecord) -> str:
    """Format memory content according to its current clarity level."""
    text = item.content.strip()
    if item.clarity_level == "detail":
        return text
    if item.clarity_level == "summary":
        # Keep first concise clause or <= 36 chars
        for sep in ("。", "；", "！", "？"):
            if sep in text and text.index(sep) >= 8:
                return text[: text.index(sep) + 1]
        return text if len(text) <= 36 else text[:36].rstrip("，, ") + "…"
    # impression level
    core = text if len(text) <= 20 else text[:20].rstrip("，, ") + "…"
    return f"模糊印象：{core}"


def detect_memory_conflict(
    candidate_content: str,
    existing_active: Sequence[MemoryItemRecord],
) -> MemoryItemRecord | None:
    """Detect whether a new candidate conflicts with an existing active memory item."""
    cand = candidate_content.strip()
    if not cand:
        return None
    cand_has_neg = any(m in cand for m in _NEGATION_MARKERS)
    cand_has_pos = any(m in cand for m in _POSITIVE_MARKERS)

    best_match: MemoryItemRecord | None = None
    best_sim = 0.0
    for item in existing_active:
        if item.status != "active" or item.valid_until is not None:
            continue
        sim = text_similarity(cand, item.content)
        if sim < 0.35 or sim >= 0.88:
            # Too unrelated (<0.35) or practically identical duplicate (>=0.88)
            continue
        item_has_neg = any(m in item.content for m in _NEGATION_MARKERS)
        item_has_pos = any(m in item.content for m in _POSITIVE_MARKERS)
        polarity_clash = (cand_has_neg and item_has_pos) or (cand_has_pos and item_has_neg)
        explicit_correction = any(k in cand for k in ("纠正", "改成", "现在只", "不再"))
        if (polarity_clash or explicit_correction) and sim > best_sim:
            best_sim = sim
            best_match = item
    return best_match


class ExtractedMemoryItem(BaseModel):
    """Single item extracted by background memory_model."""

    category: Literal["fact", "preference", "episode", "promise", "inference"] = "fact"
    content: str
    persona_note: str | None = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    emotional_salience: float = Field(default=0.5, ge=0.0, le=1.0)
    event_time: str | None = None


class ExtractedMemoryBatch(BaseModel):
    """Structured JSON output schema for memory extraction and Pre-Compaction Flush."""

    items: list[ExtractedMemoryItem] = Field(default_factory=list)


_EXTRACTION_SYSTEM_PROMPT = (
    "你是伴侣记忆提炼器。请从给定对话中提取值得长期记住的客观事实、用户偏好、承诺或重要事件。\n"
    "要求：\n"
    "1. 纯寒暄或无信息内容返回空数组 {\"items\": []}。\n"
    "2. content 必须客观准确，使用第三人称或明确主语（如“用户...”）。\n"
    "3. 承诺类设置 category='promise'，情绪强烈事件设置 emotional_salience >= 0.8。\n"
    "4. 仅当启用 persona_note 时才填写简短第一人称感受备注，否则设为 null。\n"
    '请严格输出 JSON 对象：{"items": [{"category": ..., "content": ..., '
    '"persona_note": ..., "confidence": 0.85, "emotional_salience": 0.6, "event_time": null}]}。'
)


def heuristic_extract_candidates(
    user_text: str,
    *,
    persona_note_enabled: bool = True,
    reference_time: datetime | None = None,
) -> list[CandidateMemoryInput]:
    """Deterministic zero-cost fallback extractor used in offline/mock mode."""
    cleaned = user_text.strip()
    if len(cleaned) < 5:
        return []

    category: Literal["fact", "preference", "episode", "promise", "inference"] = "fact"
    salience = 0.55
    note: str | None = None

    if any(k in cleaned for k in ("约定", "答应", "别忘了", "一起", "复诊", "约好")):
        category = "promise"
        salience = 0.85
        note = "这个约定得牢牢记在心里，别让对方失望。"
    elif any(k in cleaned for k in ("喜欢", "爱喝", "讨厌", "过敏", "不耐受", "只喝", "偏好")):
        category = "preference"
        salience = 0.72
        note = "记下这个口味和忌口，以后聊天会更贴心。"
    elif any(k in cleaned for k in ("委屈", "难过", "憋屈", "生气", "打回", "加班", "吵架")):
        category = "episode"
        salience = 0.85
        note = "听起来真的挺委屈的，下次要多留意一下情绪余波。"
    elif any(
        k in cleaned
        for k in ("出差", "机票", "昵称", "叫我", "暗号", "生日", "烤串", "灯塔")
    ):
        category = "fact"
        salience = 0.75
        note = "对方愿意分享这些细节，说明很信任我。"
    else:
        return []

    content = cleaned
    if reference_time is not None:
        content, _ = normalize_relative_dates(content, reference_time)

    return [
        CandidateMemoryInput(
            category=category,
            content=content,
            persona_note=note if persona_note_enabled else None,
            confidence=0.82,
            emotional_salience=salience,
        )
    ]


class MemoryExtractor:
    """Extracts structured candidate memories via memory_model with safe fallback."""

    def __init__(
        self,
        model_router: ModelRouter | None = None,
        *,
        use_llm: bool = True,
    ) -> None:
        self.router = model_router
        self.use_llm = use_llm

    async def extract_from_texts(
        self,
        turns: Sequence[tuple[str, str]],
        *,
        persona_note_enabled: bool = True,
        reference_time: datetime | None = None,
    ) -> list[CandidateMemoryInput]:
        """Extract CandidateMemoryInput items from (role, content) pairs."""
        if not turns:
            return []

        if self.router is not None and self.use_llm:
            transcript = "\n".join(f"{role}: {text}" for role, text in turns)
            ref_str = (
                reference_time.isoformat(timespec="seconds")
                if reference_time
                else "unknown"
            )
            user_prompt = (
                f"persona_note_enabled={str(persona_note_enabled).lower()}\n"
                f"reference_time={ref_str}\n"
                f"对话内容：\n{transcript}"
            )
            messages = [
                ChatMessage(role="system", content=_EXTRACTION_SYSTEM_PROMPT),
                ChatMessage(role="user", content=user_prompt),
            ]
            try:
                batch = await self.router.complete_json("memory", messages, ExtractedMemoryBatch)
                if batch.items:
                    results: list[CandidateMemoryInput] = []
                    for item in batch.items:
                        content = item.content.strip()
                        if not content:
                            continue
                        if reference_time is not None:
                            content, _ = normalize_relative_dates(content, reference_time)
                        results.append(
                            CandidateMemoryInput(
                                category=item.category,
                                content=content,
                                persona_note=item.persona_note if persona_note_enabled else None,
                                confidence=item.confidence,
                                emotional_salience=item.emotional_salience,
                                event_time=item.event_time,
                            )
                        )
                    return results
            except Exception as exc:
                logger.warning(
                    "Background memory_model extraction failed (%s); using fallback.", exc
                )

        # Fallback deterministic extraction on user utterances
        extracted: list[CandidateMemoryInput] = []
        for role, text in turns:
            if role == "user":
                extracted.extend(
                    heuristic_extract_candidates(
                        text,
                        persona_note_enabled=persona_note_enabled,
                        reference_time=reference_time,
                    )
                )
        return extracted
