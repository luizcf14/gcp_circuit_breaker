"""Rotas do agente local Gemma 4 (status Ollama, auditoria sob demanda e chat em streaming)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.llm import (
    chat_with_llm_about_logs,
    check_ollama_status,
    stream_chat_with_llm_about_logs,
)
from app.scheduler import perform_llm_cycle
from app.storage import clear_llm_chat_messages, get_latest_snapshot, get_settings

from .schemas import ChatRequest

router = APIRouter(prefix="/api", tags=["llm-gemma4"])


@router.get("/ollama/status")
async def api_ollama_status() -> dict[str, Any]:
    settings = get_settings()
    return await check_ollama_status(
        str(settings.get("ollama_base_url", "http://127.0.0.1:11434")),
        str(settings.get("llm_model", "gemma4:24b")),
    )


@router.post("/llm/audit-now")
async def api_llm_audit_now() -> dict[str, Any]:
    try:
        return await perform_llm_cycle()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/llm/chat/stream")
async def api_llm_chat_stream(req: ChatRequest) -> StreamingResponse:
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Mensagem vazia.")
    settings = get_settings()
    latest = get_latest_snapshot()
    posture = latest["payload"] if latest else None
    return StreamingResponse(
        stream_chat_with_llm_about_logs(msg, posture, settings),
        media_type="application/x-ndjson",
    )


@router.post("/llm/chat")
async def api_llm_chat(req: ChatRequest) -> dict[str, Any]:
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Mensagem vazia.")
    try:
        settings = get_settings()
        latest = get_latest_snapshot()
        posture = latest["payload"] if latest else None
        return await chat_with_llm_about_logs(msg, posture, settings)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/llm/chat/clear")
async def api_llm_chat_clear() -> dict[str, Any]:
    return {"cleared": clear_llm_chat_messages()}
