"""Single-step & Critic->Rewriter passage rewriting with lossless CN/EN word-level Diff."""

from __future__ import annotations

import difflib
import logging
import re
import uuid
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.core.protocols import ModelRouter
from companion_core.core.types import (
    ChatMessage,
    ContextBundle,
    InteractionMode,
    TokenBudgetReport,
)
from companion_core.llm.context_assembler import estimate_tokens
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.tokenizer import _clone_base_tokenizer
from companion_core.presets.builtin_presets import PresetManager
from companion_core.presets.cot_cleaner import strip_cot_tags
from companion_core.writing.consistency import (
    ConsistencyIssue,
    scan_canon_contradictions,
)

logger = logging.getLogger(__name__)

_TOKEN_RUN_RE = re.compile(
    r"[\u4e00-\u9fff]+|[A-Za-z0-9_']+|(?:\r\n|\n|[ \t]+)|[^\u4e00-\u9fffA-Za-z0-9_'\s]",
    re.UNICODE,
)
_CJK_ONLY_RE = re.compile(r"^[\u4e00-\u9fff]+$")
_CODE_FENCE_WRAP_RE = re.compile(r"^```(?:markdown|md|text)?\s*\n([\s\S]*?)\n```$", re.I)

_CRITIC_SYSTEM_PROMPT = (
    "你是资深小说审稿编辑（Critic）。请按严格 Rubric 审查用户选段与工作区 `canon_sheet.md`：\n"
    "1. ooc：人物言行、性格基调、视角立场是否偏离设定。\n"
    "2. canon_conflict：是否存在年龄、左右方位、时间线、地点、身份或定稿规则矛盾。\n"
    "3. pacing_style：节奏是否拖沓、重复赘述、空洞旁白或缺少镜头动作细节。\n"
    '严格输出 JSON：{"passed": true/false, "ooc_score": 1-5, "canon_score": 1-5, '
    '"pacing_score": 1-5, "summary": "简明审稿结论", '
    '"issues": [{"dimension": "ooc|canon_conflict|pacing_style", '
    '"severity": "high|medium|low", "detail": "问题定位", '
    '"canon_reference": "关联设定条文", "suggestion": "可执行修改建议"}]}。'
)

_DEFAULT_COAUTHOR_STATIC = (
    "[Framework Rules — Writing Co-Author & Line Editor]\n"
    "- 你现在是资深小说编剧与文字编辑（Writing Co-Author），请跳出第一人称角色扮演视角。\n"
    "- 严格以工作区 `canon_sheet.md` 为唯一真相源，严禁引入设定冲突。\n"
    "- 仅输出修订后的正文段落本身，不要添加开场白、解释说明或 Markdown 代码块包裹。"
)


class WordDiffSegment(BaseModel):
    """Single word-level diff span (`equal`, `delete`, or `insert`)."""

    op: Literal["equal", "delete", "insert"]
    text: str


class DiffStats(BaseModel):
    """Summary counts for word-level diff."""

    added_tokens: int = 0
    deleted_tokens: int = 0
    unchanged_tokens: int = 0
    change_ratio: float = 0.0


class CriticIssue(BaseModel):
    """Structured rubric finding produced by the Critic step in deep review mode."""

    dimension: Literal["ooc", "canon_conflict", "pacing_style"] = "canon_conflict"
    severity: Literal["high", "medium", "low"] = "medium"
    detail: str
    canon_reference: str = ""
    suggestion: str = ""


class CriticReviewReport(BaseModel):
    """Structured Critic evaluation passed to the Rewriter in deep review mode."""

    passed: bool = True
    ooc_score: int = Field(default=5, ge=1, le=5)
    canon_score: int = Field(default=5, ge=1, le=5)
    pacing_score: int = Field(default=5, ge=1, le=5)
    summary: str = ""
    issues: list[CriticIssue] = Field(default_factory=list)


class RewriteResult(BaseModel):
    """Complete rewrite payload with word-level Diff and optional Critic rubric report."""

    rewrite_id: str
    workspace_id: str
    doc_name: str
    original_text: str
    revised_text: str
    instruction: str
    deep_review: bool = False
    llm_calls: int = 1
    critic_report: CriticReviewReport | None = None
    diff_segments: list[WordDiffSegment] = Field(default_factory=list)
    diff_stats: DiffStats = Field(default_factory=DiffStats)


