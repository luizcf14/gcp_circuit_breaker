"""Orquestrador central de execução e auditoria do Disjuntor GCP."""

from __future__ import annotations

from typing import Any

import httpx

from app.collectors import build_gcp_headers, get_gcloud_access_token
from app.storage import record_breaker_event

from .actions import ACTION_DISPATCH, ActionContext
from .notifications import (
    is_untrip_action,
    notify_security_event,
    send_email_notification,
    send_webhook_notification,
)


async def execute_breaker_action(
    *,
    action: str,
    target_resource: str,
    settings: dict[str, Any],
    trigger_source: str = "RULE_ENGINE",
    force_live: bool = False,
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Executa uma ação real de contenção/rearme ou simula no modo DRY_RUN."""
    action = action.upper()
    if action in ("NONE", "ALERT_ONLY"):
        return {
            "executed": False,
            "mode": "ALERT_ONLY",
            "success": True,
            "message": "Apenas alerta (sem desarme).",
        }

    mode = "LIVE_MANUAL" if force_live else str(settings.get("breaker_mode", "DRY_RUN")).upper()
    if mode != "ARMED" and not force_live:
        msg = (
            f"[SIMULAÇÃO DRY-RUN] Disjuntor teria executado {action} em '{target_resource}'. "
            "Mude o quadro para ARMADO para bloqueio automático real."
        )
        record_breaker_event(
            trigger_source=trigger_source,
            mode="DRY_RUN",
            action=action,
            target_resource=target_resource,
            success=True,
            result_message=msg,
        )
        return {"executed": False, "mode": "DRY_RUN", "success": True, "message": msg}

    handler = ACTION_DISPATCH.get(action)
    if not handler:
        msg = f"Ação desconhecida: {action}"
        record_breaker_event(
            trigger_source=trigger_source,
            mode=mode,
            action=action,
            target_resource=target_resource,
            success=False,
            result_message=msg,
        )
        return {"executed": True, "mode": mode, "success": False, "message": msg}

    project_id = settings["project_id"]
    project_number = settings["project_number"]
    token = get_gcloud_access_token()
    headers = build_gcp_headers(token, project_id, json_content=True)

    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            ctx = ActionContext(
                client=client,
                headers=headers,
                project_id=project_id,
                project_number=project_number,
                target=target_resource,
                settings=settings,
                params=extra_params or {},
            )
            success, result_msg = await handler(ctx)
    except Exception as exc:
        success = False
        result_msg = f"Exceção ao acionar disjuntor ({action}): {exc}"

    record_breaker_event(
        trigger_source=trigger_source,
        mode=mode,
        action=action,
        target_resource=target_resource,
        success=success,
        result_message=result_msg,
    )

    ev_kind = "BREAKER_UNTRIP" if is_untrip_action(action) else "BREAKER_TRIP"
    ev_label = (
        "DISJUNTOR DESACIONADO (RELIGADO / ON)"
        if ev_kind == "BREAKER_UNTRIP"
        else "DISJUNTOR ACIONADO (BLOQUEIO / OFF)"
    )
    await notify_security_event(
        settings,
        ev_kind,
        {
            "event_label": ev_label,
            "severity": "INFO" if ev_kind == "BREAKER_UNTRIP" else "CRITICAL",
            "project_id": project_id,
            "title": f"{action} ({'Sucesso' if success else 'Falha'})",
            "target": target_resource,
            "message": result_msg,
            "breaker_status": f"{mode} • {'OK' if success else 'ERRO'}",
            "trigger_source": trigger_source,
        },
    )
    return {"executed": True, "mode": mode, "success": success, "message": result_msg}


__all__ = [
    "execute_breaker_action",
    "is_untrip_action",
    "notify_security_event",
    "send_email_notification",
    "send_webhook_notification",
]
