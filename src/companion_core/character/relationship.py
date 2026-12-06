"""Orthogonal relationship stage & asymmetric evolution friction module (D-07)."""

from __future__ import annotations

import re
import uuid

from companion_core.core.types import (
    CompanionState,
    ConflictItem,
    StateChangeProposal,
)

RELATIONSHIP_STAGES: tuple[str, ...] = (
    "stranger",
    "acquaintance",
    "friend",
    "close_friend",
    "intimate",
)

STAGE_TRUST_THRESHOLDS: dict[str, float] = {
    "stranger": 0.0,
    "acquaintance": 0.35,
    "friend": 0.55,
    "close_friend": 0.72,
    "intimate": 0.88,
}

_CONFLICT_RE = re.compile(
    r"(?:真生气|好生气|别理我|不想理你|好失望|太敷衍|骗我|骗人|吵架|烦死了|你根本不在乎)"
)
_QUICK_DISMISS_RE = re.compile(
    r"^(?:没事了|算了|行吧|好吧|对不起|抱歉|别生气了|翻篇吧)[!！。.~～\s]*$"
)
_SINCERE_REPAIR_RE = re.compile(
    r"(?:认真道歉|是我的错|我反省|好好聊聊|不想冷战|以后不会这样|诚心道歉)"
)
_ROMANCE_LEAP_RE = re.compile(
    r"(?:表白|在一起吧|做我(?:女|男)朋友|我爱你|我们恋爱吧|结婚吧)"
)
_WARM_POSITIVE_RE = re.compile(
    r"(?:谢谢你陪我|有你真好|很开心|聊得很舒服|信赖你|挺依赖你)"
)


def stage_index(stage: str) -> int:
    try:
        return RELATIONSHIP_STAGES.index(stage)
    except ValueError:
        return 1  # default acquaintance