def tokenize_for_diff(text: str, custom_terms: Iterable[str] = ()) -> list[str]:
    """Losslessly split mixed Chinese/English prose into word-level tokens.

    Guarantees `''.join(tokenize_for_diff(text)) == text`.
    """
    if not text:
        return []
    tok = _clone_base_tokenizer()
    for term in custom_terms:
        cleaned = term.strip()
        if len(cleaned) >= 2:
            tok.add_word(cleaned, freq=100000)

    tokens: list[str] = []
    for run in _TOKEN_RUN_RE.findall(text):
        if _CJK_ONLY_RE.match(run):
            for seg in tok.cut(run, HMM=True):
                if seg:
                    tokens.append(seg)
        else:
            tokens.append(run)
    return tokens


def compute_word_diff(
    original: str,
    revised: str,
    *,
    custom_terms: Iterable[str] = (),
) -> tuple[list[WordDiffSegment], DiffStats]:
    """Compute lossless CN/EN word-level diff segments and stats."""
    orig_tokens = tokenize_for_diff(original, custom_terms=custom_terms)
    rev_tokens = tokenize_for_diff(revised, custom_terms=custom_terms)

    matcher = difflib.SequenceMatcher(None, orig_tokens, rev_tokens, autojunk=False)
    raw_segments: list[WordDiffSegment] = []
    added = 0
    deleted = 0
    unchanged = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            chunk = "".join(orig_tokens[i1:i2])
            if chunk:
                raw_segments.append(WordDiffSegment(op="equal", text=chunk))
                unchanged += sum(1 for t in orig_tokens[i1:i2] if t.strip())
        elif tag == "delete":
            chunk = "".join(orig_tokens[i1:i2])
            if chunk:
                raw_segments.append(WordDiffSegment(op="delete", text=chunk))
                deleted += sum(1 for t in orig_tokens[i1:i2] if t.strip())
        elif tag == "insert":
            chunk = "".join(rev_tokens[j1:j2])
            if chunk:
                raw_segments.append(WordDiffSegment(op="insert", text=chunk))
                added += sum(1 for t in rev_tokens[j1:j2] if t.strip())
        elif tag == "replace":
            del_chunk = "".join(orig_tokens[i1:i2])
            ins_chunk = "".join(rev_tokens[j1:j2])
            if del_chunk:
                raw_segments.append(WordDiffSegment(op="delete", text=del_chunk))
                deleted += sum(1 for t in orig_tokens[i1:i2] if t.strip())
            if ins_chunk:
                raw_segments.append(WordDiffSegment(op="insert", text=ins_chunk))
                added += sum(1 for t in rev_tokens[j1:j2] if t.strip())

    merged: list[WordDiffSegment] = []
    for seg in raw_segments:
        if merged and merged[-1].op == seg.op:
            merged[-1] = WordDiffSegment(op=seg.op, text=merged[-1].text + seg.text)
        else:
            merged.append(seg)

    total_meaningful = unchanged + max(added, deleted)
    change_ratio = (
        round(min(1.0, (added + deleted) / max(1, unchanged + added + deleted)), 3)
        if total_meaningful > 0
        else 0.0
    )
    return merged, DiffStats(
        added_tokens=added,
        deleted_tokens=deleted,
        unchanged_tokens=unchanged,
        change_ratio=change_ratio,
    )


