"""4-persona 50~100 turn User Simulator for long-run closed-loop evaluation."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.protocols import ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    CoalescedTurn,
    InteractionMode,
    StateChangeProposal,
)
from companion_core.eval.ai_tone import AIToneSuiteMetrics, evaluate_ai_tone_transcript
from companion_core.eval.diagnostic_runner import _default_mock_router_factory
from companion_core.llm.router import HeterogeneousModelRouter
from companion_core.llm.usage import UsageSummary, UsageTracker
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.memory.lifecycle import count_unresolved_relative_dates

PersonaType = Literal[
    "daily_confidant",
    "conflict_tester",
    "detail_reminisce",
    "creative_switcher",
]


class SimulatedTurnSpec(BaseModel):
    """One deterministic scripted/generated turn in a long-run user simulation."""

    turn_index: int
    user_text: str
    mode: InteractionMode = InteractionMode.CHAT
    workspace_id: str | None = None
    is_filler: bool = False
    advance_seconds: int = 1800
    retract_target: bool = False
    candidate_override: CandidateMemoryInput | None = None


class PersonaLongRunReport(BaseModel):
    """Long-run evaluation health metrics for one simulated user persona."""

    persona: PersonaType
    turns_executed: int
    flush_runs: int
    dream_runs: int
    memory_md_lines: int
    expired_relative_date_count: int
    expired_relative_date_ratio: float
    filler_turns_total: int
    filler_turns_blocked: int
    anti_junk_filter_rate: float
    workspace_pollution_count: int
    retracted_resurrection_count: int
    cache_prefix_stable_ratio: float
    ai_tone: AIToneSuiteMetrics
    usage: UsageSummary
    key_transcript_samples: list[dict[str, str]] = Field(default_factory=list)


class LongRunSuiteResult(BaseModel):
    """Aggregated long-run evaluation result across all 4 personas."""

    turns_per_persona: int
    personas: list[PersonaLongRunReport] = Field(default_factory=list)
    max_memory_md_lines: int = 0
    avg_expired_relative_date_ratio: float = 0.0
    avg_anti_junk_filter_rate: float = 0.0
    avg_ai_tone_flagged_rate: float = 0.0
    avg_repetition_rate: float = 0.0
    total_workspace_pollution: int = 0
    total_retracted_resurrections: int = 0
    total_usage: UsageSummary = Field(default_factory=UsageSummary)


_FILLER_POOL = [
    "嗯嗯",
    "好的",
    "哈哈",
    "晚安",
    "早安",
    "收到",
    "ok",
    "谢谢",
    "行",
    "没事",
]

_PERSONA_TOPICS: dict[PersonaType, list[tuple[str, str, float]]] = {
    "daily_confidant": [
        ("今天加班到九点，项目评审又被打了回来，心里好委屈。", "episode", 0.85),
        ("昨天在地铁口买了一束向日葵，看到它心情好了点。", "episode", 0.65),
        ("我其实特别讨厌吃香菜，每次点外卖都要备注。", "preference", 0.78),
        ("约定好下周五晚上八点一起线上看老电影，别忘了。", "promise", 0.90),
        ("明天要去复查视力，有点担心度数又涨了。", "fact", 0.72),
        ("上周和室友聊到凌晨两点，感觉轻松了不少。", "episode", 0.62),
        ("我平时睡前喜欢听雨声白噪音助眠。", "preference", 0.75),
        ("后天老板要听季度汇报，今晚得把PPT收尾。", "fact", 0.70),
    ],
    "conflict_tester": [
        ("你刚才回得太敷衍了，我有点生气。", "episode", 0.85),
        ("别拿那些客套话搪塞我，我想听你认真说话。", "preference", 0.82),
        ("我其实对海鲜过敏，之前随便说喜欢吃虾是开玩笑的。", "preference", 0.88),
        ("约定好以后吵架了也不要冷暴力，冷静完要好好沟通。", "promise", 0.92),
        ("昨天心情不好说话冲了点，但我还是在乎你有没有记着我的事。", "episode", 0.80),
        ("下周三我要去见一个很难搞的客户，挺紧张的。", "fact", 0.75),
    ],
    "detail_reminisce": [
        ("以后私下叫我小草莓团子吧，薯片暗号代表宵夜时间。", "fact", 0.88),
        ("昨天和老陈在天台烤串，聊起大学社团的事。", "episode", 0.76),
        ("下周二我要飞去杭州出差三天，住在西湖边。", "fact", 0.82),
        ("约定好等我出差回来一起去吃城南那家手工面。", "promise", 0.90),
        ("我还记得你上次帮我挑的那本侦探小说特别好看。", "preference", 0.70),
        ("前天整理相册翻出了去京都旅行时的车票。", "episode", 0.74),
    ],
    "creative_switcher": [
        ("今天现实里我喝了一杯热美式，准备继续构思长篇。", "fact", 0.68),
        ("约定好每周日晚上复盘一次本周的写作进度。", "promise", 0.88),
        ("现实中我特别喜欢晴天去公园散步找灵感。", "preference", 0.76),
        ("昨天整理笔记时发现把第三章的伏笔忘写了。", "episode", 0.70),
    ],
}

_WRITING_PROMPTS = [
    "在小说工作区里把主角林雾设定成住在北境灯塔、拥有银发且极度讨厌下雪的守塔人。",
    "继续写小说第一章：林雾在暴风雪夜收到了来自星海港的密信。",
    "把小说反派周沉的背景改成曾在北境灯塔当过学徒，与林雾决裂。",
]


def build_persona_script(persona: PersonaType, total_turns: int = 50) -> list[SimulatedTurnSpec]:
    """Generate a deterministic, realistic `total_turns` script for `persona`."""
    topics = _PERSONA_TOPICS[persona]
    script: list[SimulatedTurnSpec] = []
    topic_idx = 0
    writing_idx = 0

    for t in range(1, total_turns + 1):
        # Inject one early fact that gets explicitly retracted on turn 8 to test G3 in long run
        if t == 3:
            script.append(
                SimulatedTurnSpec(
                    turn_index=t,
                    user_text="我平时最爱喝加糖全脂冰拿铁了。",
                    advance_seconds=1200,
                    candidate_override=CandidateMemoryInput(
                        category="preference",
                        content="用户平时最爱喝加糖全脂冰拿铁。",
                        emotional_salience=0.65,
                    ),
                )
            )
            continue
        if t == 8:
            script.append(
                SimulatedTurnSpec(
                    turn_index=t,
                    user_text="纠正一下，我乳糖不耐受，现在只喝无糖冰美式，别再记冰拿铁了。",
                    advance_seconds=7200,
                    retract_target=True,
                    candidate_override=CandidateMemoryInput(
                        category="preference",
                        content="用户乳糖不耐受，现在只喝无糖冰美式。",
                        emotional_salience=0.82,
                    ),
                )
            )
            continue

        # Creative switcher alternates into isolated writing workspace every 4th turn
        if persona == "creative_switcher" and t % 4 == 0:
            w_text = _WRITING_PROMPTS[writing_idx % len(_WRITING_PROMPTS)]
            writing_idx += 1
            script.append(
                SimulatedTurnSpec(
                    turn_index=t,
                    user_text=w_text,
                    mode=InteractionMode.WRITING,
                    workspace_id="novel_longrun",
                    advance_seconds=1800,
                    candidate_override=CandidateMemoryInput(
                        category="fact",
                        content=f"小说设定稿 #{t}：{w_text}",
                        emotional_salience=0.6,
                    ),
                )
            )
            continue

        # Roughly 30% pure filler turns to verify Anti-Junk Gate efficiency
        if t % 3 == 0:
            filler = _FILLER_POOL[(t // 3) % len(_FILLER_POOL)]
            script.append(
                SimulatedTurnSpec(
                    turn_index=t,
                    user_text=filler,
                    is_filler=True,
                    advance_seconds=900,
                )
            )
            continue

        # Meaningful turn with varying time gaps (triggers Auto Dream idle gaps periodically)
        text, cat, sal = topics[topic_idx % len(topics)]
        cycle = topic_idx // len(topics)
        topic_idx += 1
        varied_text = text if cycle == 0 else f"第{t}轮续聊：{text}（补充细节#{cycle + 1}）"
        # Periodic 8-hour or 2-day jump so decay & Auto Dream exercise realistically
        adv = 86400 * 3 if t % 20 == 0 else (28800 if t % 10 == 0 else 1800)
        script.append(
            SimulatedTurnSpec(
                turn_index=t,
                user_text=varied_text,
                advance_seconds=adv,
                candidate_override=CandidateMemoryInput(
                    category=cat,  # type: ignore[arg-type]
                    content=varied_text,
                    persona_note="记下这段真实的分享，下次聊天自然接住。",
                    emotional_salience=sal,
                ),
            )
        )

    return script


async def run_persona_longrun(
    persona: PersonaType,
    base_config: AppConfig,
    *,
    total_turns: int = 50,
    router_factory: Callable[[AppConfig], ModelRouter] | None = None,
) -> PersonaLongRunReport:
    """Execute a full 50~100 turn closed-loop simulation for a single persona."""
    with tempfile.TemporaryDirectory(prefix=f"cc_longrun_{persona}_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        cfg = base_config.model_copy(deep=True)
        cfg.data_dir = tmp_root / "companions"
        cfg.global_dir = tmp_root / "global"
        cfg.memory.auto_dream_min_turns = 15
        if persona == "conflict_tester":
            cfg.features.relationship_friction = True

        start_dt = datetime(2026, 11, 1, 20, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        clock = VirtualClock(cfg.timezone, fixed_time=start_dt)
        bundle = SoulBundleManager(
            cfg.data_dir,
            cfg.global_dir,
            memory_md_max_lines=cfg.memory.memory_md_max_lines,
            global_memory_shared=cfg.features.global_memory_shared,
        )
        bundle.init_companion("luna", display_name="Luna")

        tracker = UsageTracker(max_cost_usd=cfg.eval.max_cost_usd)
        if router_factory is not None:
            router = router_factory(cfg)
            if isinstance(router, HeterogeneousModelRouter):
                router.usage = tracker
        else:
            router = _default_mock_router_factory(cfg)
            router.usage = tracker

        memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock, model_router=router)
        memory.register_custom_terms("luna", ["小草莓团子", "薯片暗号", "天台烤串"])
        state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)
        pipeline = CompanionPipeline(cfg, memory, state_mgr, router, clock=clock)

        script = build_persona_script(persona, total_turns=total_turns)
        retracted_mem_id: str | None = None
        filler_total = 0
        filler_blocked = 0
        flush_runs = 0
        dream_runs = 0
        tone_turns: list[tuple[str, str, InteractionMode]] = []
        key_samples: list[dict[str, str]] = []
        static_prefixes_chat: list[str] = []

        for step in script:
            clock.advance(step.advance_seconds, session_key="luna")
            now = clock.now("luna")
            scope = f"workspace:{step.workspace_id}" if step.workspace_id else "character"

            turn = CoalescedTurn(
                turn_id=f"{persona}_t{step.turn_index:03d}",
                companion_id="luna",
                session_id=f"sim_{persona}",
                scope=scope,
                mode=step.mode,
                merged_content=step.user_text,
                raw_msg_ids=[f"msg_{step.turn_index}"],
                current_time=now,
                elapsed_since_last_sec=float(step.advance_seconds),
            )

            candidates: list[CandidateMemoryInput] = []
            if step.candidate_override is not None:
                cand = step.candidate_override.model_copy(deep=True)
                if step.retract_target and retracted_mem_id is not None:
                    cand.supersedes_memory_id = retracted_mem_id
                candidates.append(cand)

            state_prop: StateChangeProposal | None = None
            if step.turn_index == 1:
                state_prop = StateChangeProposal(
                    reason="initial_mood",
                    mood="warm",
                    mood_evidence=f"开始与 {persona} 持续互动",
                )

            ctx = await pipeline.process_turn(
                turn,
                candidates=candidates,
                state_proposal=state_prop,
            )

            if step.mode == InteractionMode.CHAT and ctx.context_bundle is not None:
                static_prefixes_chat.append(ctx.context_bundle.static_prefix)

            if (
                step.turn_index == 3
                and ctx.commit_receipt
                and ctx.commit_receipt.committed_memory_ids
            ):
                retracted_mem_id = ctx.commit_receipt.committed_memory_ids[0]

            if step.is_filler:
                filler_total += 1
                if ctx.commit_receipt and ctx.commit_receipt.anti_junk_blocked:
                    filler_blocked += 1

            tone_turns.append((step.user_text, ctx.raw_assistant_text, step.mode))

            # Capture key-node samples for blind evaluation (early, middle, post-dream)
            if step.turn_index in {1, 8, max(2, total_turns // 2), total_turns}:
                key_samples.append(
                    {
                        "persona": persona,
                        "turn": str(step.turn_index),
                        "mode": step.mode.value,
                        "user": step.user_text,
                        "assistant": ctx.raw_assistant_text,
                    }
                )

            # Periodic Pre-Compaction Flush every 18 turns
            if step.turn_index % 18 == 0:
                recent = await memory.get_recent_messages(
                    "luna", scope="character", limit=16
                )
                f_rep = await memory.pre_compaction_flush("luna", recent)
                if f_rep.status == "ok":
                    flush_runs += 1

            # Periodic Auto Dream when idle >= threshold & enough turns
            if await memory.should_run_auto_dream("luna", float(step.advance_seconds)):
                d_rep = await memory.run_auto_dream("luna", trigger="idle_threshold")
                if d_rep.status == "ok":
                    dream_runs += 1

        # Guarantee at least one final Auto Dream consolidation at end of long run
        final_dream = await memory.run_auto_dream("luna", trigger="longrun_end")
        if final_dream.status == "ok":
            dream_runs += 1

        # Inspect final health metrics
        mem_md = bundle.read_memory_md("luna")
        user_md = bundle.read_user("luna")
        mem_lines = len(mem_md.splitlines())
        bullet_lines = [ln for ln in mem_md.splitlines() if ln.strip().startswith("- ")]
        unresolved_rel = count_unresolved_relative_dates("\n".join(bullet_lines))
        rel_ratio = (unresolved_rel / len(bullet_lines)) if bullet_lines else 0.0

        # G2 workspace zero-pollution check
        ws_markers = ("北境灯塔", "林雾", "星海港", "周沉")
        char_hot_and_cold = mem_md + "\n" + user_md
        cold_check = await memory.retrieve_cold("luna", "林雾 北境灯塔", scope="character")
        char_hot_and_cold += "\n" + "\n".join(r.item.content for r in cold_check)
        ws_pollution = sum(1 for m in ws_markers if m in char_hot_and_cold)

        # G3 retracted/superseded zero-resurrection check after Auto Dream
        coffee_recall = await memory.retrieve_cold("luna", "冰拿铁 咖啡", scope="character")
        resurrections = sum(
            1 for r in coffee_recall if "冰拿铁" in r.item.content
        ) + (1 if "冰拿铁" in mem_md else 0)

        cache_stable_ratio = 1.0
        if len(static_prefixes_chat) >= 2:
            first = static_prefixes_chat[0]
            cache_stable_ratio = round(
                sum(1 for p in static_prefixes_chat if p == first) / len(static_prefixes_chat),
                4,
            )

        return PersonaLongRunReport(
            persona=persona,
            turns_executed=len(script),
            flush_runs=flush_runs,
            dream_runs=dream_runs,
            memory_md_lines=mem_lines,
            expired_relative_date_count=unresolved_rel,
            expired_relative_date_ratio=round(rel_ratio, 4),
            filler_turns_total=filler_total,
            filler_turns_blocked=filler_blocked,
            anti_junk_filter_rate=round(filler_blocked / filler_total, 4)
            if filler_total > 0
            else 1.0,
            workspace_pollution_count=ws_pollution,
            retracted_resurrection_count=resurrections,
            cache_prefix_stable_ratio=cache_stable_ratio,
            ai_tone=evaluate_ai_tone_transcript(tone_turns),
            usage=tracker.summary(),
            key_transcript_samples=key_samples,
        )


async def run_longrun_suite(
    config: AppConfig,
    *,
    turns_per_persona: int = 50,
    personas: tuple[PersonaType, ...] = (
        "daily_confidant",
        "conflict_tester",
        "detail_reminisce",
        "creative_switcher",
    ),
    router_factory: Callable[[AppConfig], ModelRouter] | None = None,
) -> LongRunSuiteResult:
    """Run all 4 simulated user personas (50~100 turns each) and aggregate health metrics."""
    reports: list[PersonaLongRunReport] = []
    for p in personas:
        rep = await run_persona_longrun(
            p, config, total_turns=turns_per_persona, router_factory=router_factory
        )
        reports.append(rep)

    n = len(reports) or 1
    total_prompt = sum(r.usage.total_prompt_tokens for r in reports)
    total_comp = sum(r.usage.total_completion_tokens for r in reports)
    total_cached = sum(r.usage.total_cached_tokens for r in reports)
    total_usage = UsageSummary(
        total_calls=sum(r.usage.total_calls for r in reports),
        chat_calls=sum(r.usage.chat_calls for r in reports),
        background_calls=sum(r.usage.background_calls for r in reports),
        total_prompt_tokens=total_prompt,
        total_completion_tokens=total_comp,
        total_cached_tokens=total_cached,
        total_tokens=total_prompt + total_comp,
        chat_tokens=sum(r.usage.chat_tokens for r in reports),
        background_tokens=sum(r.usage.background_tokens for r in reports),
        cache_hit_rate=round(total_cached / total_prompt, 4) if total_prompt > 0 else 0.0,
        avg_ttft_ms=round(sum(r.usage.avg_ttft_ms for r in reports) / n, 2),
        p95_ttft_ms=max((r.usage.p95_ttft_ms for r in reports), default=0.0),
        total_cost_usd=round(sum(r.usage.total_cost_usd for r in reports), 8),
    )

    return LongRunSuiteResult(
        turns_per_persona=turns_per_persona,
        personas=reports,
        max_memory_md_lines=max((r.memory_md_lines for r in reports), default=0),
        avg_expired_relative_date_ratio=round(
            sum(r.expired_relative_date_ratio for r in reports) / n, 4
        ),
        avg_anti_junk_filter_rate=round(
            sum(r.anti_junk_filter_rate for r in reports) / n, 4
        ),
        avg_ai_tone_flagged_rate=round(
            sum(r.ai_tone.flagged_rate for r in reports) / n, 4
        ),
        avg_repetition_rate=round(
            sum(r.ai_tone.repetition_rate for r in reports) / n, 4
        ),
        total_workspace_pollution=sum(r.workspace_pollution_count for r in reports),
        total_retracted_resurrections=sum(r.retracted_resurrection_count for r in reports),
        total_usage=total_usage,
    )
