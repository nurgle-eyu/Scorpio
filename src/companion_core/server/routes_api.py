"""Companion management, memory, state, workspace, and debug REST API (docs/02 section 1.3)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from companion_core.character.avatar import (
    MAX_AVATAR_BYTES,
    AvatarValidationError,
    list_avatar_presets,
    load_avatar_bytes,
    reset_avatar,
    save_custom_avatar,
    set_preset_avatar,
)
from companion_core.character.bundle_io import export_companion_bundle
from companion_core.character.card_importer import CardImportError, parse_character_card_bytes
from companion_core.character.lorebook import LorebookValidationError, parse_lorebook_entries
from companion_core.character.profile_codec import (
    CompanionProfileUpdate,
    read_companion_profile,
    write_companion_profile,
)
from companion_core.core.mvu import MVUValidationError
from companion_core.core.types import InteractionMode, LoreEntry, VarPatch
from companion_core.memory.bundle import WorkspaceConflictError
from companion_core.presets.st_importer import MAX_PRESET_BYTES, PresetImportError
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier
from companion_core.server.auth import AuthRegistry, authenticate_http_request
from companion_core.server.model_settings import (
    ModelSettingsUpdateRequest,
    ModelTestRequest,
    apply_model_settings_update,
    serialize_model_settings,
    test_model_connectivity,
)
from companion_core.server.runtime import CompanionServerRuntime
from companion_core.writing import CanonEntryProposal

router = APIRouter(prefix="/api/v1", tags=["companion-api"])


class ChatRequest(BaseModel):
    session_id: str = "default"
    content: str
    mode: InteractionMode = InteractionMode.CHAT
    workspace_id: str | None = None


class CreateCompanionRequest(BaseModel):
    companion_id: str | None = None
    display_name: str | None = None
    soul_md: str | None = None
    user_md: str | None = None
    voice_anchors_md: str | None = None
    template: str | None = None
    overwrite: bool = False
    # Conversational guided creation mode fields
    conversational_action: Literal["start", "advance", "confirm"] | None = None
    creation_session_id: str | None = None
    user_reply: str | None = None


class PatchConfigRequest(BaseModel):
    relationship_friction: bool | None = None
    multi_bubble_pacing: bool | None = None
    character_lorebook: bool | None = None
    mental_crisis_guard: bool | None = None
    temporal_awareness: bool | None = None
    input_debounce_ms: int | None = Field(default=None, ge=0, le=10000)
    character_strategy: Literal["raw_persona", "soul_plus_anchors", "skill_injected"] | None = None


class ExportRequest(BaseModel):
    strip_personal_memory: bool = True


class FileUpdateRequest(BaseModel):
    content: str


class WorkspaceFileUpdateRequest(FileUpdateRequest):
    create_only: bool = False
    expected_content: str | None = None


class RetractRequest(BaseModel):
    reason: str = "user_manual_retract"


class MemoryEditRequest(BaseModel):
    content: str
    persona_note: str | None = None
    reason: str = "user_manual_edit"


class TimeTravelRequest(BaseModel):
    offset_seconds: float | None = None
    fixed_time: str | None = None
    reset: bool = False


class PresetEntryUpdateRequest(BaseModel):
    enabled: bool | None = None
    depth: int | None = Field(default=None, ge=0, le=50)
    order: int | None = None
    content: str | None = None
    placement: Literal["static_prefix", "dynamic_inject", "depth_message"] | None = None


class ActivePresetRequest(BaseModel):
    mode: InteractionMode
    preset_id: str


class SelectGreetingRequest(BaseModel):
    mode: InteractionMode | None = None
    greeting_index: int = Field(ge=0)
    session_id: str = "default"
    workspace_id: str | None = None


class SwipeNodeRequest(BaseModel):
    action: Literal["switch", "regenerate"] = "switch"
    swipe_index: int | None = Field(default=None, ge=0)
    mode: InteractionMode | None = None


class EditNodeRequest(BaseModel):
    content: str
    mode: InteractionMode | None = None
    regenerate: bool = True


class ActivateBranchRequest(BaseModel):
    make_leaf: bool | None = None


class VarPatchItemRequest(BaseModel):
    path: str
    op: Literal["set", "inc", "dec", "append", "remove", "delete"] = "set"
    value: Any = None
    clamp_bounds: bool = False


class PatchWorkspaceVarsRequest(BaseModel):
    patches: list[VarPatchItemRequest] = Field(default_factory=list)
    reason: str = "user_manual_var_edit"
    var_schema: dict[str, Any] | None = Field(default=None, alias="schema")


class LoreEntryUpdateRequest(BaseModel):
    title: str | None = None
    content: str | None = None
    constant: bool | None = None
    keys: list[str] | None = None
    secondary_keys: list[str] | None = None
    selective: bool | None = None
    use_regex: bool | None = None
    case_sensitive: bool | None = None
    enabled: bool | None = None
    priority: int | None = None
    insertion_order: int | None = None
    depth: int | None = Field(default=None, ge=0, le=50)
    position: str | None = None
    group: str | None = None
    sticky: int | None = Field(default=None, ge=0, le=50)
    cooldown: int | None = Field(default=None, ge=0, le=50)
    delay: int | None = Field(default=None, ge=0, le=200)
    probability: float | None = Field(default=None, ge=0.0, le=1.0)
    condition: str | None = None
    prevent_recursion: bool | None = None
    exclude_recursion: bool | None = None
    role: Literal["system", "user", "assistant"] | None = None


class WorkspaceRewriteRequest(BaseModel):
    passage: str
    instruction: str = ""
    doc_name: str = "ch01_draft.md"
    context_before: str = ""
    context_after: str = ""
    deep_review: bool = False
    session_id: str = "main_desktop"


class RewriteDecisionRequest(BaseModel):
    rewrite_id: str
    action: Literal["accept", "reject"]
    doc_name: str = "ch01_draft.md"
    original_text: str = ""
    revised_text: str = ""
    expected_doc_content: str | None = None
    updated_doc_content: str | None = None
    apply_to_doc: bool = True
    deep_review: bool = False
    session_id: str = "main_desktop"


class SyncCanonRequest(BaseModel):
    action: Literal["propose", "confirm"] = "propose"
    doc_name: str | None = None
    source_text: str = ""
    session_id: str = "main_desktop"
    include_recent_chat: bool = True
    proposals: list[CanonEntryProposal] = Field(default_factory=list)
    confirmed: bool = False


class CheckConsistencyRequest(BaseModel):
    doc_name: str = "ch01_draft.md"
    draft_text: str | None = None


def _validate_id_or_400(raw: str, label: str) -> str:
    try:
        return validate_identifier(raw, label=label)
    except SandboxViolationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _require_companion_exists(runtime: CompanionServerRuntime, companion_id: str) -> None:
    if not runtime.companion_exists(companion_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Companion '{companion_id}' not found.",
        )


@router.get("/templates")
async def list_templates(request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("chat", "admin", "debug"))
    return {"templates": runtime.list_example_templates()}


@router.get("/avatar-presets")
async def get_avatar_presets(request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    authenticate_http_request(request, registry, required_scopes=("chat", "admin", "debug"))
    return {"presets": list_avatar_presets()}


@router.get("/settings/model")
async def get_model_settings(request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id="*"
    )
    return serialize_model_settings(runtime.config)


@router.put("/settings/model")
async def put_model_settings(
    body: ModelSettingsUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("admin",), companion_id="*")
    try:
        new_models = apply_model_settings_update(
            runtime.config,
            body,
            config_path=request.app.state.config_path,
            env_file=request.app.state.env_file,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    runtime.reload_models(new_models)
    return {"saved": True, **serialize_model_settings(runtime.config)}


@router.post("/settings/model/test")
async def post_test_model_settings(
    body: ModelTestRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("admin",), companion_id="*")
    return await test_model_connectivity(
        runtime.config,
        body,
        http_client=request.app.state.model_test_client,
    )


@router.get("/companions")
async def list_companions(request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    principal = authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug")
    )
    items: list[dict[str, Any]] = []
    for cid in runtime.bundle.list_companions():
        if not principal.can_access_companion(cid):
            continue
        profile = read_companion_profile(runtime.bundle, cid)
        items.append(
            {
                "companion_id": cid,
                "display_name": profile.display_name,
                "tagline": profile.tagline,
                "avatar": profile.avatar,
            }
        )
    return {"companions": items}


@router.post("/companions", status_code=status.HTTP_201_CREATED)
async def create_companion(body: CreateCompanionRequest, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime

    # Conversational guided creation flow
    if body.conversational_action == "start":
        cid_opt = (
            _validate_id_or_400(body.companion_id, "companion_id")
            if body.companion_id
            else None
        )
        authenticate_http_request(
            request, registry, required_scopes=("admin",), companion_id=cid_opt or "*"
        )
        session = runtime.creator.start_session(companion_id=cid_opt)
        return {"session": session.model_dump()}

    if body.conversational_action == "advance":
        authenticate_http_request(request, registry, required_scopes=("admin",))
        if not body.creation_session_id or not body.user_reply:
            raise HTTPException(
                status_code=400, detail="creation_session_id and user_reply required."
            )
        try:
            session = runtime.creator.advance(body.creation_session_id, body.user_reply)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"session": session.model_dump()}

    if body.conversational_action == "confirm":
        if not body.creation_session_id:
            raise HTTPException(status_code=400, detail="creation_session_id required.")
        try:
            sess = runtime.creator.get_session(body.creation_session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        target_id = body.companion_id or (
            sess.draft.companion_id if sess.draft else sess.companion_id
        )
        valid_id = _validate_id_or_400(target_id, "companion_id")
        authenticate_http_request(
            request, registry, required_scopes=("admin",), companion_id=valid_id
        )
        draft = runtime.creator.confirm_and_commit(
            body.creation_session_id,
            runtime.bundle,
            companion_id_override=valid_id,
            overwrite=body.overwrite,
        )
        runtime.memory.get_store(draft.companion_id)
        return {"companion_id": draft.companion_id, "draft": draft.model_dump()}

    # Direct template creation
    if not body.companion_id:
        raise HTTPException(status_code=400, detail="companion_id is required.")
    valid_id = _validate_id_or_400(body.companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    if runtime.companion_exists(valid_id) and not body.overwrite:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Companion '{valid_id}' already exists.",
        )
    if body.template:
        tpl_id = _validate_id_or_400(body.template, "template")
        examples_root = runtime.resolve_examples_root()
        if examples_root is None or not (examples_root / tpl_id / "SOUL.md").is_file():
            raise HTTPException(status_code=404, detail=f"Template '{tpl_id}' not found.")
        runtime.bundle.init_from_template(
            valid_id,
            examples_root / tpl_id,
            overwrite=body.overwrite,
        )
        runtime.memory.get_store(valid_id)
        return {"companion_id": valid_id, "status": "created", "template": tpl_id}

    runtime.bundle.init_companion(
        valid_id,
        display_name=body.display_name,
        soul_md=body.soul_md,
        user_md=body.user_md,
        voice_anchors_md=body.voice_anchors_md,
        overwrite=body.overwrite,
    )
    runtime.memory.get_store(valid_id)
    return {"companion_id": valid_id, "status": "created"}


@router.get("/companions/{companion_id}/config")
async def get_companion_config(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return {
        "companion_id": valid_id,
        "features": runtime.config.features.model_dump(),
        "memory": {
            "strategy": runtime.config.memory.strategy,
            "recall_mode": runtime.config.memory.recall_mode,
            "persona_note_enabled": runtime.config.memory.persona_note_enabled,
            "memory_md_max_lines": runtime.config.memory.memory_md_max_lines,
        },
    }


@router.patch("/companions/{companion_id}/config")
async def patch_companion_config(
    companion_id: str,
    body: PatchConfigRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    updates = body.model_dump(exclude_none=True)
    for key, val in updates.items():
        if hasattr(runtime.config.features, key):
            setattr(runtime.config.features, key, val)
    runtime.sync_feature_config()
    return {"companion_id": valid_id, "features": runtime.config.features.model_dump()}


@router.post("/companions/import")
async def import_companion(
    request: Request,
    file: UploadFile = File(...),
    companion_id: str | None = Form(default=None),
    overwrite: bool = Form(default=False),
    lorebook_only: bool = Form(default=False),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime

    cid_opt = _validate_id_or_400(companion_id, "companion_id") if companion_id else None
    principal = authenticate_http_request(
        request,
        registry,
        required_scopes=("admin",),
        companion_id=cid_opt,
    )

    max_bytes = runtime.config.character.import_limits.max_input_bytes
    chunks: list[bytes] = []
    total_read = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Upload exceeds import limit ({max_bytes} bytes).",
            )
        chunks.append(chunk)
    payload = b"".join(chunks)
    filename = file.filename or "card.json"

    if lorebook_only:
        if not cid_opt:
            raise HTTPException(
                status_code=400, detail="companion_id is required for lorebook import."
            )
        _require_companion_exists(runtime, cid_opt)
        try:
            raw_lb = json.loads(payload.decode("utf-8"))
            entries = parse_lorebook_entries(
                raw_lb,
                max_entries=runtime.config.character.import_limits.max_lore_entries,
            )
            runtime.character.lorebook.save_entries(cid_opt, entries)
        except (UnicodeDecodeError, json.JSONDecodeError, LorebookValidationError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid lorebook: {exc}") from exc
        return {"companion_id": cid_opt, "lore_entries_count": len(entries)}

    # Pre-validate and check companion authorization before atomic write
    try:
        parsed = parse_character_card_bytes(
            payload, filename, limits=runtime.config.character.import_limits
        )
    except CardImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if cid_opt is None and not principal.can_access_companion("*"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Scoped caller must specify an authorized companion_id when importing.",
        )

    try:
        result = runtime.character.import_card(
            payload,
            filename,
            companion_id=cid_opt,
            overwrite=overwrite,
        )
    except CardImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    runtime.memory.get_store(result.companion_id)
    return {"result": result.model_dump(), "imported_name": parsed.name}


@router.post("/companions/{companion_id}/export")
async def export_companion(
    companion_id: str,
    body: ExportRequest,
    request: Request,
) -> Response:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    zip_bytes = await asyncio.to_thread(
        export_companion_bundle,
        runtime.bundle,
        valid_id,
        strip_personal_memory=body.strip_personal_memory,
    )
    suffix = "template" if body.strip_personal_memory else "full"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{valid_id}_{suffix}.zip"'
        },
    )


@router.post("/companions/{companion_id}/chat")
async def http_chat(companion_id: str, body: ChatRequest, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    ws_id = _validate_id_or_400(body.workspace_id, "workspace_id") if body.workspace_id else None
    ctx, trace = await runtime.run_turn(
        companion_id=valid_id,
        session_id=body.session_id,
        content=body.content,
        mode=body.mode,
        workspace_id=ws_id,
    )
    return {
        "turn_id": ctx.turn.turn_id,
        "reply": ctx.raw_assistant_text,
        "display_reply": ctx.display_assistant_text or ctx.raw_assistant_text,
        "quick_actions": ctx.quick_actions,
        "bubbles": [b.model_dump() for b in ctx.output_bubbles],
        "crisis_triggered": ctx.crisis_triggered,
        "tool_results": [r.model_dump() for r in ctx.tool_results],
        "tree": trace.get("tree"),
        "trace_summary": {
            "turn_id": trace["turn_id"],
            "latency_ms": trace["latency_ms"],
            "llm_usage": trace["llm_usage"],
        },
    }


@router.get("/companions/{companion_id}/profile")
async def get_companion_profile(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    profile = read_companion_profile(runtime.bundle, valid_id)
    return {"companion_id": valid_id, "profile": profile.model_dump()}


@router.put("/companions/{companion_id}/profile")
async def put_companion_profile(
    companion_id: str,
    body: CompanionProfileUpdate,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    profile = write_companion_profile(runtime.bundle, valid_id, body)
    terms = runtime.bundle.extract_custom_terms(valid_id)
    if terms:
        runtime.memory.register_custom_terms(valid_id, terms)
    rebuild_report = await runtime.memory.rebuild_index(valid_id)
    return {
        "companion_id": valid_id,
        "profile": profile.model_dump(),
        "synced": True,
        "rebuild": rebuild_report.model_dump(),
    }


@router.get("/companions/{companion_id}/avatar")
async def get_companion_avatar(companion_id: str, request: Request) -> Response:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    payload, media_type = load_avatar_bytes(runtime.bundle, valid_id)
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/companions/{companion_id}/avatar")
async def post_companion_avatar(
    companion_id: str,
    request: Request,
    file: UploadFile | None = File(default=None),
    preset_id: str | None = Form(default=None),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    chosen_preset = preset_id
    if file is None and not chosen_preset:
        content_type = request.headers.get("content-type", "").lower()
        if "application/json" in content_type:
            try:
                raw_json = await request.json()
            except Exception as exc:
                raise HTTPException(status_code=400, detail="无效的 JSON 请求体。") from exc
            if isinstance(raw_json, dict) and raw_json.get("preset_id"):
                chosen_preset = str(raw_json["preset_id"])

    if chosen_preset:
        try:
            avatar = set_preset_avatar(runtime.bundle, valid_id, chosen_preset)
        except AvatarValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"companion_id": valid_id, "avatar": avatar}

    if file is None:
        raise HTTPException(status_code=400, detail="请上传图片文件或选择预设头像。")

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_AVATAR_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="头像文件不能超过 5MB。",
            )
        chunks.append(chunk)
    try:
        avatar = save_custom_avatar(runtime.bundle, valid_id, b"".join(chunks))
    except AvatarValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"companion_id": valid_id, "avatar": avatar}


@router.delete("/companions/{companion_id}/avatar")
async def delete_companion_avatar(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    avatar = reset_avatar(runtime.bundle, valid_id)
    return {"companion_id": valid_id, "avatar": avatar}


@router.get("/companions/{companion_id}/files/{file_type}")
async def get_hot_file(
    companion_id: str,
    file_type: Literal["soul", "user", "memory", "voice_anchors"],
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    if file_type == "soul":
        content = runtime.bundle.read_soul(valid_id)
    elif file_type == "user":
        content = runtime.bundle.read_user(valid_id)
    elif file_type == "voice_anchors":
        content = runtime.bundle.read_voice_anchors(valid_id)
    else:
        content = runtime.bundle.read_memory_md(valid_id)
    return {"companion_id": valid_id, "file_type": file_type, "content": content}


@router.put("/companions/{companion_id}/files/{file_type}")
async def put_hot_file(
    companion_id: str,
    file_type: Literal["soul", "user", "memory", "voice_anchors"],
    body: FileUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    if file_type == "soul":
        runtime.bundle.write_soul(valid_id, body.content)
    elif file_type == "user":
        runtime.bundle.write_user(valid_id, body.content)
    elif file_type == "voice_anchors":
        runtime.bundle.write_text(valid_id, "skills/voice_anchors.md", body.content)
    else:
        runtime.bundle.write_memory_md(valid_id, body.content)

    # Refresh custom Jieba terms and synchronize SQLite index
    terms = runtime.bundle.extract_custom_terms(valid_id)
    if terms:
        runtime.memory.register_custom_terms(valid_id, terms)
    rebuild_report = await runtime.memory.rebuild_index(valid_id)
    return {
        "companion_id": valid_id,
        "file_type": file_type,
        "synced": True,
        "rebuild": rebuild_report.model_dump(),
    }


@router.get("/companions/{companion_id}/memories")
async def list_companion_memories(
    companion_id: str,
    request: Request,
    scope: str | None = Query(default=None),
    mem_status: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None),
    top_k: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    if q and q.strip() and (mem_status is None or mem_status == "active"):
        recalled = await runtime.memory.retrieve_cold(
            valid_id,
            q.strip(),
            scope=scope or "character",
            top_k=top_k,
            hop_depth=runtime.config.memory.edge_hop_depth,
        )
        return {
            "companion_id": valid_id,
            "memories": [r.item.model_dump() for r in recalled],
        }

    items = await runtime.memory.list_memories(
        valid_id,
        scope=scope,
        status=mem_status,
        active_only=(mem_status == "active"),
    )
    if q and q.strip():
        needle = q.strip().lower()
        items = [m for m in items if needle in m.content.lower()]
    return {"companion_id": valid_id, "memories": [m.model_dump() for m in items]}


@router.post("/companions/{companion_id}/memories/{mem_id}/retract")
async def retract_memory(
    companion_id: str,
    mem_id: str,
    body: RetractRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    ok = await runtime.memory.retract(valid_id, mem_id, body.reason)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Memory '{mem_id}' not found.")
    return {"companion_id": valid_id, "memory_id": mem_id, "retracted": True}


@router.put("/companions/{companion_id}/memories/{mem_id}")
async def edit_memory(
    companion_id: str,
    mem_id: str,
    body: MemoryEditRequest,
    request: Request,
) -> dict[str, Any]:
    """Append-Only edit of a memory item: supersedes old item and records new active item."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    try:
        updated = await runtime.memory.supersede_memory(
            valid_id,
            mem_id,
            new_content=body.content,
            new_persona_note=body.persona_note,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Memory '{mem_id}' not found.")
    return {
        "companion_id": valid_id,
        "superseded_memory_id": mem_id,
        "memory": updated.model_dump(),
    }


@router.get("/companions/{companion_id}/state")
async def get_companion_state(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    state = await runtime.state_manager.get_current(valid_id)
    versions = await runtime.state_manager.list_versions(valid_id)
    return {
        "companion_id": valid_id,
        "state": state.model_dump(),
        "history_count": len(versions),
        "versions": [
            {
                "version": v.get("version"),
                "reason": v.get("reason"),
                "created_at": v.get("created_at"),
                "trigger_turn_id": v.get("trigger_turn_id"),
            }
            for v in versions[-30:]
        ],
    }


@router.post("/companions/{companion_id}/state/rollback/{version}")
async def rollback_companion_state(
    companion_id: str,
    version: int,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    try:
        restored = await runtime.state_manager.rollback(valid_id, version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"companion_id": valid_id, "state": restored.model_dump()}


@router.get("/companions/{companion_id}/workspaces")
async def list_workspaces(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return {
        "companion_id": valid_id,
        "workspaces": runtime.bundle.list_workspaces(valid_id),
    }


@router.get("/companions/{companion_id}/workspaces/{ws_id}/docs/{name}")
async def read_workspace_doc(
    companion_id: str,
    ws_id: str,
    name: str,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    try:
        content = runtime.bundle.read_workspace_doc(valid_id, valid_ws, name)
    except SandboxViolationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"companion_id": valid_id, "workspace_id": valid_ws, "name": name, "content": content}


@router.put("/companions/{companion_id}/workspaces/{ws_id}/docs/{name}")
async def write_workspace_doc(
    companion_id: str,
    ws_id: str,
    name: str,
    body: WorkspaceFileUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    try:
        await asyncio.to_thread(
            runtime.bundle.write_workspace_doc,
            valid_id,
            valid_ws,
            name,
            body.content,
            create_only=body.create_only,
            expected_content=body.expected_content,
        )
    except WorkspaceConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SandboxViolationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"companion_id": valid_id, "workspace_id": valid_ws, "name": name, "saved": True}


@router.get("/companions/{companion_id}/debug/time")
async def get_debug_time(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("debug",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return {"companion_id": valid_id, "current_time": runtime.clock.now_iso(valid_id)}


@router.post("/companions/{companion_id}/debug/time-travel")
async def debug_time_travel(
    companion_id: str,
    body: TimeTravelRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("debug",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    fixed_dt: datetime | None = None
    if body.fixed_time:
        try:
            fixed_dt = datetime.fromisoformat(body.fixed_time)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid fixed_time ISO: {exc}") from exc

    now_iso = runtime.set_time_travel(
        valid_id,
        offset_seconds=body.offset_seconds,
        fixed_time=fixed_dt,
        reset=body.reset,
    )
    return {"companion_id": valid_id, "current_time": now_iso}


@router.post("/companions/{companion_id}/maintenance/dream")
async def maintenance_dream(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    report = await runtime.memory.run_auto_dream(valid_id, trigger="manual_api")
    return {"companion_id": valid_id, "report": report.model_dump()}


@router.post("/companions/{companion_id}/maintenance/rebuild-index")
async def maintenance_rebuild_index(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    report = await runtime.memory.rebuild_index(valid_id)
    return {"companion_id": valid_id, "report": report.model_dump()}


@router.get("/companions/{companion_id}/traces")
async def list_turn_traces(
    companion_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("debug",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return {"companion_id": valid_id, "traces": runtime.list_traces(valid_id, limit=limit)}


@router.get("/companions/{companion_id}/traces/{turn_id}")
async def get_turn_trace(companion_id: str, turn_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("debug",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)

    trace = runtime.get_trace(valid_id, turn_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Trace '{turn_id}' not found.")

    enriched = dict(trace)
    receipt = trace.get("commit_receipt") or {}
    mem_ids = list(receipt.get("committed_memory_ids") or []) + list(
        receipt.get("conflict_memory_ids") or []
    )
    if mem_ids:
        store = runtime.memory.get_store(valid_id)
        resolved = []
        for mid in mem_ids:
            item = await asyncio.to_thread(store.get_memory_item, mid)
            if item is not None:
                resolved.append(item.model_dump())
        enriched["committed_memories"] = resolved
    else:
        enriched["committed_memories"] = []

    return {"companion_id": valid_id, "trace": enriched}


# ------------------------------------------------------------------
# v0.3 S1: Modular Presets, Multi-Greetings & Conversation Tree APIs
# ------------------------------------------------------------------


@router.get("/presets")
async def list_presets(request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("chat", "admin", "debug"))
    bundles = runtime.preset_manager.list_presets()
    return {
        "presets": [runtime.preset_manager.to_summary_dict(b) for b in bundles],
    }


@router.get("/presets/{preset_id}")
async def get_preset(preset_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("chat", "admin", "debug"))
    valid_pid = _validate_id_or_400(preset_id, "preset_id")
    bundle = runtime.preset_manager.get_preset(valid_pid)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Preset '{valid_pid}' not found.")
    return {"preset": runtime.preset_manager.to_summary_dict(bundle)}


@router.post("/presets/import", status_code=status.HTTP_201_CREATED)
async def import_preset(
    request: Request,
    file: UploadFile | None = File(default=None),
    preset_id: str | None = Form(default=None),
    name: str | None = Form(default=None),
    overwrite: bool = Form(default=True),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("admin",), companion_id="*")

    filename = "preset.json"
    chosen_id = preset_id
    chosen_name = name
    chosen_overwrite = overwrite

    if file is not None:
        filename = file.filename or "preset.json"
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PRESET_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Preset upload exceeds limit ({MAX_PRESET_BYTES} bytes).",
                )
            chunks.append(chunk)
        payload = b"".join(chunks)
    else:
        raw_body = await request.body()
        if len(raw_body) > MAX_PRESET_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Preset payload exceeds limit ({MAX_PRESET_BYTES} bytes).",
            )
        try:
            decoded = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON body: {exc}") from exc
        if isinstance(decoded, dict) and isinstance(decoded.get("preset"), dict):
            chosen_id = chosen_id or decoded.get("preset_id")
            chosen_name = chosen_name or decoded.get("name")
            if isinstance(decoded.get("overwrite"), bool):
                chosen_overwrite = decoded["overwrite"]
            filename = str(decoded.get("filename") or filename)
            payload = json.dumps(decoded["preset"], ensure_ascii=False).encode("utf-8")
        else:
            payload = raw_body

    try:
        imported = runtime.preset_manager.import_st_preset(
            payload,
            filename=filename,
            preset_id=chosen_id,
            name_override=chosen_name,
            overwrite=chosen_overwrite,
        )
    except PresetImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"preset": runtime.preset_manager.to_summary_dict(imported)}


@router.put("/presets/{preset_id}/entries/{entry_id}")
async def update_preset_entry(
    preset_id: str,
    entry_id: str,
    body: PresetEntryUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    authenticate_http_request(request, registry, required_scopes=("admin",), companion_id="*")
    valid_pid = _validate_id_or_400(preset_id, "preset_id")
    try:
        updated = runtime.preset_manager.update_entry(
            valid_pid,
            entry_id,
            enabled=body.enabled,
            depth=body.depth,
            order=body.order,
            content=body.content,
            placement=body.placement,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"preset": runtime.preset_manager.to_summary_dict(updated)}


@router.get("/companions/{companion_id}/presets/active")
async def get_active_presets(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return {
        "companion_id": valid_id,
        "active_presets": runtime.preset_manager.get_active_map_for_companion(valid_id),
    }


@router.put("/companions/{companion_id}/presets/active")
async def set_active_preset(
    companion_id: str,
    body: ActivePresetRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_pid = _validate_id_or_400(body.preset_id, "preset_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        active_map = runtime.preset_manager.set_active_preset(valid_id, body.mode, valid_pid)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"companion_id": valid_id, "active_presets": active_map}


@router.get("/companions/{companion_id}/greetings")
async def list_companion_greetings(
    companion_id: str,
    request: Request,
    session_id: str = Query(default="default"),
    workspace_id: str | None = Query(default=None),
    mode: InteractionMode | None = Query(default=None),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_sid = _validate_id_or_400(session_id, "session_id")
    valid_ws = _validate_id_or_400(workspace_id, "workspace_id") if workspace_id else None
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return await runtime.get_greetings(
        valid_id, session_id=valid_sid, workspace_id=valid_ws, mode=mode
    )


@router.post("/companions/{companion_id}/greetings/select")
async def select_companion_greeting(
    companion_id: str,
    body: SelectGreetingRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_sid = _validate_id_or_400(body.session_id, "session_id")
    valid_ws = (
        _validate_id_or_400(body.workspace_id, "workspace_id") if body.workspace_id else None
    )
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.select_greeting(
            valid_id,
            body.greeting_index,
            mode=body.mode,
            session_id=valid_sid,
            workspace_id=valid_ws,
        )
    except (KeyError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companions/{companion_id}/tree")
async def get_conversation_tree(
    companion_id: str,
    request: Request,
    session_id: str = Query(default="default"),
    workspace_id: str | None = Query(default=None),
    mode: InteractionMode | None = Query(default=None),
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_sid = _validate_id_or_400(session_id, "session_id")
    valid_ws = _validate_id_or_400(workspace_id, "workspace_id") if workspace_id else None
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return await runtime.get_conversation_tree(
        valid_id, session_id=valid_sid, workspace_id=valid_ws, mode=mode
    )


@router.post("/companions/{companion_id}/tree/nodes/{node_id}/swipe")
async def swipe_conversation_node(
    companion_id: str,
    node_id: str,
    body: SwipeNodeRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_nid = _validate_id_or_400(node_id, "node_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.swipe_node(
            valid_id,
            valid_nid,
            action=body.action,
            swipe_index=body.swipe_index,
            mode=body.mode,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/companions/{companion_id}/tree/nodes/{node_id}")
async def edit_conversation_node(
    companion_id: str,
    node_id: str,
    body: EditNodeRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_nid = _validate_id_or_400(node_id, "node_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.edit_node(
            valid_id,
            valid_nid,
            body.content,
            mode=body.mode,
            regenerate=body.regenerate,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companions/{companion_id}/tree/nodes/{node_id}/activate")
async def activate_conversation_branch(
    companion_id: str,
    node_id: str,
    request: Request,
    body: ActivateBranchRequest | None = None,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_nid = _validate_id_or_400(node_id, "node_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.activate_branch(
            valid_id,
            valid_nid,
            make_leaf=body.make_leaf if body is not None else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------
# v0.3 S2: MVU Workspace Vars, Advanced Lorebook & Regex Scripts APIs
# ------------------------------------------------------------------


@router.get("/companions/{companion_id}/workspaces/{ws_id}/vars")
async def get_workspace_vars(
    companion_id: str, ws_id: str, request: Request
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.get_workspace_vars(valid_id, valid_ws)
    except MVUValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/companions/{companion_id}/workspaces/{ws_id}/vars")
async def patch_workspace_vars(
    companion_id: str,
    ws_id: str,
    body: PatchWorkspaceVarsRequest,
    request: Request,
) -> dict[str, Any]:
    """Commit MVU workspace variable updates strictly via StateManager.propose_and_commit()."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin", "chat"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    scope = f"workspace:{valid_ws}"
    patches = [
        VarPatch(
            scope=scope,
            path=item.path,
            op=item.op,
            value=item.value,
            clamp_bounds=item.clamp_bounds,
        )
        for item in body.patches
    ]
    try:
        return await runtime.patch_workspace_vars(
            valid_id,
            valid_ws,
            patches,
            reason=body.reason,
            schema=body.var_schema,
        )
    except MVUValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companions/{companion_id}/lorebook")
async def get_companion_lorebook(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    return runtime.list_lorebook_entries(valid_id)


@router.post(
    "/companions/{companion_id}/lorebook/entries",
    status_code=status.HTTP_201_CREATED,
)
async def upsert_lorebook_entry(
    companion_id: str,
    body: LoreEntry,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return runtime.upsert_lorebook_entry(valid_id, body)
    except LorebookValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/companions/{companion_id}/lorebook/entries/{entry_id}")
async def update_lorebook_entry(
    companion_id: str,
    entry_id: str,
    body: LoreEntryUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    updates = body.model_dump(exclude_unset=True)
    try:
        return runtime.update_lorebook_entry(valid_id, entry_id, updates)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LorebookValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/companions/{companion_id}/lorebook/entries/{entry_id}")
async def delete_lorebook_entry(
    companion_id: str,
    entry_id: str,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("admin",), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return runtime.delete_lorebook_entry(valid_id, entry_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/companions/{companion_id}/regex-scripts")
async def get_companion_regex_scripts(companion_id: str, request: Request) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    scripts = runtime.character.regex.load_scripts(valid_id)
    return {
        "companion_id": valid_id,
        "scripts": [s.model_dump() for s in scripts],
    }


# ------------------------------------------------------------------
# v0.3 S3: Writing Studio (Rewrite Diff, Canon Sync & Consistency)
# ------------------------------------------------------------------


@router.post("/companions/{companion_id}/workspaces/{ws_id}/rewrite")
async def rewrite_workspace_passage(
    companion_id: str,
    ws_id: str,
    body: WorkspaceRewriteRequest,
    request: Request,
) -> dict[str, Any]:
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    valid_sid = _validate_id_or_400(body.session_id, "session_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.rewrite_workspace_passage(
            valid_id,
            valid_ws,
            passage=body.passage,
            instruction=body.instruction,
            doc_name=body.doc_name,
            context_before=body.context_before,
            context_after=body.context_after,
            deep_review=body.deep_review,
            session_id=valid_sid,
        )
    except (SandboxViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companions/{companion_id}/workspaces/{ws_id}/rewrite/decision")
async def record_rewrite_decision(
    companion_id: str,
    ws_id: str,
    body: RewriteDecisionRequest,
    request: Request,
) -> dict[str, Any]:
    """Record accept/reject objectively to user_action_events and optionally apply to draft."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    valid_sid = _validate_id_or_400(body.session_id, "session_id")
    needed_scopes = (
        ("admin",) if (body.action == "accept" and body.apply_to_doc) else ("chat", "admin")
    )
    authenticate_http_request(
        request, registry, required_scopes=needed_scopes, companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.record_rewrite_decision(
            valid_id,
            valid_ws,
            rewrite_id=body.rewrite_id,
            action=body.action,
            doc_name=body.doc_name,
            original_text=body.original_text,
            revised_text=body.revised_text,
            updated_doc_content=body.updated_doc_content,
            expected_doc_content=body.expected_doc_content,
            apply_to_doc=body.apply_to_doc,
            deep_review=body.deep_review,
            session_id=valid_sid,
        )
    except WorkspaceConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (SandboxViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companions/{companion_id}/workspaces/{ws_id}/sync-canon")
async def sync_workspace_canon(
    companion_id: str,
    ws_id: str,
    body: SyncCanonRequest,
    request: Request,
) -> dict[str, Any]:
    """Propose or confirm-write canon_sheet.md entries strictly isolated to workspace."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    valid_sid = _validate_id_or_400(body.session_id, "session_id")
    needed_scopes = ("admin",) if body.action == "confirm" else ("chat", "admin", "debug")
    authenticate_http_request(
        request, registry, required_scopes=needed_scopes, companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.sync_workspace_canon(
            valid_id,
            valid_ws,
            action=body.action,
            doc_name=body.doc_name,
            source_text=body.source_text,
            session_id=valid_sid,
            include_recent_chat=body.include_recent_chat,
            proposals=body.proposals,
            confirmed=body.confirmed,
        )
    except (SandboxViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companions/{companion_id}/workspaces/{ws_id}/check-consistency")
async def check_workspace_consistency(
    companion_id: str,
    ws_id: str,
    body: CheckConsistencyRequest,
    request: Request,
) -> dict[str, Any]:
    """Scan workspace chapter draft against canon_sheet.md for contradictions."""
    registry: AuthRegistry = request.app.state.auth_registry
    runtime: CompanionServerRuntime = request.app.state.runtime
    valid_id = _validate_id_or_400(companion_id, "companion_id")
    valid_ws = _validate_id_or_400(ws_id, "workspace_id")
    authenticate_http_request(
        request, registry, required_scopes=("chat", "admin", "debug"), companion_id=valid_id
    )
    _require_companion_exists(runtime, valid_id)
    try:
        return await runtime.check_workspace_consistency(
            valid_id,
            valid_ws,
            doc_name=body.doc_name,
            draft_text=body.draft_text,
        )
    except (SandboxViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
