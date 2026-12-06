"""OpenAI-compatible HTTP endpoints (/v1/models, /v1/chat/completions)."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from companion_core.core.types import InteractionMode
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier
from companion_core.server.auth import AuthRegistry, authenticate_http_request
from companion_core.server.runtime import CompanionServerRuntime

router = APIRouter(prefix="/v1", tags=["openai-compatible"])


class OpenAIChatMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]] | None = ""


class OpenAIChatCompletionRequest(BaseModel):
    model: str
    messages: list[OpenAIChatMessage] = Field(default_factory=list)
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None
    user: str | None = None
    stream_options: dict[str, Any] | None = None


def _parse_companion_model(model_name: str) -> str:
    raw = model_name.strip()
    if raw.startswith("companion:"):
        raw = raw.split(":", 1)[1]
    try:
        return validate_identifier(raw, label="companion_id")
    except SandboxViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid model identifier {model_name!r}: {exc}",
        ) from exc


def _extract_last_user_text(messages: list[OpenAIChatMessage]) -> str:
    for msg in reversed(messages):
        if msg.role != "user":
            continue
        if isinstance(msg.content, str):
            return msg.content.strip()
        if isinstance(msg.content, list):
            parts = [
                str(part.get("text") or "")
                for part in msg.content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            joined = "\n".join(p for p in parts if p).strip()
            if joined:
                return joined
    return ""


def _parse_mode(header_value: str | None) -> InteractionMode:
    raw = (header_value or "chat").strip().lower()
    if raw == "rp":
        return InteractionMode.RP
    if raw == "writing":
        return InteractionMode.WRITING
    return InteractionMode.CHAT


@router.get("/models")
async def list_models(request: Request) -> dict[str, Any]:
    """List authorized companions exposed as OpenAI-compatible `companion:<id>` models."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    principal = authenticate_http_request(request, registry, required_scopes=("chat", "admin"))

    now_ts = int(time.time())
    models_data = [
        {
            "id": f"companion:{cid}",
            "object": "model",
            "created": now_ts,
            "owned_by": "companion-core",
        }
        for cid in runtime.bundle.list_companions()
        if principal.can_access_companion(cid)
    ]
    return {"object": "list", "data": models_data}


@router.post("/chat/completions")
async def create_chat_completion(
    body: OpenAIChatCompletionRequest,
    request: Request,
) -> Any:
    """OpenAI-compatible chat completions supporting both `stream=False` and `stream=True` SSE."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime

    companion_id = _parse_companion_model(body.model)
    authenticate_http_request(
        request,
        registry,
        required_scopes=("chat",),
        companion_id=companion_id,
    )

    if not runtime.companion_exists(companion_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Companion '{companion_id}' not found.",
        )

    user_text = _extract_last_user_text(body.messages)
    if not user_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request must include at least one non-empty user message.",
        )

    session_id = (
        request.headers.get("x-session-id") or body.user or "openai_default"
    ).strip() or "openai_default"
    mode = _parse_mode(request.headers.get("x-mode"))
    workspace_id_raw = request.headers.get("x-workspace-id")
    workspace_id: str | None = None
    if workspace_id_raw and workspace_id_raw.strip():
        try:
            workspace_id = validate_identifier(workspace_id_raw, label="workspace_id")
        except SandboxViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    ctx, _trace = await runtime.run_turn(
        companion_id=companion_id,
        session_id=session_id,
        content=user_text,
        mode=mode,
        workspace_id=workspace_id,
    )

    if runtime.config.server.openai_merge_bubbles and len(ctx.output_bubbles) > 1:
        final_text = "\n\n".join(b.content for b in ctx.output_bubbles if b.content)
    else:
        final_text = ctx.raw_assistant_text

    completion_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
    created_ts = int(time.time())
    model_id = f"companion:{companion_id}"
    prompt_tokens = int(ctx.llm_usage.get("prompt_tokens", 0))
    completion_tokens = int(ctx.llm_usage.get("completion_tokens", 0))
    usage_obj = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }

    if not body.stream:
        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": created_ts,
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": final_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage_obj,
        }

    include_usage = bool((body.stream_options or {}).get("include_usage", False))

    async def _event_stream() -> AsyncIterator[str]:
        # First chunk announces role
        first_chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created_ts,
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": ""},
                    "finish_reason": None,
                }
            ],
        }
        yield f"data: {json.dumps(first_chunk, ensure_ascii=False)}\n\n"

        # Stream content in chunks
        chunk_size = 24
        for idx in range(0, len(final_text), chunk_size):
            piece = final_text[idx : idx + chunk_size]
            delta_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": model_id,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": piece},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(delta_chunk, ensure_ascii=False)}\n\n"

        stop_chunk: dict[str, Any] = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created_ts,
            "model": model_id,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        if include_usage:
            stop_chunk["usage"] = usage_obj
        yield f"data: {json.dumps(stop_chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
