"""Conversational guided character creation flow (docs/01 section 6.1)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.memory.bundle import SoulBundleManager
from companion_core.safety.sandbox import validate_identifier

CreationStep = Literal[
    "identity",
    "personality",
    "voice_style",
    "user_boundaries",
    "review",
    "committed",
]


class CreationDraft(BaseModel):
    """Generated Markdown drafts ready for user review before commit."""

    companion_id: str
    display_name: str
    soul_md: str
    voice_anchors_md: str
    user_md: str


class CreationSession(BaseModel):
    """Stateful guided conversation session for creating a new companion."""

    session_id: str
    step: CreationStep = "identity"
    companion_id: str = ""
    display_name: str = ""
    personality_summary: str = ""
    voice_style: str = ""
    user_boundaries: str = ""
    draft: CreationDraft | None = None
    prompt_to_user: str = ""
    history: list[dict[str, str]] = Field(default_factory=list)


class ConversationalCharacterCreator:
    """Guides users through creating a Soul Bundle via short interactive prompts."""

    def __init__(self) -> None:
        self._sessions: dict[str, CreationSession] = {}

    def start_session(self, companion_id: str | None = None) -> CreationSession:
        session_id = f"create_{uuid.uuid4().hex[:10]}"
        valid_id = validate_identifier(companion_id, label="companion_id") if companion_id else ""
        session = CreationSession(
            session_id=session_id,
            step="identity",
            companion_id=valid_id,
            prompt_to_user="你想给这位伴侣起什么名字？（可同时说明你们的关系定位，例如朋友、室友、创作搭档）",
        )
        self._sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> CreationSession:
        if session_id not in self._sessions:
            raise KeyError(f"Creation session not found: {session_id!r}")
        return self._sessions[session_id]

    def build_draft(
        self,
        *,
        companion_id: str,
        display_name: str,
        personality_summary: str,
        voice_style: str,
        user_boundaries: str = "",
    ) -> CreationDraft:
        valid_id = validate_identifier(companion_id, label="companion_id")
        clean_name = display_name.strip() or valid_id
        traits = personality_summary.strip() or "温和真诚、有陪伴连贯性、说话自然不端着。"
        style = voice_style.strip() or "自然口语，短句回复，像熟人微信聊天。"
        boundaries = user_boundaries.strip() or "喜欢自然直接的沟通，不需要长篇大道理。"

        soul_md = (
            f"# SOUL — {clean_name}\n\n"
            f"## 身份与性格\n"
            f"- 名字：{clean_name}\n"
            f"- 核心特质：{traits}\n\n"
            f"## 表达原则\n"
            f"- 说话风格：{style}\n"
            f"- 以用户的经历与感受为中心，避免三段式总结、客服套话与动作括号溢出。\n"
        )
        voice_anchors_md = (
            f"# Voice Anchors（口语风格锚点）\n\n"
            f"- 用户：今天忙完终于能坐下来喘口气了。\n"
            f"  {clean_name}：辛苦啦，先喝口水歇会儿，今天最累的是哪件事呀？\n"
            f"- 用户：有点拿不准明天要不要去。\n"
            f"  {clean_name}：别急着逼自己做决定，你心里其实更偏向哪一边？\n"
            f"- 风格提示：{style}\n"
        )
        user_md = (
            "# USER — 用户档案与相处契约\n\n"
            "## 基础信息\n"
            "- 称呼：用户\n\n"
            "## 偏好与雷区\n"
            f"- {boundaries}\n"
        )
        return CreationDraft(
            companion_id=valid_id,
            display_name=clean_name,
            soul_md=soul_md,
            voice_anchors_md=voice_anchors_md,
            user_md=user_md,
        )

    def advance(self, session_id: str, user_reply: str) -> CreationSession:
        """Advance the guided creation flow by one step."""
        session = self.get_session(session_id)
        cleaned = user_reply.strip()
        if not cleaned:
            return session
        session.history.append({"step": session.step, "input": cleaned})

        if session.step == "identity":
            session.display_name = cleaned.splitlines()[0][:40]
            if not session.companion_id:
                ascii_part = "".join(
                    ch if ch.isalnum() or ch in "_-" else "_"
                    for ch in session.display_name
                )
                ascii_part = ascii_part.strip("_-").lower()
                session.companion_id = (
                    ascii_part
                    if ascii_part and ascii_part[0].isalnum()
                    else f"char_{uuid.uuid4().hex[:6]}"
                )
            session.step = "personality"
            session.prompt_to_user = (
                f"记住了，叫 {session.display_name}。你希望 ta 是什么性格？"
                "（比如温柔松弛、嘴硬心软、理性吐槽等）"
            )
        elif session.step == "personality":
            session.personality_summary = cleaned
            session.step = "voice_style"
            session.prompt_to_user = (
                "ta 平时发消息是什么风格？（比如短句微信感、带点调侃、少用感叹号等）"
            )
        elif session.step == "voice_style":
            session.voice_style = cleaned
            session.step = "user_boundaries"
            session.prompt_to_user = (
                "最后，你在相处上有什么偏好或雷区？（比如怎么称呼你、讨厌被说教等）"
            )
        elif session.step == "user_boundaries":
            session.user_boundaries = cleaned
            session.draft = self.build_draft(
                companion_id=session.companion_id,
                display_name=session.display_name,
                personality_summary=session.personality_summary,
                voice_style=session.voice_style,
                user_boundaries=session.user_boundaries,
            )
            session.step = "review"
            session.prompt_to_user = (
                "已生成 SOUL.md、voice_anchors.md 与 USER.md 草案，请审阅并确认创建。"
            )
        return session

    def confirm_and_commit(
        self,
        session_id: str,
        bundle: SoulBundleManager,
        *,
        companion_id_override: str | None = None,
        overwrite: bool = False,
    ) -> CreationDraft:
        """Commit reviewed drafts into a real Portable Soul Bundle."""
        session = self.get_session(session_id)
        if session.draft is None:
            fallback_id = (
                companion_id_override
                or session.companion_id
                or f"char_{uuid.uuid4().hex[:6]}"
            )
            session.draft = self.build_draft(
                companion_id=fallback_id,
                display_name=session.display_name or "Companion",
                personality_summary=session.personality_summary,
                voice_style=session.voice_style,
                user_boundaries=session.user_boundaries,
            )
        elif companion_id_override:
            session.draft.companion_id = validate_identifier(
                companion_id_override, label="companion_id"
            )

        draft = session.draft
        bundle.init_companion(
            draft.companion_id,
            display_name=draft.display_name,
            soul_md=draft.soul_md,
            user_md=draft.user_md,
            voice_anchors_md=draft.voice_anchors_md,
            overwrite=overwrite,
        )
        session.step = "committed"
        return draft