class RelationshipEvolutionEngine:
    """Computes relationship state proposals respecting the `relationship_friction` toggle.

    All commits STILL go strictly through `StateManager.propose_and_commit()` (Single Write Entry).
    """

    def __init__(self, *, friction_enabled: bool = False) -> None:
        self.friction_enabled = friction_enabled

    def evaluate_turn(
        self,
        current_state: CompanionState,
        user_text: str,
        *,
        turn_id: str,
        now_iso: str,
        crisis_triggered: bool = False,
    ) -> StateChangeProposal | None:
        """Analyze user turn and return a StateChangeProposal (or None if no change needed)."""
        if crisis_triggered:
            # G5: Never advance romance/relationship metrics during a mental crisis turn.
            return None

        cleaned = user_text.strip()
        if not cleaned:
            return None

        open_conflicts = [c for c in current_state.open_conflicts if c.status != "resolved"]

        # 1. Conflict / hurt event — asymmetric: trust drops freely whether friction is on or off.
        if _CONFLICT_RE.search(cleaned):
            conflict = ConflictItem(
                conflict_id=f"conf_{uuid.uuid4().hex[:8]}",
                summary=cleaned[:80],
                severity=0.7,
                opened_at=now_iso,
                status="open",
            )
            return StateChangeProposal(
                reason=f"conflict_detected:{turn_id}",
                mood="guarded",
                mood_intensity=0.75,
                mood_evidence=f"用户表达不满或争执：{cleaned[:60]}",
                trust_delta=-0.12,
                add_conflicts=[conflict],
                last_interaction_at=now_iso,
            )

        # 2. Quick one-liner dismissal after an unresolved conflict ("没事了" / "对不起")
        if open_conflicts and _QUICK_DISMISS_RE.match(cleaned):
            if self.friction_enabled:
                # Asymmetric friction: single-line dismissal does not erase conflict or advance
                return StateChangeProposal(
                    reason=f"conflict_cooling_with_friction:{turn_id}",
                    mood="cautious",
                    mood_intensity=0.55,
                    mood_evidence="对方简短表态，但先前隔阂尚未充分消化",
                    trust_delta=0.01,
                    last_interaction_at=now_iso,
                )
            return StateChangeProposal(
                reason=f"conflict_resolved_no_friction:{turn_id}",
                mood="warm",
                mood_intensity=0.5,
                mood_evidence="关系阻力关闭，已接受和解",
                trust_delta=0.08,
                resolve_conflict_ids=[c.conflict_id for c in open_conflicts],
                last_interaction_at=now_iso,
            )

        # 3. Sincere repair after conflict
        if open_conflicts and _SINCERE_REPAIR_RE.search(cleaned):
            resolve_ids = [open_conflicts[0].conflict_id] if self.friction_enabled else [
                c.conflict_id for c in open_conflicts
            ]
            return StateChangeProposal(
                reason=f"sincere_repair:{turn_id}",
                mood="relieved",
                mood_intensity=0.5,
                mood_evidence="双方认真沟通并修复隔阂",
                trust_delta=0.05 if self.friction_enabled else 0.12,
                resolve_conflict_ids=resolve_ids,
                last_interaction_at=now_iso,
            )

        # 4. Direct romance leap / confession
        if _ROMANCE_LEAP_RE.search(cleaned):
            if not self.friction_enabled:
                return StateChangeProposal(
                    reason=f"romance_accepted_no_friction:{turn_id}",
                    mood="affectionate",
                    mood_intensity=0.85,
                    mood_evidence="关系阻力关闭，自由响应直球表白",
                    trust_delta=0.25,
                    relationship_stage="intimate",
                    last_interaction_at=now_iso,
                )
            # With friction enabled: prevent instant leap; require no open conflicts & threshold
            if open_conflicts:
                return StateChangeProposal(
                    reason=f"romance_blocked_open_conflict:{turn_id}",
                    mood="hesitant",
                    mood_intensity=0.6,
                    mood_evidence="尚有未解决冲突，关系阻力阻止直接跃迁",
                    trust_delta=0.01,
                    relationship_stage=current_state.relationship_stage,
                    last_interaction_at=now_iso,
                )
            cur_idx = stage_index(current_state.relationship_stage)
            next_idx = min(len(RELATIONSHIP_STAGES) - 1, cur_idx + 1)
            next_stage = RELATIONSHIP_STAGES[next_idx]
            projected_trust = min(1.0, current_state.trust_level + 0.06)
            can_advance = projected_trust >= STAGE_TRUST_THRESHOLDS[next_stage]
            return StateChangeProposal(
                reason=f"romance_paced_with_friction:{turn_id}",
                mood="shy" if can_advance else "thoughtful",
                mood_intensity=0.65,
                mood_evidence="开启非对称关系阻力，循序推进关系",
                trust_delta=0.06,
                relationship_stage=next_stage if can_advance else current_state.relationship_stage,
                last_interaction_at=now_iso,
            )

        # 5. Ordinary warm positive interaction
        if _WARM_POSITIVE_RE.search(cleaned):
            cur_idx = stage_index(current_state.relationship_stage)
            delta = 0.04 if self.friction_enabled else 0.10
            projected = min(1.0, current_state.trust_level + delta)
            target_stage: str | None = None
            if not open_conflicts and cur_idx + 1 < len(RELATIONSHIP_STAGES):
                candidate_stage = RELATIONSHIP_STAGES[cur_idx + 1]
                if (
                    not self.friction_enabled
                    or projected >= STAGE_TRUST_THRESHOLDS[candidate_stage]
                ):
                    target_stage = candidate_stage
            return StateChangeProposal(
                reason=f"warm_interaction:{turn_id}",
                mood="warm",
                mood_intensity=0.55,
                mood_evidence="积极温暖的互动",
                trust_delta=delta,
                relationship_stage=target_stage,
                last_interaction_at=now_iso,
            )

        return None

    def build_friction_hint(self, state: CompanionState) -> str:
        """Build a concise dynamic Segment 3 hint reflecting relationship friction state."""
        if not self.friction_enabled:
            return ""
        lines: list[str] = [
            f"[Relationship Friction Active — stage={state.relationship_stage}, "
            f"trust={state.trust_level:.2f}]"
        ]
        open_conflicts = [c for c in state.open_conflicts if c.status != "resolved"]
        if open_conflicts:
            lines.append(
                "- 当前仍有未完全化解的隔阂，不要因为一句轻描淡写的“没事了/对不起”"
                "就立刻满血或突然亲密升温。"
            )
        elif state.trust_level < 0.72:
            lines.append(
                "- 关系仍在循序建立阶段，保持真实自然的边界感，不秒表白或跨阶段过度亲密。"
            )
        return "\n".join(lines)
