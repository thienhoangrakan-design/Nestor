from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.database import get_conn, load_settings, save_settings
from app.schemas import (
    BrainDownloadRequest,
    BrainSelectLocalRequest,
    BrainSettingsUpdate,
    BrainTestRequest,
    GeminiModelsRequest,
)
from app.services.brain_manager import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_MODEL_PRESETS,
    STRONG_GEMINI_MODEL,
    get_brain_status,
    list_available_gemini_models,
    test_brain_connection,
)
from app.services.setup_downloader import model_setup_manager, set_active_local_model

router = APIRouter(prefix="/api", tags=["brain"])


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return f"{key[:4]}...{key[-4:]}" if len(key) > 10 else "****"


def _present_settings(settings: dict[str, str]) -> dict[str, Any]:
    g_key = settings.get("gemini_api_key", "")
    o_key = settings.get("openai_api_key", "")
    return {
        "brain_mode": settings.get("brain_mode", "auto_online_first"),
        "has_gemini_key": bool(g_key),
        "gemini_key_masked": _mask_key(g_key),
        "gemini_default_model": settings.get("gemini_default_model", DEFAULT_GEMINI_MODEL),
        "gemini_strong_model": settings.get("gemini_strong_model", STRONG_GEMINI_MODEL),
        "gemini_presets": GEMINI_MODEL_PRESETS,
        "has_openai_key": bool(o_key),
        "openai_key_masked": _mask_key(o_key),
        "openai_base_url": settings.get("openai_base_url", "https://api.openai.com/v1"),
        "openai_model": settings.get("openai_model", "gpt-4o-mini"),
        "openai_strong_model": settings.get("openai_strong_model", "gpt-4o"),
        "local_model_name": settings.get("local_model_name", ""),
        "enable_web_grounding": settings.get("enable_web_grounding", "true") == "true",
        "use_strong_for_cao_hoc": settings.get("use_strong_for_cao_hoc", "true") == "true",
        "use_strong_for_high_risk": settings.get("use_strong_for_high_risk", "true") == "true",
        "default_scale": float(settings.get("default_scale", "10.0")),
        "default_rounding": float(settings.get("default_rounding", "0.25")),
        "max_concurrency": int(settings.get("max_concurrency", "2")),
    }


@router.get("/settings")
def get_settings_route() -> dict[str, Any]:
    with get_conn() as conn:
        settings = load_settings(conn)
    return _present_settings(settings)


@router.put("/settings")
def update_settings_route(payload: BrainSettingsUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    for key_field in ("gemini_api_key", "openai_api_key"):
        if key_field in updates and not str(updates[key_field]).strip():
            updates.pop(key_field)
    with get_conn() as conn:
        settings = save_settings(conn, updates)
    return _present_settings(settings)


@router.get("/brain/status")
async def brain_status_route() -> dict[str, Any]:
    with get_conn() as conn:
        settings = load_settings(conn)
    return await get_brain_status(settings, check_net=True)


@router.post("/brain/test")
async def test_brain_route(payload: BrainTestRequest) -> dict[str, Any]:
    with get_conn() as conn:
        settings = load_settings(conn)
    return await test_brain_connection(
        settings=settings,
        override_mode=payload.brain_mode,
        override_gemini_key=payload.gemini_api_key,
        override_gemini_model=payload.gemini_model,
        override_openai_url=payload.openai_base_url,
        override_openai_key=payload.openai_api_key,
        override_openai_model=payload.openai_model,
    )


@router.get("/brain/catalog")
def brain_catalog_route() -> dict[str, Any]:
    return model_setup_manager.get_status()


@router.post("/brain/download")
async def brain_download_route(payload: BrainDownloadRequest) -> dict[str, Any]:
    try:
        return model_setup_manager.start_download(payload.model_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/brain/select-local")
def select_local_brain_route(payload: BrainSelectLocalRequest) -> dict[str, Any]:
    try:
        chosen = set_active_local_model(payload.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with get_conn() as conn:
        save_settings(conn, {"local_model_name": chosen})
    return {"ok": True, "active_local_model": chosen}


@router.post("/brain/gemini-models")
async def list_gemini_models_route(payload: GeminiModelsRequest | None = None) -> dict[str, Any]:
    import asyncio
    with get_conn() as conn:
        settings = load_settings(conn)
    key = ((payload.gemini_api_key if payload else None) or "").strip() or settings.get("gemini_api_key", "")
    if not key:
        return {"ok": False, "models": [], "message": "Vui lòng nhập Gemini API Key trước."}
    try:
        models = await asyncio.to_thread(list_available_gemini_models, key)
        return {"ok": True, "models": models, "message": f"Tìm thấy {len(models)} model Gemini khả dụng."}
    except Exception as exc:
        return {"ok": False, "models": [], "message": f"Không thể lấy danh sách model: {exc}"}
