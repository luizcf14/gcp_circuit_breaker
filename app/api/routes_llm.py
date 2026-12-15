"""Rotas do agente local Gemma 4 (status Ollama, auditoria sob demanda e chat em streaming)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.collectors import fetch_resource_audit_logs, format_numbered_lines
from app.llm import (
    chat_with_llm_about_logs,
    check_ollama_status,
    stream_chat_with_llm_about_logs,
)
from app.scheduler import perform_llm_cycle
from app.storage import (
    clear_llm_chat_messages,
    get_latest_snapshot,
    get_llm_audit_by_id,
    get_settings,
)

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


@router.get("/llm/audits/{audit_id}/findings/{finding_idx}/evidence")
async def api_llm_finding_evidence(audit_id: int, finding_idx: int) -> dict[str, Any]:
    """Retorna o trecho numerado por linha onde o Gemma 4 leu a evidência no snapshot e o log bruto original no Cloud Audit Logs."""
    audit = get_llm_audit_by_id(audit_id)
    if not audit:
        raise HTTPException(status_code=404, detail="Auditoria LLM não encontrada.")
    findings = audit.get("findings") or []
    if finding_idx < 0 or finding_idx >= len(findings):
        raise HTTPException(status_code=404, detail="Achado não encontrado nesta auditoria.")

    finding = findings[finding_idx]
    target = str(finding.get("resource") or "").strip()
    caller_ip = str(finding.get("caller_ip") or "").strip()
    indicator = str(finding.get("indicator") or "").strip()
    category = str(finding.get("category") or "AUDIT_LOGS").upper()
    settings = get_settings()
    proj = settings["project_id"]

    # Extrai termos relevantes do indicador e do caller_ip (IPs, métodos, recursos) para destacar a linha exata
    ip_tokens = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", f"{caller_ip} {indicator}")
    tokens = [
        t
        for t in re.findall(r"[A-Za-z0-9_.:@/-]{3,}", indicator)
        if t.lower() not in ("ip", "por", "sem", "com", "para", "uma", "dos", "das", "nos", "nas")
    ][:6]
    for ip_tok in ip_tokens:
        if ip_tok not in tokens:
            tokens.insert(0, ip_tok)
    highlight_terms = [target, *([caller_ip] if caller_ip else []), *tokens]

    snap = get_latest_snapshot()
    matched_snapshot_records: list[Any] = []
    if snap:
        payload = snap["payload"]
        low_terms = [t.lower() for t in highlight_terms if len(t) >= 3]
        for entry in payload.get("registry", {}).get("audit_entries", []):
            blob = f"{entry.get('principal','')} {entry.get('method','')} {entry.get('caller_ip','')} {entry.get('resource','')} {entry.get('service','')}".lower()
            if any(term in blob for term in low_terms):
                matched_snapshot_records.append(entry.get("raw_entry") or entry)
        if not matched_snapshot_records:
            if category in ("API_QUOTA", "COMPUTE") and "quota" in (target + indicator).lower():
                matched_snapshot_records = payload.get("quotas_iam", {}).get("quotas", [])
            elif "api_key" in (target + indicator).lower():
                matched_snapshot_records = payload.get("quotas_iam", {}).get("api_keys", [])

    source_payload = {
        "gemma_audit_id": audit["id"],
        "audited_at": audit["audited_at"],
        "model": audit["model"],
        "finding": finding,
        "matched_snapshot_entries": matched_snapshot_records[:8] if matched_snapshot_records else "Ver logs completos da GCP no Bloco 2 abaixo",
    }
    numbered_source = format_numbered_lines(source_payload, highlight_terms)

    try:
        audit_logs = await fetch_resource_audit_logs(
            project_id=proj,
            target_resource=target,
            category="IAM" if "@" in target else category,
            lookback_days=30,
            extra_terms=tokens,
        )
    except Exception as exc:
        audit_logs = {
            "query_endpoint": "POST https://logging.googleapis.com/v2/entries:list",
            "filter_used": "",
            "http_status": 0,
            "entries_count": 0,
            "entries": [],
            "error": str(exc),
        }

    ip_sub = f" • IP: {caller_ip}" if caller_ip else ""
    return {
        "title": f"Achado Gemma 4 [{finding.get('severity')}] — {target}",
        "subtitle": f"Auditoria #{audit['id']} ({audit['model']}) em {audit['audited_at']}{ip_sub} • Indicador: {indicator}",
        "provenance": {
            "source_kind": "LLM_GEMMA4_SNAPSHOT_INSPECTION",
            "source_title": f"Contexto Lido pelo Gemma 4 ({audit['model']}) na Coleta Local",
            "gcp_endpoint": f"POST https://logging.googleapis.com/v2/entries:list (projects/{proj})",
            "collector_ref": "app/collectors/registry_logs.py -> app/llm/auditor.py",
            "evaluator_ref": f"Gemma 4 ({finding.get('category')})",
            "numbered_source": numbered_source,
        },
        "audit_logs": audit_logs,
    }