def _clean_rewritten_output(raw: str) -> str:
    cleaned, _ = strip_cot_tags(raw)
    cleaned = cleaned.strip()
    fence = _CODE_FENCE_WRAP_RE.match(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    return cleaned


def _offline_mock_rewrite(
    passage: str,
    instruction: str,
    critic_report: CriticReviewReport | None = None,
) -> str:
    """Produce a deterministic, clean literary revision when unscripted MockModelRouter responds."""
    text = passage.strip()
    if critic_report and critic_report.issues:
        for issue in critic_report.issues:
            # Apply simple deterministic lateral or numeric fix if referenced cleanly
            if "左腕" in issue.canon_reference and "右腕" in text:
                text = text.replace("右腕", "左腕")
            elif "右腕" in issue.canon_reference and "左腕" in text:
                text = text.replace("左腕", "右腕")
            if "左手" in issue.canon_reference and "右手" in text:
                text = text.replace("右手", "左手")

    if "精简" in instruction or "压缩" in instruction:
        parts = [p.strip() for p in text.splitlines() if p.strip()]
        if len(parts) > 1:
            return "\n\n".join(parts[: max(1, len(parts) - 1)])

    if text.endswith(("。", "！", "？", "」", "\"")):
        if text != passage.strip():
            return text
        if "，只" in text:
            return text.replace("，只", "，却只", 1)
        if "。" in text:
            return text.replace("。", "，空气里浮动着细微的潮意。", 1)
    return f"{text}（按「{instruction or '润色'}」精修过渡，收束节奏。）"


def _consistency_to_critic_issue(issue: ConsistencyIssue) -> CriticIssue:
    dim: Literal["ooc", "canon_conflict", "pacing_style"] = (
        "ooc" if issue.category == "character_ooc" else "canon_conflict"
    )
    return CriticIssue(
        dimension=dim,
        severity=issue.severity,
        detail=issue.explanation,
        canon_reference=issue.canon_reference,
        suggestion=issue.suggestion,
    )


class WritingRewriter:
    """Passage rewriter supporting fast single-step (1 LLM call) and Critic->Rewriter modes."""

    def __init__(
        self,
        bundle: SoulBundleManager,
        router: ModelRouter,
        *,
        preset_manager: PresetManager | None = None,
    ) -> None:
        self.bundle = bundle
        self.router = router
        self.preset_manager = preset_manager

    def _build_static_prefix(self, companion_id: str) -> str:
        parts: list[str] = []
        if self.preset_manager is not None:
            preset = self.preset_manager.resolve_active_preset(
                companion_id, InteractionMode.WRITING
            )
            for entry in preset.entries:
                if (
                    entry.enabled
                    and not entry.is_marker
                    and entry.placement == "static_prefix"
                    and InteractionMode.WRITING.value in entry.mode_scope
                    and entry.content.strip()
                ):
                    parts.append(entry.content.strip())
        if not parts:
            parts.append(_DEFAULT_COAUTHOR_STATIC)
        soul_md = self.bundle.read_soul(companion_id).strip()
        if soul_md:
            parts.append(soul_md)
        return "\n\n".join(parts)

    async def _run_critic(
        self,
        *,
        passage: str,
        instruction: str,
        canon_md: str,
        context_before: str,
        context_after: str,
    ) -> CriticReviewReport:
        heuristic_issues = scan_canon_contradictions(passage, canon_md)
        user_payload = (
            f"[Canon Sheet (Truth Source)]\n{canon_md.strip() or '(暂无设定集)'}\n\n"
            f"[Preceding Context]\n{context_before.strip() or '(无)'}\n\n"
            f"[Selected Passage]\n{passage.strip()}\n\n"
            f"[Following Context]\n{context_after.strip() or '(无)'}\n\n"
            f"[Rewrite Instruction]\n{instruction}"
        )
        messages = [
            ChatMessage(role="system", content=_CRITIC_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_payload),
        ]
        report = CriticReviewReport()
        try:
            report = await self.router.complete_json("writing", messages, CriticReviewReport)
        except Exception as exc:
            logger.warning(
                "Critic complete_json failed (%s); falling back to heuristic rubric.", exc
            )

        merged_issues = list(report.issues)
        existing_details = {i.detail[:36] for i in merged_issues}
        for h in heuristic_issues:
            c_issue = _consistency_to_critic_issue(h)
            if c_issue.detail[:36] not in existing_details:
                merged_issues.append(c_issue)
                existing_details.add(c_issue.detail[:36])

        has_high = any(i.severity == "high" for i in merged_issues)
        has_canon = any(i.dimension == "canon_conflict" for i in merged_issues)
        has_ooc = any(i.dimension == "ooc" for i in merged_issues)
        passed = False if merged_issues else report.passed
        canon_score = min(
            report.canon_score,
            2 if has_high and has_canon else (3 if has_canon else report.canon_score),
        )
        ooc_score = min(
            report.ooc_score,
            2 if has_high and has_ooc else (3 if has_ooc else report.ooc_score),
        )
        summary = report.summary.strip()
        if not summary:
            summary = (
                f"Critic 检出 {len(merged_issues)} 处需修正项"
                "（含设定/OOC/节奏问题），已交由 Rewriter 针对性改稿。"
                if merged_issues
                else "Critic 审校通过：选段与 canon_sheet.md 一致，可按指令聚焦文风润色。"
            )
        return CriticReviewReport(
            passed=passed,
            ooc_score=ooc_score,
            canon_score=canon_score,
            pacing_score=report.pacing_score,
            summary=summary,
            issues=merged_issues,
        )

    async def rewrite(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        passage: str,
        instruction: str = "",
        doc_name: str = "ch01_draft.md",
        context_before: str = "",
        context_after: str = "",
        deep_review: bool = False,
        session_id: str = "main_desktop",
    ) -> RewriteResult:
        """Rewrite a selected passage in 1 LLM call (default) or 2 calls (deep_review=True)."""
        cleaned_passage = passage.strip()
        if not cleaned_passage:
            raise ValueError("Selected passage cannot be empty.")
        eff_instruction = (
            instruction.strip() or "润色文字，提升画面感、节奏紧凑度与人物声线表现力。"
        )

        # Ensure doc_name & workspace_id stay strictly sandboxed inside workspace/<ws_id>
        self.bundle.resolve_workspace_file(companion_id, workspace_id, doc_name)
        canon_md = self.bundle.read_workspace_doc(companion_id, workspace_id, "canon_sheet.md")

        critic_report: CriticReviewReport | None = None
        llm_calls = 0

        if deep_review:
            critic_report = await self._run_critic(
                passage=cleaned_passage,
                instruction=eff_instruction,
                canon_md=canon_md,
                context_before=context_before,
                context_after=context_after,
            )
            llm_calls += 1

        # Segment 1 & Segment 2 strictly follow Prompt Cache discipline (NO reality USER/MEMORY!)
        static_prefix = self._build_static_prefix(companion_id)
        semi_static_hot = canon_md.strip()

        dynamic_parts = [
            f"[Writing Workspace Target]\n- workspace_id: {workspace_id}\n- doc_name: {doc_name}"
        ]
        if context_before.strip():
            dynamic_parts.append(f"[Preceding Context]\n{context_before.strip()[-600:]}")
        if context_after.strip():
            dynamic_parts.append(f"[Following Context]\n{context_after.strip()[:600]}")
        if critic_report is not None:
            critic_lines = [
                "[Critic Deep Review Findings — Must Address]",
                f"- Summary: {critic_report.summary}",
            ]
            for idx, item in enumerate(critic_report.issues, start=1):
                critic_lines.append(
                    f"{idx}. [{item.dimension}/{item.severity}] {item.detail}"
                    + (f"（建议：{item.suggestion}）" if item.suggestion else "")
                )
            dynamic_parts.append("\n".join(critic_lines))
        dynamic_inject = "\n\n".join(dynamic_parts)

        user_prompt = (
            f"请严格按修改指令重写下面这段选中的正文，只返回修订后的正文文本，不要输出解释：\n\n"
            f"【修改指令】\n{eff_instruction}\n\n"
            f"【待修改选段】\n{cleaned_passage}"
        )
        user_msg = ChatMessage(role="user", content=user_prompt)

        static_tok = estimate_tokens(static_prefix)
        semi_tok = estimate_tokens(semi_static_hot)
        dyn_tok = estimate_tokens(dynamic_inject)
        rec_tok = estimate_tokens(user_prompt)
        bundle = ContextBundle(
            static_prefix=static_prefix,
            semi_static_hot=semi_static_hot,
            dynamic_inject=dynamic_inject,
            recent_window=[user_msg],
            token_report=TokenBudgetReport(
                static_prefix_tokens=static_tok,
                semi_static_hot_tokens=semi_tok,
                dynamic_inject_tokens=dyn_tok,
                recent_window_tokens=rec_tok,
                total_tokens=static_tok + semi_tok + dyn_tok + rec_tok,
            ),
        )

        chunks: list[str] = []
        async for ev in self.router.stream_chat("writing", bundle, tools=None):
            if ev.event_type == "delta" and ev.delta:
                chunks.append(ev.delta)
        llm_calls += 1

        raw_revised = "".join(chunks).strip()
        if raw_revised.startswith("[mock:writing]"):
            revised_text = _offline_mock_rewrite(cleaned_passage, eff_instruction, critic_report)
        else:
            revised_text = _clean_rewritten_output(raw_revised) or cleaned_passage

        custom_terms = self.bundle.extract_custom_terms(companion_id)
        diff_segments, diff_stats = compute_word_diff(
            cleaned_passage, revised_text, custom_terms=custom_terms
        )

        return RewriteResult(
            rewrite_id=f"rw_{uuid.uuid4().hex[:12]}",
            workspace_id=workspace_id,
            doc_name=doc_name,
            original_text=cleaned_passage,
            revised_text=revised_text,
            instruction=eff_instruction,
            deep_review=deep_review,
            llm_calls=llm_calls,
            critic_report=critic_report,
            diff_segments=diff_segments,
            diff_stats=diff_stats,
        )
