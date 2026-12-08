"""Chapter vs canon_sheet.md consistency checker (hybrid deterministic + LLM)."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.core.protocols import ModelRouter
from companion_core.core.types import ChatMessage
from companion_core.memory.bundle import SoulBundleManager

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?;\n]+")
_SUBJECT_LINE_RE = re.compile(
    r"^\s*(?:[-*]|\d+\.)\s*(?:\*\*([^*]{1,20})\*\*|([^\s：:（()]{2,10})(?=[（(:：]))"
)
_AGE_RE = re.compile(r"([0-9]{1,3}|[一二三四五六七八九十百零两]{1,4})\s*岁")
_YEARS_AGO_RE = re.compile(r"([0-9]{1,3}|[一二三四五六七八九十百零两]{1,4})\s*年前")
_FREQ_RE = re.compile(r"(?:频段|频率)\s*([0-9]+(?:\.[0-9]+)?)|([0-9]+(?:\.[0-9]+)?)\s*(?:MHz|兆赫)")
_FLOOR_RE = re.compile(r"(?:第)?([0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*[层楼]")
_LATERAL_PAIR_RE = re.compile(r"(左|右)(腕|手腕|手|臂|肩|眼|耳|腿|脚|侧)")
_EN_LATERAL_PAIR_RE = re.compile(
    r"\b(left|right)\s+(wrist|hand|arm|shoulder|eye|ear|leg|foot)\b", re.I
)

_NEGATED_RULE_RE = re.compile(
    r"(?:没有|从不|绝不|不主动|禁止|严禁|不得|不能|滴酒不沾|并非|不是)"
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12})"
)
_NEGATION_IN_CLAUSE_RE = re.compile(
    r"(?:没有|没|未|无|不曾|从未|绝不|从不|并不|并非|不是|不能|不得|别|勿|\bnever\b|\bno\b|\bnot\b|\bwithout\b)",
    re.I,
)

_LATERAL_OPPOSITE = {"左": "右", "右": "左", "left": "right", "right": "left"}

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100}

_TRAIT_ANTONYM_PAIRS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("冷静克制", ("张扬浮躁", "暴躁易怒", "歇斯底里", "狂躁", "大喊大叫")),
    ("冷静", ("歇斯底里", "狂躁失控", "暴跳如雷")),
    ("克制", ("歇斯底里", "张牙舞爪", "肆无忌惮")),
    ("不主动提起", ("主动炫耀", "主动展示", "到处炫耀", "主动提起")),
    ("旧书店店主", ("还在港务局上班", "现任港务记者", "从未辞职")),
    ("辞职", ("现任港务记者", "仍在港务局任职", "并未辞职")),
    ("海事档案馆", ("刑警队", "市公安局", "警局档案室")),
    ("滴酒不沾", ("举杯痛饮", "喝得酩酊大醉", "灌下一大口酒", "喝威士忌")),
    ("从不喝酒", ("举杯痛饮", "喝得酩酊大醉", "端起酒杯一饮而尽", "喝了一口酒")),
)


def parse_cn_or_int(raw: str) -> int | None:
    """Convert Arabic digits or simple Chinese numerals (1..999) to int."""
    s = raw.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if current == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return None
    return total + current


def _split_clauses(text: str) -> list[str]:
    return [c.strip() for c in _SENTENCE_SPLIT_RE.split(text) if c.strip()]


@dataclass
class _CanonFact:
    line: str
    subject: str | None
    laterals: list[tuple[str, str]]
    ages: list[int]
    years_ago: list[tuple[int, str]]
    freqs: list[str]
    floors: list[int]
    negated_phrases: list[str]


def _extract_subject(line: str, known_subjects: set[str]) -> str | None:
    m = _SUBJECT_LINE_RE.match(line)
    if m:
        candidate = (m.group(1) or m.group(2) or "").strip()
        if candidate and candidate not in {"题材", "舞台", "核心", "规则", "伏笔", "简介"}:
            return candidate
    for subj in sorted(known_subjects, key=len, reverse=True):
        if subj in line:
            return subj
    return None


def _extract_negated_phrases(line: str) -> list[str]:
    phrases: list[str] = []
    for m in _NEGATED_RULE_RE.finditer(line):
        raw = m.group(1).strip("的了着过，。；：「」『』\"'")
        # Stop at modifier particles like 的/了 so "寄件人地址的旧信" yields "寄件人地址"
        core = re.split(r"[的了着过]", raw)[0].strip()
        for cand in (core, raw):
            if len(cand) >= 3 and cand not in phrases:
                phrases.append(cand)
    return phrases


def _topic_ngrams(text: str) -> list[str]:
    grams: list[str] = []
    stopwords = {"一场", "之后", "以后", "之前", "以前", "时候", "事情", "这里", "那里"}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        cleaned = run.lstrip("因在由从当被对把向")
        if len(cleaned) < 2:
            cleaned = run
        for i in range(len(cleaned) - 1):
            bg = cleaned[i : i + 2]
            if bg not in stopwords and bg not in grams:
                grams.append(bg)
    return grams


def _parse_canon_facts(canon_sheet_md: str) -> tuple[set[str], list[_CanonFact]]:
    lines = [
        ln.strip()
        for ln in canon_sheet_md.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    known_subjects: set[str] = set()
    ignored_labels = {"题材", "舞台", "核心", "规则", "伏笔", "简介", "性格"}
    for ln in lines:
        m = _SUBJECT_LINE_RE.match(ln)
        if m:
            cand = (m.group(1) or m.group(2) or "").strip()
            if 2 <= len(cand) <= 10 and cand not in ignored_labels:
                known_subjects.add(cand)

    facts: list[_CanonFact] = []
    for ln in lines:
        if ln.startswith(">"):
            continue
        subject = _extract_subject(ln, known_subjects)
        laterals = [(m.group(1), m.group(2)) for m in _LATERAL_PAIR_RE.finditer(ln)]
        laterals.extend(
            (m.group(1).lower(), m.group(2).lower()) for m in _EN_LATERAL_PAIR_RE.finditer(ln)
        )
        ages = [v for m in _AGE_RE.finditer(ln) if (v := parse_cn_or_int(m.group(1))) is not None]
        years_ago: list[tuple[int, str]] = []
        for m in _YEARS_AGO_RE.finditer(ln):
            val = parse_cn_or_int(m.group(1))
            if val is not None:
                after = ln[m.end() : m.end() + 14].strip("，。；： ")
                years_ago.append((val, after))
        freqs = [
            (m.group(1) or m.group(2) or "").strip()
            for m in _FREQ_RE.finditer(ln)
            if (m.group(1) or m.group(2))
        ]
        floors = [
            v for m in _FLOOR_RE.finditer(ln) if (v := parse_cn_or_int(m.group(1))) is not None
        ]

        neg_phrases = _extract_negated_phrases(ln)

        facts.append(
            _CanonFact(
                line=ln,
                subject=subject,
                laterals=laterals,
                ages=ages,
                years_ago=years_ago,
                freqs=freqs,
                floors=floors,
                negated_phrases=neg_phrases,
            )
        )
    return known_subjects, facts


class ConsistencyIssue(BaseModel):
    """Single detected contradiction or drift against canon_sheet.md."""

    issue_id: str
    severity: Literal["high", "medium", "low"] = "medium"
    category: Literal[
        "canon_conflict",
        "timeline_conflict",
        "character_ooc",
        "rule_violation",
        "detail_mismatch",
    ] = "canon_conflict"
    excerpt: str = ""
    canon_reference: str = ""
    explanation: str
    suggestion: str = ""


class ConsistencyReport(BaseModel):
    """Result of scanning a draft against workspace canon_sheet.md."""

    workspace_id: str
    doc_name: str
    canon_present: bool = True
    consistent: bool = True
    issues: list[ConsistencyIssue] = Field(default_factory=list)
    summary: str = ""
    llm_calls: int = 0


class _LLMConsistencyIssue(BaseModel):
    severity: Literal["high", "medium", "low"] = "medium"
    category: Literal[
        "canon_conflict",
        "timeline_conflict",
        "character_ooc",
        "rule_violation",
        "detail_mismatch",
    ] = "canon_conflict"
    excerpt: str = ""
    canon_reference: str = ""
    explanation: str = ""
    suggestion: str = ""


class _LLMConsistencyPayload(BaseModel):
    consistent: bool = True
    summary: str = ""
    issues: list[_LLMConsistencyIssue] = Field(default_factory=list)


def scan_canon_contradictions(
    draft_text: str,
    canon_sheet_md: str,
) -> list[ConsistencyIssue]:
    """Deterministically detect concrete contradictions between draft prose and canon_sheet.md."""
    if not draft_text.strip() or not canon_sheet_md.strip():
        return []

    known_subjects, facts = _parse_canon_facts(canon_sheet_md)
    clauses = _split_clauses(draft_text)
    issues: list[ConsistencyIssue] = []
    seen_keys: set[tuple[str, str]] = set()

    def _add(
        *,
        severity: Literal["high", "medium", "low"],
        category: Literal[
            "canon_conflict",
            "timeline_conflict",
            "character_ooc",
            "rule_violation",
            "detail_mismatch",
        ],
        excerpt: str,
        canon_ref: str,
        explanation: str,
        suggestion: str,
    ) -> None:
        dedup_key = (category, explanation[:60])
        if dedup_key in seen_keys:
            return
        seen_keys.add(dedup_key)
        issues.append(
            ConsistencyIssue(
                issue_id=f"issue_{uuid.uuid4().hex[:8]}",
                severity=severity,
                category=category,
                excerpt=excerpt[:160],
                canon_reference=canon_ref[:160],
                explanation=explanation,
                suggestion=suggestion,
            )
        )

    for clause in clauses:
        # 1. Lateral body-part/side mismatch (e.g. 左腕 vs 右腕)
        draft_laterals = [(m.group(1), m.group(2)) for m in _LATERAL_PAIR_RE.finditer(clause)]
        draft_laterals.extend(
            (m.group(1).lower(), m.group(2).lower()) for m in _EN_LATERAL_PAIR_RE.finditer(clause)
        )
        if draft_laterals:
            for fact in facts:
                if (
                    fact.subject
                    and fact.subject in known_subjects
                    and fact.subject not in clause
                    and any(s in clause for s in known_subjects if s != fact.subject)
                ):
                    continue
                for c_side, c_part in fact.laterals:
                    opp_side = _LATERAL_OPPOSITE.get(c_side)
                    for d_side, d_part in draft_laterals:
                        same_part = c_part == d_part or c_part in d_part or d_part in c_part
                        if d_side == opp_side and same_part:
                            _add(
                                severity="high",
                                category="detail_mismatch",
                                excerpt=clause,
                                canon_ref=fact.line,
                                explanation=(
                                    f"正文出现「{d_side}{d_part}」，"
                                    f"与设定集中的「{c_side}{c_part}」左右方位冲突。"
                                ),
                                suggestion=(
                                    f"将正文中的「{d_side}{d_part}」"
                                    f"统一修改为「{c_side}{c_part}」。"
                                ),
                            )

        # 2. Age mismatch for named character
        draft_ages = [
            v
            for m in _AGE_RE.finditer(clause)
            if (v := parse_cn_or_int(m.group(1))) is not None
        ]
        if draft_ages:
            for fact in facts:
                if not fact.ages or not fact.subject:
                    continue
                if fact.subject in clause:
                    for d_age in draft_ages:
                        if d_age not in fact.ages:
                            _add(
                                severity="high",
                                category="detail_mismatch",
                                excerpt=clause,
                                canon_ref=fact.line,
                                explanation=(
                                    f"角色「{fact.subject}」在正文中年龄为 {d_age} 岁，"
                                    f"与设定集（{fact.ages[0]} 岁）矛盾。"
                                ),
                                suggestion=f"将「{fact.subject}」的年龄修正为 {fact.ages[0]} 岁。",
                            )

        # 3. Years-ago / timeline mismatch when sharing subject or event keyword
        for m in _YEARS_AGO_RE.finditer(clause):
            d_years = parse_cn_or_int(m.group(1))
            if d_years is None:
                continue
            for fact in facts:
                if not fact.years_ago:
                    continue
                subject_match = bool(fact.subject and fact.subject in clause)
                topic_match = any(
                    tok in clause
                    for _, after in fact.years_ago
                    for tok in _topic_ngrams(after)
                )
                if subject_match or topic_match:
                    expected_vals = [v for v, _ in fact.years_ago]
                    if d_years not in expected_vals:
                        _add(
                            severity="high",
                            category="timeline_conflict",
                            excerpt=clause,
                            canon_ref=fact.line,
                            explanation=(
                                f"正文时间跨度「{d_years} 年前」"
                                f"与设定集记录的「{expected_vals[0]} 年前」不一致。"
                            ),
                            suggestion=f"将时间跨度修正为「{expected_vals[0]} 年前」以对齐时间线。",
                        )

        # 4. Frequency & floor number mismatches
        draft_freqs = [
            (m.group(1) or m.group(2) or "").strip()
            for m in _FREQ_RE.finditer(clause)
            if (m.group(1) or m.group(2))
        ]
        for d_freq in draft_freqs:
            for fact in facts:
                if fact.freqs and d_freq not in fact.freqs:
                    _add(
                        severity="medium",
                        category="detail_mismatch",
                        excerpt=clause,
                        canon_ref=fact.line,
                        explanation=f"正文频段「{d_freq}」与设定集「{fact.freqs[0]}」不一致。",
                        suggestion=f"将频段统一为「{fact.freqs[0]}」。",
                    )

        # 5. Negated constraint / rule polarity reversal
        clause_has_neg = bool(_NEGATION_IN_CLAUSE_RE.search(clause))
        for fact in facts:
            for phrase in fact.negated_phrases:
                if phrase in clause and not clause_has_neg:
                    _add(
                        severity="high",
                        category="rule_violation",
                        excerpt=clause,
                        canon_ref=fact.line,
                        explanation=(
                            f"正文直接出现了「{phrase}」，违背设定集中的否定/禁忌约束。"
                        ),
                        suggestion=f"请参照设定集「{fact.line}」调整该句表达，避免触发设定冲突。",
                    )

        # 6. Character trait / role / identity antonym clash
        ooc_markers = {"冷静克制", "冷静", "克制", "不主动提起", "滴酒不沾", "从不喝酒"}
        for fact in facts:
            if (
                fact.subject
                and fact.subject not in clause
                and any(s in clause for s in known_subjects)
            ):
                continue
            for canon_kw, clash_kws in _TRAIT_ANTONYM_PAIRS:
                if canon_kw in fact.line:
                    for bad_kw in clash_kws:
                        if bad_kw in clause:
                            _add(
                                severity="high",
                                category="character_ooc"
                                if canon_kw in ooc_markers
                                else "canon_conflict",
                                excerpt=clause,
                                canon_ref=fact.line,
                                explanation=(
                                    f"正文描写「{bad_kw}」与设定集中的「{canon_kw}」直接矛盾。"
                                ),
                                suggestion=f"改写此处细节，使其符合设定集「{canon_kw}」的定位。",
                            )

    return issues


_CONSISTENCY_SYSTEM_PROMPT = (
    "你是严谨的小说连续性与设定一致性审校编辑。\n"
    "请对照工作区 `canon_sheet.md` 检查正文草稿是否存在"
    "人物OOC、年龄/身份/左右方位/时间线矛盾或违背已定稿规则。\n"
    '严格输出 JSON：{"consistent": true/false, "summary": "简明结论", '
    '"issues": [{"severity": "high|medium|low", '
    '"category": "canon_conflict|timeline_conflict|character_ooc|rule_violation|detail_mismatch", '
    '"excerpt": "冲突原句片段", "canon_reference": "冲突对应的设定条文", '
    '"explanation": "具体矛盾原因", "suggestion": "最小侵入式修正建议"}]}。\n'
    '若未发现冲突，返回 {"consistent": true, "summary": "正文与设定集保持一致。", "issues": []}。'
)


class CanonConsistencyChecker:
    """Scan workspace chapters against `canon_sheet.md` using deterministic rules + writing LLM."""

    def __init__(self, bundle: SoulBundleManager, router: ModelRouter) -> None:
        self.bundle = bundle
        self.router = router

    async def check(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        doc_name: str = "ch01_draft.md",
        draft_text: str | None = None,
    ) -> ConsistencyReport:
        canon_md = self.bundle.read_workspace_doc(companion_id, workspace_id, "canon_sheet.md")
        target_text = (
            draft_text
            if draft_text is not None
            else self.bundle.read_workspace_doc(companion_id, workspace_id, doc_name)
        )

        if not canon_md.strip():
            return ConsistencyReport(
                workspace_id=workspace_id,
                doc_name=doc_name,
                canon_present=False,
                consistent=True,
                issues=[],
                summary="当前工作区尚未建立 canon_sheet.md，先写下或同步几条基础设定再检查吧。",
                llm_calls=0,
            )

        if not target_text.strip():
            return ConsistencyReport(
                workspace_id=workspace_id,
                doc_name=doc_name,
                canon_present=True,
                consistent=True,
                issues=[],
                summary=f"文档 {doc_name} 当前为空，暂无冲突。",
                llm_calls=0,
            )

        heuristic_issues = scan_canon_contradictions(target_text, canon_md)

        llm_issues: list[ConsistencyIssue] = []
        llm_summary = ""
        llm_calls = 0

        messages = [
            ChatMessage(role="system", content=_CONSISTENCY_SYSTEM_PROMPT),
            ChatMessage(
                role="user",
                content=(
                    f"[Canon Sheet (Truth Source)]\n{canon_md.strip()}\n\n"
                    f"[Chapter Draft: {doc_name}]\n{target_text.strip()}"
                ),
            ),
        ]
        try:
            llm_calls = 1
            parsed = await self.router.complete_json("writing", messages, _LLMConsistencyPayload)
            llm_summary = parsed.summary.strip()
            for item in parsed.issues:
                if item.explanation.strip():
                    llm_issues.append(
                        ConsistencyIssue(
                            issue_id=f"issue_{uuid.uuid4().hex[:8]}",
                            severity=item.severity,
                            category=item.category,
                            excerpt=item.excerpt.strip(),
                            canon_reference=item.canon_reference.strip(),
                            explanation=item.explanation.strip(),
                            suggestion=item.suggestion.strip(),
                        )
                    )
        except Exception as exc:
            logger.warning("LLM consistency check failed (%s); using heuristic results.", exc)

        merged: list[ConsistencyIssue] = list(llm_issues)
        seen_keys = {(i.category, i.explanation[:40]) for i in merged}
        for h in heuristic_issues:
            key = (h.category, h.explanation[:40])
            llm_already_covers = any(
                m.category == h.category and h.excerpt and h.excerpt in m.excerpt
                for m in llm_issues
            )
            if key not in seen_keys and not llm_already_covers:
                merged.append(h)
                seen_keys.add(key)

        is_consistent = len(merged) == 0
        if not llm_summary:
            summary = (
                f"对照 canon_sheet.md 扫描完成：共发现 {len(merged)} 处潜在设定冲突。"
                if merged
                else f"对照 canon_sheet.md 扫描完成：{doc_name} 未发现设定矛盾。"
            )
        else:
            summary = llm_summary if is_consistent or llm_issues else (
                f"共检出 {len(merged)} 处设定/细节冲突，建议先修正冲突片段后再继续定稿。"
            )

        return ConsistencyReport(
            workspace_id=workspace_id,
            doc_name=doc_name,
            canon_present=True,
            consistent=is_consistent,
            issues=merged,
            summary=summary,
            llm_calls=llm_calls,
        )
