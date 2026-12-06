"""Native bidirectional WebSocket protocol (/api/v1/ws/{companion_id}/{session_id})."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from companion_core.core.types import IncomingMessage, InteractionMode, ToolCallRequest
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier
from companion_core.server.auth import AuthRegistry, authorize_websocket
from companion_core.server.runtime import CompanionServerRuntime

router = APIRouter(tags=["websocket"])


@router.websocket("/api/v1/ws/{companion_id}/{session_id}")
async def companion_ws(
    websocket: WebSocket,
    companion_id: str,
    session_id: str,
) -> None:
    """Real-time companion chat WebSocket supporting debounce, multi-bubble, interrupt, and HITL."""
    registry: AuthRegistry = websocket.app.state.auth_registry
    runtime: CompanionServerRuntime = websocket.app.state.runtime

    try:
        valid_cid = validate_identifier(companion_id, label="companion_id")
        valid_sid = validate_identifier(session_id, label="session_id")
    except SandboxViolationError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid identifier")
        return

    principal, subprotocol, reject_reason = authorize_websocket(
        websocket,
        registry,
        companion_id=valid_cid,
        required_scope="chat",
    )
    if principal is None:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason=reject_reason or "Unauthorized",
        )
        return

    if not runtime.companion_exists(valid_cid):
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason=f"Companion '{valid_cid}' not found",
        )
        return

    await websocket.accept(subprotocol=subprotocol)

    pending_confirms: dict[str, asyncio.Future[bool]] = {}
    active_turn_tasks: dict[str, asyncio.Task[None]] = {}
    send_lock = asyncio.Lock()

    async def safe_send(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def _run_coalesced_message(msg: IncomingMessage) -> None:
        turn = await runtime.coalescer.submit(msg)
        if turn is None:
            # Absorbed into a subsequent message in the same debounce window
            return

        turn_id = turn.turn_id
        await safe_send(
            {
                "type": "turn_started",
                "turn_id": turn_id,
                "coalesced_msg_ids": turn.raw_msg_ids,
            }
        )

        async def _confirm_cb(call: ToolCallRequest) -> bool:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bool] = loop.create_future()
            pending_confirms[call.call_id] = fut
            try:
                return await asyncio.wait_for(fut, timeout=30.0)
            except TimeoutError:
                return False
            finally:
                pending_confirms.pop(call.call_id, None)

        async def _on_tool_event(
            call_id: str, tool_name: str, ev_status: str, detail: str | None
        ) -> None:
            await safe_send(
                {
                    "type": "tool_event",
                    "turn_id": turn_id,
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "status": ev_status,
                    "detail": detail,
                }
            )

        workspace_id = (
            turn.scope.split(":", 1)[1] if turn.scope.startswith("workspace:") else None
        )
        try:
            ctx, trace = await runtime.run_turn(
                companion_id=valid_cid,
                session_id=valid_sid,
                content=turn.merged_content,
                mode=turn.mode,
                workspace_id=workspace_id,
                raw_msg_ids=turn.raw_msg_ids,
                turn_id=turn_id,
                confirm_cb=_confirm_cb,
                on_tool_event=_on_tool_event,
            )
            for bubble in ctx.output_bubbles:
                if bubble.delay_ms > 0:
                    await asyncio.sleep(min(bubble.delay_ms, 50) / 1000.0)
                await safe_send(
                    {
                        "type": "bubble_delta",
                        "turn_id": turn_id,
                        "bubble_index": bubble.bubble_index,
                        "delta": bubble.content,
                    }
                )
                await safe_send(
                    {
                        "type": "bubble_done",
                        "turn_id": turn_id,
                        "bubble_index": bubble.bubble_index,
                        "content": bubble.content,
                    }
                )
            await safe_send(
                {
                    "type": "turn_completed",
                    "turn_id": turn_id,
                    "trace_summary": {
                        "turn_id": trace["turn_id"],
                        "latency_ms": trace["latency_ms"],
                        "llm_usage": trace["llm_usage"],
                        "crisis_triggered": trace["crisis_triggered"],
                        "bubbles_count": len(ctx.output_bubbles),
                    },
                }
            )
        except asyncio.CancelledError:
            await safe_send(
                {
                    "type": "turn_interrupted",
                    "turn_id": turn_id,
                }
            )
            raise
        finally:
            active_turn_tasks.pop(turn_id, None)

    try:
        while True:
            raw_event = await websocket.receive_json()
            if not isinstance(raw_event, dict):
                continue
            ev_type = str(raw_event.get("type") or "")

            if ev_type == "user_message":
                content = str(raw_event.get("content") or "").strip()
                if not content:
                    continue
                msg_id = str(raw_event.get("msg_id") or f"msg_{uuid.uuid4().hex[:8]}")
                raw_mode = str(raw_event.get("mode") or "chat").lower()
                mode = (
                    InteractionMode.RP
                    if raw_mode == "rp"
                    else InteractionMode.WRITING
                    if raw_mode == "writing"
                    else InteractionMode.CHAT
                )
                ws_id = raw_event.get("workspace_id")
                if isinstance(ws_id, str) and ws_id.strip():
                    try:
                        ws_id = validate_identifier(ws_id, label="workspace_id")
                    except SandboxViolationError:
                        await safe_send({"type": "error", "detail": "Invalid workspace_id"})
                        continue
                else:
                    ws_id = None

                msg = IncomingMessage(
                    msg_id=msg_id,
                    companion_id=valid_cid,
                    session_id=valid_sid,
                    content=content,
                    mode=mode,
                    workspace_id=ws_id,
                    attachments=list(raw_event.get("attachments") or []),
                )
                task = asyncio.create_task(_run_coalesced_message(msg))
                active_turn_tasks[msg_id] = task

            elif ev_type == "tool_confirm":
                call_id = str(raw_event.get("call_id") or "")
                approved = bool(raw_event.get("approved", False))
                fut = pending_confirms.get(call_id)
                if fut is not None and not fut.done():
                    fut.set_result(approved)

            elif ev_type == "interrupt":
                target_turn = str(raw_event.get("turn_id") or "")
                for key, task in list(active_turn_tasks.items()):
                    if not target_turn or key == target_turn:
                        task.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        for fut in pending_confirms.values():
            if not fut.done():
                fut.set_result(False)
        for task in list(active_turn_tasks.values()):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
