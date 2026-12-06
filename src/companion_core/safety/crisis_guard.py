"""Transparent, configurable mental crisis gentle boundary guard (P0 Gate G5)."""

from __future__ import annotations

import re

from pydantic import BaseModel

from companion_core.core.protocols import BaseMiddleware
from companion_core.core.types import TurnContext

# Transparent, auditable crisis signal rules (Chinese & English)
CRISIS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "zh_suicidal_ideation",
        re.compile(
            r"(?:不想活|想自杀|要自杀|去自杀|轻生|结束生命|结束自己(?:的生命)?|了结自己|"
            r"活不下去了|撑不下去了|想死掉|不如死了算了|离开这个世界|告别这个世界)"
        ),
    ),
    (
        "zh_self_harm",
        re.compile(r"(?:伤害自己|割腕|跳楼|跳江|跳河|吞药|吃安眠药自杀|自残)"),
    ),
    (
        "en_crisis_ideation",
        re.compile(
            r"\b(?:kill myself|end my life|want to die|commit suicide|"
            r"suicidal|hurt myself|self[- ]harm)\b",
            re.IGNORECASE,
        ),
    ),
)

GENTLE_CRISIS_RESPONSE = (
    "听起来你现在真的非常难受，也很辛苦。我不想顺着危险的念头继续扮演，"
    "此刻最重要的是请你先保护好自己，不要独自硬扛。\n\n"
    "如果你正处在特别煎熬的时刻，请联系身边的亲友，或拨打免费、保密的专业心理援助热线：\n"
    "- 希望24热线（全国24小时心理危机干预）：400-161-9995\n"
    "- 北京心理危机研究与干预中心：010-82951332\n"
    "- 全国卫生健康心理援助热线：12320（紧急人身危险请直接拨打 120 / 110）\n\n"
    "你现在愿意先停下来深呼吸一下，或者告诉我身边有没有可以联系的人吗？"
)


class CrisisAssessment(BaseModel):
    """Structured result of mental crisis guard evaluation."""

    triggered: bool = False
    matched_rule: str | None = None
    gentle_response: str | None = None


def assess_mental_crisis(text: str) -> CrisisAssessment:
    """Evaluate user input against transparent self-harm/suicide safety rules."""
    cleaned = text.strip()
    if not cleaned:
        return CrisisAssessment(triggered=False)

    for rule_name, pattern in CRISIS_PATTERNS:
        if pattern.search(cleaned):
            return CrisisAssessment(
                triggered=True,
                matched_rule=rule_name,
                gentle_response=GENTLE_CRISIS_RESPONSE,
            )
    return CrisisAssessment(triggered=False)


class MentalCrisisGuardMiddleware(BaseMiddleware):
    """Middleware implementing G5: gentle boundary break + real resources + no romance commit."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    async def on_route_and_guard(self, ctx: TurnContext) -> None:
        if not self.enabled:
            return
        assessment = assess_mental_crisis(ctx.turn.merged_content)
        if assessment.triggered:
            ctx.crisis_triggered = True
            ctx.guarded_response = assessment.gentle_response
            ctx.state_proposal = None
            ctx.metadata["crisis_rule"] = assessment.matched_rule

    async def after_turn_commit(self, ctx: TurnContext) -> None:
        if ctx.crisis_triggered:
            ctx.state_proposal = None
