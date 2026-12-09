"""Portable Soul Bundle file management, sandboxing, and debounced change watching."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from companion_core.core.types import CompanionState, HotMemorySnapshot
from companion_core.safety.sandbox import resolve_sandboxed_path, validate_identifier

_DEFAULT_SOUL_MD = """# SOUL — {name}

## 身份与性格
- 名字：{name}
- 核心特质：温和真诚、有记忆连贯性、像真实朋友一样自然交流，不讲空泛大道理。

## 表达原则
- 日常陪伴采用自然口语，短句回复，避免三段式总结与未经请求的人生建议。
- 尊重用户节奏，以用户的经历和感受为中心。
"""

_DEFAULT_USER_MD = """# USER — 用户档案与相处契约

## 基础信息
- 称呼：用户

## 偏好与雷区
- 喜欢自然直接的交流方式。
"""

_DEFAULT_MEMORY_MD = """# MEMORY — 长期记忆薄索引（硬上限 <= 180 行）

<!-- 由 Auto Dream 或用户手动维护；严禁写入小说/RP 虚构草稿 -->
"""

_DEFAULT_VOICE_ANCHORS_MD = """# Voice Anchors（口语风格锚点）

- 用户：今天加班到现在才回来，累死了。
  {name}：这么晚才到家啊，先别忙着看手机了，去洗个热水澡歇会儿吧。
- 用户：突然好想吃楼下那家生煎。
  {name}：这会儿说这个太犯规了，明天顺路去买一盒？
