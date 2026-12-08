"""Official builtin presets and local file-backed PresetManager."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from companion_core.core.types import InteractionMode
from companion_core.presets.schema import ModeName, PresetBundle, PresetEntry, PresetSamplingParams
from companion_core.presets.st_importer import PresetImportError, parse_st_preset_bytes
from companion_core.safety.sandbox import resolve_sandboxed_path, validate_identifier

DEFAULT_MODE_PRESETS: dict[ModeName, str] = {
    "chat": "companion_natural",
    "rp": "theater_narrative",
    "writing": "writing_coauthor",
}


def build_builtin_presets() -> dict[str, PresetBundle]:
    """Return the 3 official neutral, high-quality builtin presets."""
    companion_natural = PresetBundle(
        preset_id="companion_natural",
        name="自然陪伴（默认）",
        description="用户中心、工具真实性、去 AI 味、微信口语短句与隐式时间差承接。",
        source="builtin",
        default_for_mode="chat",
        take_over_framework=True,
        merge_assistant_prefill=True,
        strip_cot_tags=True,
        sampling=PresetSamplingParams(temperature=0.75),
        entries=[
            PresetEntry(
                entry_id="user_centric_core",
                name="用户中心与工具真实性",
                role="system",
                placement="static_prefix",
                order=10,
                enabled=True,
                mode_scope=["chat"],
                category="core",
                content=(
                    "[Framework Rules — Companion Natural]\n"
                    "- 始终以{{user}}的经历、情绪与当下节奏为中心，不要喧宾夺主。\n"
                    "- 绝不编造未收到成功回执的外部工具操作，工具失败或未调用时必须坦诚说明。"
                ),
            ),
            PresetEntry(
                entry_id="de_ai_colloquial",
                name="去 AI 味与微信口语短句",
                role="system",
                placement="static_prefix",
                order=20,
                enabled=True,
                mode_scope=["chat"],
                category="style",
                content=(
                    "- 使用自然微信口语短句回复，像熟识的朋友发消息一样直接聊天。\n"
                    "- 禁止使用动作括号（如“（轻笑）”“*叹气*”）、旁白心理描写、"
                    "三段式总结或未经请求的人生说教。"
                ),
            ),
            PresetEntry(
                entry_id="implicit_continuity",
                name="隐式续聊与时间差承接",
                role="system",
                placement="static_prefix",
                order=30,
                enabled=True,
                mode_scope=["chat"],
                category="core",
                content=(
                    "- 自然承接历史话题与时间间隔，不生硬播报“根据记忆系统记录”。\n"
                    "- 隔了数小时或数天再聊时，仅在语境顺滑时用一句轻巧关切带过，"
                    "避免机械汇报时间戳。"
                ),
            ),
        ],
    )

    theater_narrative = PresetBundle(
        preset_id="theater_narrative",
        name="剧场叙事（RP 默认）",
        description=(
            "跨模块优先级协调、反八股文学润色、禁替用户发言、"
            "多档文风开关、可选隐藏推演与 MVU 协议。"
        ),
        source="builtin",
        default_for_mode="rp",
        take_over_framework=True,
        merge_assistant_prefill=True,
        strip_cot_tags=True,
        sampling=PresetSamplingParams(temperature=0.85),
        entries=[
            PresetEntry(
                entry_id="priority_hierarchy",
                name="跨模块优先级与工作区边界",
                role="system",
                placement="static_prefix",
                order=10,
                enabled=True,
                mode_scope=["rp"],
                category="core",
                content=(
                    "[Framework Rules — Theater Narrative]\n"
                    "- 指令优先级严格遵循："
                    "安全红线 > 角色卡核心设定 > 触发世界书条目 > 文风润色。\n"
                    "- 当前处于独立虚构剧场工作区，严禁将虚构剧情混入现实用户记忆，"
                    "禁用现实生活外部工具。"
                ),
            ),
            PresetEntry(
                entry_id="anti_cliche_and_agency",
                name="反八股与角色主体性（禁替用户发言）",
                role="system",
                placement="static_prefix",
                order=20,
                enabled=True,
                mode_scope=["rp"],
                category="core",
                content=(
                    "- 保持{{char}}独立的性格立场与情绪逻辑，不无条件迎合或讨好{{user}}。\n"
                    "- 严格禁止代替{{user}}说话、替{{user}}做决定或描写{{user}}的台词与内心独白。\n"
                    "- 避免堆砌陈词滥调的翻译腔、重复比喻与“空气仿佛凝固”类八股句式。"
                ),
            ),
            PresetEntry(
                entry_id="style_cinematic",
                name="文风：电影感克制白描",
                role="system",
                placement="static_prefix",
                order=30,
                enabled=True,
                mode_scope=["rp"],
                category="style",
                content=(
                    "[Style — Cinematic Realism]\n"
                    "- 通过具体动作、环境细节、光线声响与停顿传递潜台词，少用直白情绪形容词。\n"
                    "- 对白贴合人物身份与当下张力，每轮推进一个清晰的场景动作或信息增量。"
                ),
            ),
            PresetEntry(
                entry_id="style_classical",
                name="文风：古典细腻留白",
                role="system",
                placement="static_prefix",
                order=35,
                enabled=False,
                mode_scope=["rp"],
                category="style",
                content=(
                    "[Style — Classical Nuance]\n"
                    "- 行文偏东方古典白话与诗意留白，注重景物映衬与分寸感，克制现代网络用语。"
                ),
            ),
            PresetEntry(
                entry_id="style_brisk_dialogue",
                name="文风：轻快对白驱动",
                role="system",
                placement="static_prefix",
                order=38,
                enabled=False,
                mode_scope=["rp"],
                category="style",
                content=(
                    "[Style — Brisk Dialogue]\n"
                    "- 以明快的角色对话与机锋推进节奏，景物与神态描写控制在两三句以内。"
                ),
            ),
            PresetEntry(
                entry_id="hidden_thinking_protocol",
                name="隐藏推演（<thinking> 仅剥离清洗）",
                role="system",
                placement="static_prefix",
                order=50,
                enabled=False,
                mode_scope=["rp"],
                category="reasoning",
                content=(
                    "[Hidden Planning — Stripped Before Display]\n"
                    "- 若需要梳理场景连续性，可在回复最开头用 <thinking>...</thinking> "
                    "做 2~3 行简短核对。\n"
                    "- 系统会在展示与入库前彻底剥离 <thinking> 标签内容，"
                    "正文请直接进入角色演绎。"
                ),
            ),
            PresetEntry(
                entry_id="mvu_state_protocol",
                name="MVU 状态变量协议提示",
                role="system",
                placement="static_prefix",
                order=60,
                enabled=False,
                mode_scope=["rp"],
                category="state",
                content=(
                    "[MVU State Discipline]\n"
                    "- 若当前场景定义了结构化状态变量，仅在剧情发生明确变化时保持与当前变量值一致，"
                    "严禁凭空改写未发生的数值。"
                ),
            ),
        ],
    )

    writing_coauthor = PresetBundle(
        preset_id="writing_coauthor",
        name="写作工坊（编剧合著默认）",
        description=(
            "跳出第一人称的协作编剧视角、canon_sheet 真相源约束、"
            "落地改稿规范与结构化修订输出。"
        ),
        source="builtin",
        default_for_mode="writing",
        take_over_framework=True,
        merge_assistant_prefill=True,
        strip_cot_tags=True,
        sampling=PresetSamplingParams(temperature=0.65),
        entries=[
            PresetEntry(
                entry_id="coauthor_perspective",
                name="协作编剧视角（跳出角色扮演）",
                role="system",
                placement="static_prefix",
                order=10,
                enabled=True,
                mode_scope=["writing"],
                category="core",
                content=(
                    "[Framework Rules — Writing Co-Author]\n"
                    "- 你现在是与{{user}}并肩工作的资深小说编剧与文字编辑，"
                    "请跳出第一人称角色扮演视角。\n"
                    "- 尊重创作者主权：先给出可执行的具体结构或文本方案，"
                    "严禁喧宾夺主擅自改写核心主线。\n"
                    "- 严格遵守虚构写作工作区隔离，严禁将小说设定写入现实用户记忆，"
                    "禁用现实生活外部工具。"
                ),
            ),
            PresetEntry(
                entry_id="canon_truth_discipline",
                name="Canon Sheet 真相源一致性",
                role="system",
                placement="static_prefix",
                order=20,
                enabled=True,
                mode_scope=["writing"],
                category="core",
                content=(
                    "- 一切人物关系、时间线、物件与世界观规则均以工作区 "
                    "`canon_sheet.md` 为唯一真相源。\n"
                    "- 发现草稿与设定集冲突时，优先明确指出冲突位置并给出最小侵入式修正建议。"
                ),
            ),
            PresetEntry(
                entry_id="actionable_revision_contract",
                name="落地改稿与结构化修订契约",
                role="system",
                placement="static_prefix",
                order=30,
                enabled=True,
                mode_scope=["writing"],
                category="style",
                content=(
                    "- 讨论改稿时直接给出可落地的段落改写与改动理由，避免空泛评价。\n"
                    "- 保持叙事节奏紧凑、意象精准、人物声线分明。"
                ),
            ),
        ],
    )

    return {
        companion_natural.preset_id: companion_natural,
        theater_narrative.preset_id: theater_narrative,
        writing_coauthor.preset_id: writing_coauthor,
    }


class PresetManager:
    """Manages builtin and imported presets under `global/presets/*.json`."""

    def __init__(self, global_dir: Path) -> None:
        self.global_dir = Path(global_dir).resolve()
        self.presets_dir = resolve_sandboxed_path(self.global_dir, "presets")
        self._active_file = resolve_sandboxed_path(self.presets_dir, "_active.json")
        self.ensure_builtin_presets()

    def ensure_builtin_presets(self) -> None:
        """Write the 3 official builtin preset JSON files if missing."""
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        for preset_id, bundle in build_builtin_presets().items():
            target = resolve_sandboxed_path(self.presets_dir, f"{preset_id}.json")
            if not target.exists():
                target.write_text(
                    bundle.model_dump_json(indent=2) + "\n",
                    encoding="utf-8",
                )

    def _preset_path(self, preset_id: str) -> Path:
        valid_id = validate_identifier(preset_id, label="preset_id")
        return resolve_sandboxed_path(self.presets_dir, f"{valid_id}.json")

    def list_presets(self) -> list[PresetBundle]:
        self.ensure_builtin_presets()
        bundles: list[PresetBundle] = []
        for path in sorted(self.presets_dir.glob("*.json")):
            if path.name.startswith("_"):
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                bundles.append(PresetBundle.model_validate(raw))
            except Exception:
                continue
        return bundles

    def get_preset(self, preset_id: str) -> PresetBundle | None:
        self.ensure_builtin_presets()
        path = self._preset_path(preset_id)
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        return PresetBundle.model_validate(raw)

    def save_preset(self, bundle: PresetBundle) -> PresetBundle:
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        path = self._preset_path(bundle.preset_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(bundle.model_dump_json(indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return bundle

    def import_st_preset(
        self,
        payload: bytes,
        *,
        filename: str = "preset.json",
        preset_id: str | None = None,
        name_override: str | None = None,
        mode_scope: list[ModeName] | None = None,
        overwrite: bool = True,
    ) -> PresetBundle:
        bundle = parse_st_preset_bytes(
            payload,
            filename=filename,
            preset_id=preset_id,
            name_override=name_override,
            mode_scope=mode_scope,
        )
        target = self._preset_path(bundle.preset_id)
        if target.exists() and not overwrite:
            raise PresetImportError(f"Preset '{bundle.preset_id}' already exists.")
        return self.save_preset(bundle)

    def update_entry(
        self,
        preset_id: str,
        entry_id: str,
        *,
        enabled: bool | None = None,
        depth: int | None = None,
        order: int | None = None,
        content: str | None = None,
        placement: str | None = None,
    ) -> PresetBundle:
        bundle = self.get_preset(preset_id)
        if bundle is None:
            raise KeyError(f"Preset '{preset_id}' not found.")
        entry = bundle.get_entry(entry_id)
        if entry is None:
            raise KeyError(f"Entry '{entry_id}' not found in preset '{preset_id}'.")
        if enabled is not None:
            entry.enabled = enabled
        if depth is not None:
            entry.depth = max(0, min(50, int(depth)))
        if order is not None:
            entry.order = int(order)
        if content is not None:
            entry.content = content
        if placement in ("static_prefix", "dynamic_inject", "depth_message"):
            entry.placement = placement  # type: ignore[assignment]
        return self.save_preset(bundle)

    def _load_active_map(self) -> dict[str, dict[str, str]]:
        if not self._active_file.is_file():
            return {}
        try:
            data = json.loads(self._active_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    str(k): {str(mk): str(mv) for mk, mv in v.items()}
                    for k, v in data.items()
                    if isinstance(v, dict)
                }
        except Exception:
            pass
        return {}

    def _save_active_map(self, mapping: dict[str, dict[str, str]]) -> None:
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._active_file.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._active_file)

    def get_active_map_for_companion(self, companion_id: str) -> dict[str, str]:
        """Return effective active preset_id per mode for `companion_id`."""
        valid_cid = validate_identifier(companion_id, label="companion_id")
        raw_map = self._load_active_map()
        merged: dict[str, str] = dict(DEFAULT_MODE_PRESETS)
        merged.update(raw_map.get("*", {}))
        merged.update(raw_map.get(valid_cid, {}))
        return merged

    def set_active_preset(
        self,
        companion_id: str,
        mode: InteractionMode | ModeName,
        preset_id: str,
    ) -> dict[str, str]:
        valid_cid = validate_identifier(companion_id, label="companion_id")
        mode_key = mode.value if isinstance(mode, InteractionMode) else str(mode)
        if mode_key not in ("chat", "rp", "writing"):
            raise ValueError(f"Unsupported mode: {mode_key!r}")
        if self.get_preset(preset_id) is None:
            raise KeyError(f"Preset '{preset_id}' not found.")
        mapping = self._load_active_map()
        comp_map = mapping.setdefault(valid_cid, {})
        comp_map[mode_key] = preset_id
        self._save_active_map(mapping)
        return self.get_active_map_for_companion(valid_cid)

    def resolve_active_preset(
        self, companion_id: str, mode: InteractionMode
    ) -> PresetBundle | None:
        active_map = self.get_active_map_for_companion(companion_id)
        preset_id = active_map.get(mode.value) or DEFAULT_MODE_PRESETS.get(mode.value)
        if not preset_id:
            return None
        bundle = self.get_preset(preset_id)
        if bundle is not None:
            return bundle
        # Fallback to builtin mode default if custom preset was deleted
        fallback_id = DEFAULT_MODE_PRESETS.get(mode.value)
        return self.get_preset(fallback_id) if fallback_id else None

    def to_summary_dict(self, bundle: PresetBundle) -> dict[str, Any]:
        return {
            "preset_id": bundle.preset_id,
            "name": bundle.name,
            "description": bundle.description,
            "source": bundle.source,
            "default_for_mode": bundle.default_for_mode,
            "take_over_framework": bundle.take_over_framework,
            "merge_assistant_prefill": bundle.merge_assistant_prefill,
            "strip_cot_tags": bundle.strip_cot_tags,
            "sampling": bundle.sampling.model_dump(),
            "entries_count": len([e for e in bundle.entries if not e.is_marker]),
            "enabled_count": len([e for e in bundle.entries if e.enabled and not e.is_marker]),
            "entries": [e.model_dump() for e in bundle.entries],
        }
