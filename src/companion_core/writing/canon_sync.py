"""Canon Sheet sync proposal extraction & human-confirmed write-back (strictly G2 isolated)."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.core.protocols import ModelRouter
from companion_core.core.types import ChatMessage
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine

logger = logging.getLogger(__name__)

_SECTION_HEADERS: dict[Literal["character", "location", "rule", "timeline"], str] = {
    "character": "## 主要人物（定稿）",
    "location": "## 舞台与地点",
    "rule": "## 已定稿规则与伏笔",
    "timeline": "## 时间线与事件",
}

_CHAR_PATTERN_RE = re.compile(
    r"(?:新人物|人物设定|人物|角色|主角|配角)[：:]\s*\*{0,2}([\u4e00-\u9fffA-Za-z0-9_]{2,16})\*{0,2}(?:[（(]([^）)]+)[）)])?[，,:：\s]*(.+)"
)
_BOLD_CHAR_RE = re.compile(
    r"^\s*(?:[-*]|\d+\.)?\s*\*\*([\u4e00-\u9fffA-Za-z0-9_]{2,16})\*\*(?:（([^）]+)）|\(([^)]+)\))?[：:]\s*(.+)$"
)
_LOC_PATTERN_RE = re.compile(
    r"(?:新地点|地点|舞台|场景)[：:]\s*[「『【]?([\u4e00-\u9fffA-Za-z0-9_·-]{2,20})[」』】]?[，,:：\s]*(.*)"
)
_LOC_PHRASE_RE = re.compile(
    r"(?:来到|前往|位于|躲在|设在|藏在)[「『]([\u4e00-\u9fffA-Za-z0-9_·-]{2,16})[」』]"
)
_RULE_PATTERN_RE = re.compile(
    r"(?:新规则|规则|设定|伏笔|禁忌|线索|约定|铁律)[：:]\s*(.+)"
)
_TIMELINE_PATTERN_RE = re.compile(
    r"(?:时间线|事件|年份|日期)[：:]\s*(.+)"
)

_CANON_SYNC_SYSTEM_PROMPT = (
    "你是小说设定集（canon_sheet.md）整理助手。\n"
    "请从给定对话记录或章节草稿中，抽取出尚未写入现有 `canon_sheet.md` 的"
    "新增人物、新地点、世界观规则/伏笔或关键时间线节点。\n"
    "严禁重复提取已有设定，也严禁写入任何现实生活用户隐私。\n"
    '严格输出 JSON：{"proposals": [{"category": "character|location|rule|timeline", '
    '"title": "条目名称（如人物名/地名/规则名）", "detail": "简洁准确的设定描述", '
    '"source_excerpt": "来源原句片段"}]}。'
)


class CanonEntryProposal(BaseModel):
    """Single candidate canon entry awaiting explicit user confirmation."""

    entry_id: str
    category: Literal["character", "location", "rule", "timeline"] = "rule"
    title: str
    detail: str
    section_hint: str = ""
    source_excerpt: str = ""
    already_in_canon: bool = False


class CanonSyncProposalResult(BaseModel):
    """Extracted canon proposals requiring user review before touching canon_sheet.md."""

    proposal_id: str
    workspace_id: str
    scope: str
    requires_confirmation: bool = True
    applied: bool = False
    proposals: list[CanonEntryProposal] = Field(default_factory=list)
    preview_markdown: str = ""
    existing_canon: str = ""
    llm_calls: int = 0


class CanonSyncApplyResult(BaseModel):
    """Result after user explicitly confirms writing selected entries to canon_sheet.md."""

    workspace_id: str
    scope: str
    applied: bool = True
    added_count: int = 0
    canon_sheet_md: str


class _LLMCanonItem(BaseModel):
    category: Literal["character", "location", "rule", "timeline"] = "rule"
    title: str
    detail: str
    source_excerpt: str = ""


class _LLMCanonSyncPayload(BaseModel):
    proposals: list[_LLMCanonItem] = Field(default_factory=list)


def _norm_key(text: str) -> str:
    return re.sub(r"[\s*_`「」『』【】（）():：，。,.]+", "", text).lower()


def _is_already_in_canon(title: str, detail: str, existing_canon: str) -> bool:
    if not existing_canon.strip():
        return False
    norm_canon = _norm_key(existing_canon)
    norm_title = _norm_key(title)
    norm_detail = _norm_key(detail)
    if norm_detail and norm_detail in norm_canon:
        return True
    # For named characters/locations, treat exact title + partial detail match as duplicate
    return bool(
        norm_title
        and len(norm_title) >= 2
        and norm_title in norm_canon
        and (not norm_detail or norm_detail[:8] in norm_canon)
    )


def heuristic_extract_canon_proposals(
    combined_text: str,
    existing_canon: str,
) -> list[CanonEntryProposal]:
    """Deterministic fallback extractor for characters, locations, rules, and timeline points."""
    proposals: list[CanonEntryProposal] = []
    seen_titles: set[str] = set()

    def _add(
        category: Literal["character", "location", "rule", "timeline"],
        title: str,
        detail: str,
        excerpt: str,
    ) -> None:
        clean_title = title.strip(" *`「」『』【】：:")
        clean_detail = detail.strip()
        if not clean_title or not clean_detail:
            return
        dedup = f"{category}:{_norm_key(clean_title)}"
        if dedup in seen_titles:
            return
        if _is_already_in_canon(clean_title, clean_detail, existing_canon):
            return
        seen_titles.add(dedup)
        proposals.append(
            CanonEntryProposal(
                entry_id=f"canon_{uuid.uuid4().hex[:8]}",
                category=category,
                title=clean_title,
                detail=clean_detail,
                section_hint=_SECTION_HEADERS[category],
                source_excerpt=excerpt.strip()[:140],
                already_in_canon=False,
            )
        )

    for raw_line in combined_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        m_bold = _BOLD_CHAR_RE.match(line)
        if m_bold:
            name = m_bold.group(1)
            paren = (m_bold.group(2) or m_bold.group(3) or "").strip()
            body = m_bold.group(4).strip()
            full_detail = f"（{paren}）{body}" if paren else body
            _add("character", name, full_detail, line)
            continue

        m_char = _CHAR_PATTERN_RE.search(line)
        if m_char:
            name = m_char.group(1)
            paren = (m_char.group(2) or "").strip()
            body = m_char.group(3).strip()
            full_detail = f"（{paren}）{body}" if paren else body
            _add("character", name, full_detail, line)
            continue

        m_loc = _LOC_PATTERN_RE.search(line)
        if m_loc:
            loc_name = m_loc.group(1)
            loc_detail = m_loc.group(2).strip() or line
            _add("location", loc_name, loc_detail, line)
            continue

        m_rule = _RULE_PATTERN_RE.search(line)
        if m_rule:
            body = m_rule.group(1).strip()
            short_title = re.split(r"[，,。；：]", body)[0][:24] or "新增规则"
            _add("rule", short_title, body, line)
            continue

        m_time = _TIMELINE_PATTERN_RE.search(line)
        if m_time:
            body = m_time.group(1).strip()
            short_title = re.split(r"[，,。；：]", body)[0][:24] or "时间节点"
            _add("timeline", short_title, body, line)
            continue

        for m_lp in _LOC_PHRASE_RE.finditer(line):
            loc_name = m_lp.group(1)
            _add("location", loc_name, line, line)

    return proposals


def format_proposal_bullet(item: CanonEntryProposal) -> str:
    """Format a CanonEntryProposal into a clean canon_sheet.md bullet line."""
    if item.category == "character":
        detail = item.detail.strip()
        if detail.startswith(("（", "(")):
            return f"- **{item.title}**{detail}"
        return f"- **{item.title}**：{detail}"
    if item.category == "location":
        return f"- **{item.title}**：{item.detail.strip()}"
    if item.title and item.title not in item.detail:
        return f"- **{item.title}**：{item.detail.strip()}"
    return f"- {item.detail.strip()}"


def merge_canon_markdown(existing_canon: str, items: list[CanonEntryProposal]) -> tuple[str, int]:
    """Merge confirmed proposals cleanly into `canon_sheet.md` under appropriate sections."""
    if not items:
        return existing_canon, 0

    base = existing_canon.rstrip()
    if not base:
        base = "# Canon Sheet — 故事定稿设定集\n"

    lines = base.splitlines()
    added = 0

    for item in items:
        if _is_already_in_canon(item.title, item.detail, "\n".join(lines)):
            continue
        header = item.section_hint.strip() or _SECTION_HEADERS[item.category]
        bullet = format_proposal_bullet(item)

        header_idx = next(
            (i for i, ln in enumerate(lines) if ln.strip() == header),
            None,
        )
        if header_idx is None:
            # Also match prefix (e.g. "## 主要人物" matches "## 主要人物（定稿）")
            prefix = header.split("（", 1)[0].strip()
            header_idx = next(
                (i for i, ln in enumerate(lines) if ln.strip().startswith(prefix)),
                None,
            )

        if header_idx is not None:
            insert_at = header_idx + 1
            while insert_at < len(lines) and not lines[insert_at].strip().startswith("## "):
                insert_at += 1
            # Back up past trailing blank lines inside this section
            while insert_at > header_idx + 1 and lines[insert_at - 1].strip() == "":
                insert_at -= 1
            lines.insert(insert_at, bullet)
        else:
            if lines and lines[-1].strip() != "":
                lines.append("")
            lines.append(header)
            lines.append(bullet)
        added += 1

    return "\n".join(lines).rstrip() + "\n", added


class CanonSyncEngine:
    """Two-step canon_sheet.md sync: propose from workspace context -> confirm write-back."""

    def __init__(
        self,
        bundle: SoulBundleManager,
        memory: LocalMemoryEngine,
        router: ModelRouter,
    ) -> None:
        self.bundle = bundle
        self.memory = memory
        self.router = router

    async def propose(
        self,
        companion_id: str,
        workspace_id: str,
        *,
        doc_name: str | None = None,
        source_text: str = "",
        session_id: str = "main_desktop",
        include_recent_chat: bool = True,
    ) -> CanonSyncProposalResult:
        """Extract candidate canon updates strictly from workspace scope (never mutates disk)."""
        scope = f"workspace:{workspace_id}"
        existing_canon = self.bundle.read_workspace_doc(
            companion_id, workspace_id, "canon_sheet.md"
        )

        source_parts: list[str] = []
        if source_text.strip():
            source_parts.append(source_text.strip())
        if doc_name and doc_name.strip() and doc_name.strip() != "canon_sheet.md":
            self.bundle.resolve_workspace_file(companion_id, workspace_id, doc_name.strip())
            doc_body = self.bundle.read_workspace_doc(
                companion_id, workspace_id, doc_name.strip()
            )
            if doc_body.strip():
                source_parts.append(doc_body.strip())

        if include_recent_chat:
            # Strictly read ONLY workspace-scoped messages (G2 isolation)
            store = self.memory.get_store(companion_id)
            active_nodes = await asyncio.to_thread(store.get_active_path, session_id, scope)
            if active_nodes:
                chat_lines = [
                    f"{n.role}: {n.content}"
                    for n in active_nodes[-10:]
                    if n.content.strip()
                ]
                if chat_lines:
                    source_parts.append("\n".join(chat_lines))
            else:
                recent_raw = await self.memory.get_recent_messages(
                    companion_id, scope=scope, session_id=session_id, limit=10
                )
                if recent_raw:
                    source_parts.append(
                        "\n".join(f"{m.role}: {m.content}" for m in recent_raw if m.content.strip())
                    )

        combined = "\n\n".join(part for part in source_parts if part.strip())
        if not combined:
            return CanonSyncProposalResult(
                proposal_id=f"cprop_{uuid.uuid4().hex[:10]}",
                workspace_id=workspace_id,
                scope=scope,
                requires_confirmation=True,
                applied=False,
                proposals=[],
                preview_markdown="",
                existing_canon=existing_canon,
                llm_calls=0,
            )

        proposals: list[CanonEntryProposal] = []
        llm_calls = 0
        messages = [
            ChatMessage(role="system", content=_CANON_SYNC_SYSTEM_PROMPT),
            ChatMessage(
                role="user",
                content=(
                    f"[Existing canon_sheet.md]\n{existing_canon.strip() or '(空)'}\n\n"
                    f"[Workspace Chat & Draft Material]\n{combined}"
                ),
            ),
        ]
        try:
            llm_calls = 1
            parsed = await self.router.complete_json("writing", messages, _LLMCanonSyncPayload)
            for item in parsed.proposals:
                if not item.title.strip() or not item.detail.strip():
                    continue
                dup = _is_already_in_canon(item.title, item.detail, existing_canon)
                proposals.append(
                    CanonEntryProposal(
                        entry_id=f"canon_{uuid.uuid4().hex[:8]}",
                        category=item.category,
                        title=item.title.strip(),
                        detail=item.detail.strip(),
                        section_hint=_SECTION_HEADERS[item.category],
                        source_excerpt=item.source_excerpt.strip()[:140],
                        already_in_canon=dup,
                    )
                )
        except Exception as exc:
            logger.warning("LLM canon_sync extraction failed (%s); using heuristic fallback.", exc)

        if not proposals:
            proposals = heuristic_extract_canon_proposals(combined, existing_canon)

        active_proposals = [p for p in proposals if not p.already_in_canon]
        preview_md, _ = merge_canon_markdown(existing_canon, active_proposals)

        return CanonSyncProposalResult(
            proposal_id=f"cprop_{uuid.uuid4().hex[:10]}",
            workspace_id=workspace_id,
            scope=scope,
            requires_confirmation=True,
            applied=False,
            proposals=active_proposals,
            preview_markdown=preview_md,
            existing_canon=existing_canon,
            llm_calls=llm_calls,
        )

    async def confirm_and_apply(
        self,
        companion_id: str,
        workspace_id: str,
        proposals: list[CanonEntryProposal],
        *,
        confirmed: bool = False,
    ) -> CanonSyncApplyResult:
        """Persist user-confirmed proposals strictly to `workspace/<ws_id>/canon_sheet.md`."""
        if not confirmed:
            raise ValueError(
                "Explicit user confirmation (confirmed=true) is required to write canon_sheet.md."
            )
        scope = f"workspace:{workspace_id}"
        existing_canon = self.bundle.read_workspace_doc(
            companion_id, workspace_id, "canon_sheet.md"
        )
        merged_md, added_count = merge_canon_markdown(existing_canon, proposals)
        self.bundle.write_workspace_doc(companion_id, workspace_id, "canon_sheet.md", merged_md)

        # Refresh Jieba dictionary terms from workspace canon without touching USER.md/MEMORY.md
        terms = self.bundle.extract_custom_terms(companion_id)
        if terms:
            self.memory.register_custom_terms(companion_id, terms)

        return CanonSyncApplyResult(
            workspace_id=workspace_id,
            scope=scope,
            applied=True,
            added_count=added_count,
            canon_sheet_md=merged_md,
        )