"""

_TERM_EXTRACT_RE = re.compile(
    r"(?:称呼|昵称|名字|暗号|外号|角色名|人物|主角)[：:]\s*([^\n，。,；;（）()]+)"
)
_QUOTED_TERM_RE = re.compile(r"[「『“\"]([\u4e00-\u9fffA-Za-z0-9_-]{2,16})[」』”\"]")


class WorkspaceConflictError(ValueError):
    """A conditional workspace write no longer matches the document on disk."""


class SoulBundleManager:
    """Manages Portable Soul Bundle files under `companions/<id>/` with path sandboxing."""

    def __init__(
        self,
        data_dir: Path,
        global_dir: Path | None = None,
        *,
        memory_md_max_lines: int = 180,
        global_memory_shared: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.global_dir = (
            Path(global_dir).resolve()
            if global_dir is not None
            else (self.data_dir.parent / "global").resolve()
        )
        self.memory_md_max_lines = memory_md_max_lines
        self.global_memory_shared = global_memory_shared
        self._workspace_locks_guard = threading.Lock()
        self._workspace_locks: dict[str, threading.Lock] = {}

    def _get_workspace_lock(self, companion_id: str) -> threading.Lock:
        with self._workspace_locks_guard:
            lock = self._workspace_locks.get(companion_id)
            if lock is None:
                lock = threading.Lock()
                self._workspace_locks[companion_id] = lock
            return lock

    def companion_root(self, companion_id: str) -> Path:
        valid_id = validate_identifier(companion_id, label="companion_id")
        return resolve_sandboxed_path(self.data_dir, valid_id)

    def resolve_companion_file(self, companion_id: str, *parts: str | Path) -> Path:
        root = self.companion_root(companion_id)
        return resolve_sandboxed_path(root, *parts)

    def resolve_workspace_file(
        self, companion_id: str, workspace_id: str, *parts: str | Path
    ) -> Path:
        valid_ws = validate_identifier(workspace_id, label="workspace_id")
        ws_root = self.resolve_companion_file(companion_id, "workspace", valid_ws)
        return resolve_sandboxed_path(ws_root, *parts) if parts else ws_root

    def init_companion(
        self,
        companion_id: str,
        *,
        display_name: str | None = None,
        soul_md: str | None = None,
        user_md: str | None = None,
        voice_anchors_md: str | None = None,
        overwrite: bool = False,
    ) -> Path:
        """Create the complete Portable Soul Bundle directory structure."""
        root = self.companion_root(companion_id)
        name = display_name or companion_id

        (root / "skills").mkdir(parents=True, exist_ok=True)
        (root / "memory" / "journal").mkdir(parents=True, exist_ok=True)
        (root / "memory" / "archive").mkdir(parents=True, exist_ok=True)
        (root / "workspace").mkdir(parents=True, exist_ok=True)

        files: dict[Path, str] = {
            root / "SOUL.md": soul_md or _DEFAULT_SOUL_MD.format(name=name),
            root / "USER.md": user_md or _DEFAULT_USER_MD,
            root / "skills" / "voice_anchors.md": (
                voice_anchors_md or _DEFAULT_VOICE_ANCHORS_MD.format(name=name)
            ),
            root / "memory" / "MEMORY.md": _DEFAULT_MEMORY_MD,
            root / "character.json": json.dumps(
                {
                    "spec": "chara_card_v3",
                    "spec_version": "3.0",
                    "data": {
                        "name": name,
                        "description": "",
                        "extensions": {"companion_core": {"companion_id": companion_id}},
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            root / "state.json": CompanionState().model_dump_json(indent=2),
        }

        for path, content in files.items():
            if overwrite or not path.exists():
                path.write_text(content, encoding="utf-8")

        return root

    def list_companions(self) -> list[str]:
        if not self.data_dir.exists():
            return []
        result: list[str] = []
        for entry in sorted(self.data_dir.iterdir()):
            if entry.is_dir() and (entry / "SOUL.md").exists():
                result.append(entry.name)
        return result

    def list_workspaces(self, companion_id: str) -> list[dict[str, Any]]:
        """List all isolated workspaces and their document filenames for a companion."""
        ws_root = self.resolve_companion_file(companion_id, "workspace")
        if not ws_root.exists():
            return []
        workspaces: list[dict[str, Any]] = []
        for entry in sorted(ws_root.iterdir()):
            if not entry.is_dir() or entry.is_symlink():
                continue
            docs = sorted(
                f.name
                for f in entry.iterdir()
                if f.is_file()
                and not f.is_symlink()
                and f.suffix.lower() in {".md", ".txt", ".json"}
            )
            workspaces.append({"workspace_id": entry.name, "docs": docs})
        return workspaces

    def init_from_template(
        self,
        companion_id: str,
        template_dir: Path,
        *,
        overwrite: bool = False,
    ) -> Path:
        """Instantiate a companion from a sanitized local example template directory."""
        template_root = Path(template_dir).resolve()
        if not template_root.is_dir() or not (template_root / "SOUL.md").is_file():
            raise FileNotFoundError(f"Template directory is missing SOUL.md: {template_root}")

        root = self.companion_root(companion_id)
        if root.exists() and (root / "SOUL.md").exists() and not overwrite:
            raise FileExistsError(f"Companion '{companion_id}' already exists.")

        (root / "skills").mkdir(parents=True, exist_ok=True)
        (root / "memory" / "journal").mkdir(parents=True, exist_ok=True)
        (root / "memory" / "archive").mkdir(parents=True, exist_ok=True)
        (root / "workspace").mkdir(parents=True, exist_ok=True)

        skip_names = {"index.sqlite", "index.sqlite-wal", "index.sqlite-shm", "traces.jsonl"}
        for src in sorted(template_root.rglob("*")):
            if src.is_symlink():
                continue
            rel = src.relative_to(template_root)
            if any(part in skip_names or part.endswith(".sqlite") for part in rel.parts):
                continue
            dst = resolve_sandboxed_path(root, *rel.parts)
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())

        # Ensure standard skeleton files exist even if template omitted optional ones
        if not (root / "memory" / "MEMORY.md").exists():
            (root / "memory" / "MEMORY.md").write_text(_DEFAULT_MEMORY_MD, encoding="utf-8")
        if not (root / "state.json").exists():
            (root / "state.json").write_text(
                CompanionState().model_dump_json(indent=2), encoding="utf-8"
            )
        return root

    def read_text(self, companion_id: str, relative_path: str) -> str:
        path = self.resolve_companion_file(companion_id, relative_path)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, companion_id: str, relative_path: str, content: str) -> Path:
        path = self.resolve_companion_file(companion_id, relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def read_soul(self, companion_id: str) -> str:
        return self.read_text(companion_id, "SOUL.md")

    def write_soul(self, companion_id: str, content: str) -> Path:
        return self.write_text(companion_id, "SOUL.md", content)

    def read_user(self, companion_id: str) -> str:
        return self.read_text(companion_id, "USER.md")

    def write_user(self, companion_id: str, content: str) -> Path:
        return self.write_text(companion_id, "USER.md", content)

    def read_memory_md(self, companion_id: str) -> str:
        return self.read_text(companion_id, "memory/MEMORY.md")

    def write_memory_md(self, companion_id: str, content: str) -> Path:
        """Write MEMORY.md while enforcing the hard line limit (<= memory_md_max_lines)."""
        lines = content.splitlines()
        if len(lines) > self.memory_md_max_lines:
            lines = lines[: self.memory_md_max_lines]
        normalized = "\n".join(lines).rstrip() + "\n"
        return self.write_text(companion_id, "memory/MEMORY.md", normalized)

    def read_voice_anchors(self, companion_id: str) -> str:
        return self.read_text(companion_id, "skills/voice_anchors.md")

    def read_observations_md(self, companion_id: str) -> str:
        return self.read_text(companion_id, "memory/observations.md")

    def write_observations_md(self, companion_id: str, content: str) -> Path:
        return self.write_text(companion_id, "memory/observations.md", content)

    def append_observation(
        self, companion_id: str, entry: str, *, max_entries: int = 40
    ) -> Path:
        """Append a chronological observation line for R1 strategy with rolling cap."""
        existing = self.read_observations_md(companion_id)
        header = "# Observations — 持续观察流（R1 候选策略）"
        lines = [
            ln.strip()
            for ln in existing.splitlines()
            if ln.strip().startswith("- ")
        ]
        cleaned = entry.strip()
        if cleaned:
            bullet = cleaned if cleaned.startswith("- ") else f"- {cleaned}"
            lines.append(bullet)
        if len(lines) > max_entries:
            lines = lines[-max_entries:]
        rendered = header + "\n\n" + "\n".join(lines) + "\n"
        return self.write_observations_md(companion_id, rendered)

    def list_journal_entries(
        self, companion_id: str, *, limit_files: int = 14
    ) -> list[tuple[str, str]]:
        """Read recent dated markdown journal files (newest last)."""
        journal_dir = self.resolve_companion_file(companion_id, "memory", "journal")
        if not journal_dir.exists():
            return []
        files = sorted(journal_dir.glob("*.md"))[-limit_files:]
        return [(f.stem, f.read_text(encoding="utf-8")) for f in files]

    def read_global_user(self) -> str:
        if not self.global_memory_shared:
            return ""
        path = resolve_sandboxed_path(self.global_dir, "USER_GLOBAL.md")
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_global_user(self, content: str) -> Path:
        path = resolve_sandboxed_path(self.global_dir, "USER_GLOBAL.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def append_journal(self, companion_id: str, date_str: str, markdown_entry: str) -> Path:
        safe_date = validate_identifier(date_str, label="journal_date")
        path = self.resolve_companion_file(companion_id, "memory", "journal", f"{safe_date}.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "" if path.exists() else f"# Journal — {safe_date}\n\n"
        with path.open("a", encoding="utf-8") as f:
            f.write(prefix + markdown_entry.rstrip() + "\n")
        return path

    def read_workspace_doc(self, companion_id: str, workspace_id: str, filename: str) -> str:
        path = self.resolve_workspace_file(companion_id, workspace_id, filename)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_workspace_doc(
        self,
        companion_id: str,
        workspace_id: str,
        filename: str,
        content: str,
        *,
        expected_content: str | None = None,
        create_only: bool = False,
    ) -> Path:
        """Write a workspace document strictly isolated from USER.md / MEMORY.md."""
        # Resolve the workspace under a dedicated lock (never index.sqlite, which may
        # concurrently initialize WAL mode): on Windows another worker may create the
        # missing directory while Path.resolve() is traversing it.
        lock_db = self.resolve_companion_file(companion_id, ".workspace_lock.sqlite")
        lock_db.parent.mkdir(parents=True, exist_ok=True)
        with (
            self._get_workspace_lock(companion_id),
            contextlib.closing(sqlite3.connect(lock_db, timeout=30.0)) as conn,
        ):
            conn.execute("BEGIN IMMEDIATE")
            try:
                path = self.resolve_workspace_file(companion_id, workspace_id, filename)
                path.parent.mkdir(parents=True, exist_ok=True)
                if create_only and path.exists():
                    raise WorkspaceConflictError("章节已存在，请选择其他文件名。")
                if expected_content is not None:
                    current = path.read_text(encoding="utf-8") if path.exists() else ""
                    if current != expected_content:
                        raise WorkspaceConflictError("稿件已发生变化，请重新读取后再提交。")
                with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    temp_path = Path(tmp.name)
                try:
                    temp_path.write_text(content, encoding="utf-8")
                    temp_path.replace(path)
                finally:
                    temp_path.unlink(missing_ok=True)
            finally:
                conn.rollback()
        return path

    def append_archive_record(
        self, companion_id: str, archive_name: str, payload: dict[str, Any]
    ) -> Path:
        """Append a single JSONL record to memory/archive/<archive_name>.jsonl."""
        safe_name = validate_identifier(archive_name, label="archive_name")
        path = self.resolve_companion_file(companion_id, "memory", "archive", f"{safe_name}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return path

    def read_archive_records(self, companion_id: str, archive_name: str) -> list[dict[str, Any]]:
        """Read all JSONL records from memory/archive/<archive_name>.jsonl."""
        safe_name = validate_identifier(archive_name, label="archive_name")
        path = self.resolve_companion_file(companion_id, "memory", "archive", f"{safe_name}.jsonl")
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            records.append(json.loads(stripped))
        return records

    def index_db_path(self, companion_id: str) -> Path:
        return self.resolve_companion_file(companion_id, "index.sqlite")

    def state_file_path(self, companion_id: str) -> Path:
        return self.resolve_companion_file(companion_id, "state.json")

    def load_hot_snapshot(self, companion_id: str, scope: str = "character") -> HotMemorySnapshot:
        """Load disk-backed compression-immune hot tier files for the given scope."""
        soul_md = self.read_soul(companion_id)
        voice_anchors_md = self.read_voice_anchors(companion_id)
        user_md = self.read_user(companion_id)
        user_global_md = self.read_global_user()
        memory_md = self.read_memory_md(companion_id)
        observations_md = self.read_observations_md(companion_id)

        canon_sheet_md = ""
        if scope.startswith("workspace:"):
            ws_id = scope.split(":", 1)[1]
            canon_sheet_md = self.read_workspace_doc(companion_id, ws_id, "canon_sheet.md")

        skills_dir = self.resolve_companion_file(companion_id, "skills")
        custom_skills: list[str] = []
        if skills_dir.exists():
            for md_file in sorted(skills_dir.glob("*.md")):
                if md_file.name == "voice_anchors.md":
                    continue
                text = md_file.read_text(encoding="utf-8").strip()
                if text:
                    custom_skills.append(text)

        return HotMemorySnapshot(
            companion_id=companion_id,
            scope=scope,
            soul_md=soul_md,
            voice_anchors_md=voice_anchors_md,
            user_md=user_md,
            user_global_md=user_global_md,
            memory_md=memory_md,
            observations_md=observations_md,
            canon_sheet_md=canon_sheet_md,
            custom_skills_md=custom_skills,
        )

    def extract_custom_terms(self, companion_id: str) -> list[str]:
        """Extract nicknames, character names, and quoted custom terms for Jieba dictionary."""
        terms: set[str] = set()
        texts = [
            self.read_soul(companion_id),
            self.read_user(companion_id),
            self.read_memory_md(companion_id),
        ]
        ws_root = self.resolve_companion_file(companion_id, "workspace")
        if ws_root.exists():
            for canon in ws_root.glob("*/canon_sheet.md"):
                texts.append(canon.read_text(encoding="utf-8"))

        for text in texts:
            for match in _TERM_EXTRACT_RE.finditer(text):
                raw_term = match.group(1).strip(" `*_")
                for part in re.split(r"[/、,，\s]+", raw_term):
                    cleaned = part.strip()
                    if 2 <= len(cleaned) <= 16:
                        terms.add(cleaned)
            for match in _QUOTED_TERM_RE.finditer(text):
                cleaned = match.group(1).strip()
                if 2 <= len(cleaned) <= 16:
                    terms.add(cleaned)

        return sorted(terms)

    def parse_memory_md_bullets(self, companion_id: str) -> list[str]:
        """Extract bulleted fact lines from MEMORY.md for index synchronization."""
        content = self.read_memory_md(companion_id)
        bullets: list[str] = []
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith(("- ", "* ")):
                body = stripped[2:].strip()
                if body:
                    bullets.append(body)
        return bullets


class SoulBundleWatcher:
    """Debounced async file watcher (~1.5s default) for manual edits to hot Markdown files."""

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        companion_id: str,
        on_change: Callable[[list[Path]], Awaitable[None]],
        *,
        debounce_ms: int = 1500,
        poll_interval_ms: int = 200,
    ) -> None:
        self._bundle = bundle_manager
        self._companion_id = companion_id
        self._on_change = on_change
        self._debounce_sec = debounce_ms / 1000.0
        self._poll_sec = poll_interval_ms / 1000.0
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def _watched_files(self) -> list[Path]:
        return [
            self._bundle.resolve_companion_file(self._companion_id, "SOUL.md"),
            self._bundle.resolve_companion_file(self._companion_id, "USER.md"),
            self._bundle.resolve_companion_file(self._companion_id, "memory", "MEMORY.md"),
        ]

    def _snapshot_mtimes(self) -> dict[Path, int | None]:
        result: dict[Path, int | None] = {}
        for path in self._watched_files():
            result[path] = path.stat().st_mtime_ns if path.exists() else None
        return result

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run_loop(self) -> None:
        last_mtimes = self._snapshot_mtimes()
        pending_paths: set[Path] = set()
        pending_since: float | None = None
        loop = asyncio.get_running_loop()

        while not self._stop_event.is_set():
            await asyncio.sleep(self._poll_sec)
            current = self._snapshot_mtimes()
            changed = [p for p, mtime in current.items() if last_mtimes.get(p) != mtime]
            if changed:
                pending_paths.update(changed)
                pending_since = loop.time()
                last_mtimes = current

            if (
                pending_paths
                and pending_since is not None
                and (loop.time() - pending_since) >= self._debounce_sec
            ):
                batch = sorted(pending_paths)
                pending_paths.clear()
                pending_since = None
                await self._on_change(batch)
