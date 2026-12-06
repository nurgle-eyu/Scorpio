"""Example Lifestyle MCP Server: Local Calendar & Reminders.

Run over stdio:
  uv run python examples/mcp_servers/calendar_reminder_server.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from examples.mcp_servers.common import MCPExampleServer, MCPToolDefinition


class ReminderStore:
    """In-memory or JSON-file persisted local reminder store."""

    def __init__(self, store_path: Path | None = None) -> None:
        self.store_path = store_path
        self._items: dict[str, dict[str, Any]] = {}
        if self.store_path is not None and self.store_path.exists():
            try:
                loaded = json.loads(self.store_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._items = loaded
            except Exception:
                self._items = {}

    def _save(self) -> None:
        if self.store_path is None:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.store_path)

    def list_items(
        self, *, status: str = "active", date_prefix: str | None = None
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for item in self._items.values():
            if status != "all" and item.get("status") != status:
                continue
            if date_prefix and not str(item.get("due_at") or "").startswith(date_prefix):
                continue
            results.append(dict(item))
        results.sort(key=lambda x: str(x.get("due_at") or ""))
        return results

    def create(self, title: str, due_at: str, notes: str = "") -> dict[str, Any]:
        # Validate ISO datetime/date cleanly
        datetime.fromisoformat(due_at)
        rid = f"rem_{uuid.uuid4().hex[:8]}"
        item = {
            "reminder_id": rid,
            "title": title,
            "due_at": due_at,
            "notes": notes,
            "status": "active",
        }
        self._items[rid] = item
        self._save()
        return dict(item)

    def set_status(self, reminder_id: str, new_status: str) -> dict[str, Any] | None:
        item = self._items.get(reminder_id)
        if item is None:
            return None
        item["status"] = new_status
        self._save()
        return dict(item)


def create_server(store_path: Path | None = None) -> MCPExampleServer:
    """Create the Calendar & Reminder example MCP Server."""
    env_path = os.getenv("COMPANION_REMINDERS_STORE", "").strip()
    resolved_path = store_path or (Path(env_path) if env_path else None)
    store = ReminderStore(resolved_path)
    server = MCPExampleServer("companion-calendar-reminder-mcp")

    def _handle_list(args: dict[str, Any]) -> tuple[bool, str]:
        status = str(args.get("status") or "active")
        date_prefix = str(args.get("date") or "").strip() or None
        items = store.list_items(status=status, date_prefix=date_prefix)
        if not items:
            return True, "当前没有符合条件的日程提醒。"
        lines = [
            f"- [{it['reminder_id']}] {it['due_at']} | {it['title']} ({it['status']})"
            for it in items
        ]
        return True, "\n".join(lines)

    def _handle_create(args: dict[str, Any]) -> tuple[bool, str]:
        title = str(args.get("title") or "").strip()
        due_at = str(args.get("due_at") or "").strip()
        notes = str(args.get("notes") or "").strip()
        if not title or not due_at:
            return False, "Missing required arguments: title and due_at (ISO format)."
        try:
            created = store.create(title, due_at, notes)
        except ValueError as exc:
            return False, f"Invalid due_at ISO datetime '{due_at}': {exc}"
        return (
            True,
            f"已创建日程提醒 [{created['reminder_id']}]：{created['title']} @ {created['due_at']}",
        )

    def _handle_complete(args: dict[str, Any]) -> tuple[bool, str]:
        rid = str(args.get("reminder_id") or "").strip()
        if not rid:
            return False, "Missing required argument: reminder_id."
        updated = store.set_status(rid, "completed")
        if updated is None:
            return False, f"未找到日程提醒：{rid}"
        return True, f"已完成日程提醒 [{rid}]：{updated['title']}"

    def _handle_cancel(args: dict[str, Any]) -> tuple[bool, str]:
        rid = str(args.get("reminder_id") or "").strip()
        if not rid:
            return False, "Missing required argument: reminder_id."
        updated = store.set_status(rid, "cancelled")
        if updated is None:
            return False, f"未找到日程提醒：{rid}"
        return True, f"已取消日程提醒 [{rid}]：{updated['title']}"

    server.register_tool(
        MCPToolDefinition(
            name="list_reminders",
            description="查询本地日程与提醒列表（只读操作）。",
            input_schema={
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["active", "completed", "cancelled", "all"],
                        "default": "active",
                    },
                    "date": {"type": "string", "description": "可选日期前缀 YYYY-MM-DD"},
                },
            },
            annotations={"readOnlyHint": True, "destructiveHint": False},
            handler=_handle_list,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="create_reminder",
            description="新增本地日程提醒（存在外部状态写入，需人工确认）。",
            input_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "提醒标题"},
                    "due_at": {
                        "type": "string",
                        "description": "ISO-8601 时间，例如 2026-12-07T09:00:00+08:00",
                    },
                    "notes": {"type": "string", "default": ""},
                },
                "required": ["title", "due_at"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": False},
            handler=_handle_create,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="complete_reminder",
            description="标记指定日程提醒为已完成（需确认）。",
            input_schema={
                "type": "object",
                "properties": {"reminder_id": {"type": "string"}},
                "required": ["reminder_id"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": False},
            handler=_handle_complete,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="cancel_reminder",
            description="取消指定日程提醒（破坏性操作，需确认）。",
            input_schema={
                "type": "object",
                "properties": {"reminder_id": {"type": "string"}},
                "required": ["reminder_id"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": True},
            handler=_handle_cancel,
        )
    )
    return server


_DEFAULT_SERVER = create_server()


def handle_jsonrpc_request(message: dict[str, Any]) -> dict[str, Any] | None:
    return _DEFAULT_SERVER.handle_jsonrpc_request(message)


def main() -> None:
    parser = argparse.ArgumentParser(description="Companion Core Calendar & Reminder MCP Server")
    parser.add_argument("--store-path", type=Path, default=None, help="Optional JSON store path.")
    args = parser.parse_args()
    create_server(store_path=args.store_path).run_stdio()


if __name__ == "__main__":
    main()
