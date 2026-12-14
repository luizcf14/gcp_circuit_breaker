"""Rotas de telemetria, regras, configurações, evidências forenses e acionamento do disjuntor."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.breaker import execute_breaker_action
from app.collectors import fetch_resource_audit_logs, format_numbered_lines
from app.llm import check_ollama_status
from app.scheduler import RUNTIME_STATE, perform_scan_cycle
from app.storage import (
    acknowledge_alerts,
    delete_rule,
    get_alert_by_id,
    get_latest_snapshot,
    get_settings,
    list_alerts,
    list_breaker_events,
    list_llm_audits,
    list_llm_chat_messages,
    list_rules,
    list_snapshot_history,
    update_settings,
    upsert_rule,
)

from .schemas import AckPayload, ManualTripRequest, RulePayload

router = APIRouter(prefix="/api", tags=["circuit-breaker"])


@router.get("/dashboard")
async def api_dashboard() -> dict[str, Any]:
    settings = get_settings()
    ollama = await check_ollama_status(
        str(settings.get("ollama_base_url", "http://127.0.0.1:11434")),
        str(settings.get("llm_model", "gemma4:24b")),
    )
    return {
        "runtime": RUNTIME_STATE,
        "settings": settings,
        "ollama": ollama,
        "latest_snapshot": get_latest_snapshot(),
        "history": list_snapshot_history(limit=30),
        "rules": list_rules(),
        "alerts": list_alerts(limit=80),
        "breaker_events": list_breaker_events(limit=80),
        "llm_audits": list_llm_audits(limit=15),
        "llm_chat": list_llm_chat_messages(limit=40),
    }


@router.post("/scan/now")
async def api_scan_now() -> dict[str, Any]:
    try:
        return await perform_scan_cycle()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/settings")
async def api_update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    return update_settings(patch)


@router.post("/settings/adopt-baseline")
async def api_adopt_current_baseline() -> dict[str, Any]:
    """Importa automaticamente VMs, snapshots manuais e roles de Service Accounts do snapshot atual como baseline limpa do projeto."""
    snap = get_latest_snapshot()
    if not snap:
        scan_res = await perform_scan_cycle()
        snap = get_latest_snapshot()
        if not snap:
            raise HTTPException(status_code=500, detail=f"Não foi possível coletar snapshot inicial: {scan_res}")

    payload = snap["payload"]
    all_vms = sorted({v["name"] for v in payload.get("compute", {}).get("vms", []) if v.get("name")})
    running_vms = sorted(
        {v["name"] for v in payload.get("compute", {}).get("vms", []) if v.get("name") and v.get("status") == "RUNNING"}
    )
    manual_snaps = sorted(
        {s["name"] for s in payload.get("compute", {}).get("snapshots", []) if s.get("name") and not s.get("auto_created")}
    )
    sched_policies = sorted(
        {s["schedule_policy"] for s in payload.get("compute", {}).get("snapshots", []) if s.get("schedule_policy")}
    ) or ["default-schedule-1"]
    pub_read_buckets = sorted(
        {
            b["name"]
            for b in payload.get("buckets", {}).get("buckets", [])
            if b.get("is_public") and not b.get("public_write")
        }
    )
    sa_roles_baseline = {
        sa["email"]: sa.get("roles", [])
        for sa in payload.get("quotas_iam", {}).get("service_accounts", [])
        if sa.get("roles")
    }

    updated = update_settings(
        {
            "allowed_known_vms": all_vms,
            "allowed_running_vms": running_vms,
            "allowed_known_snapshots": manual_snaps,
            "allowed_snapshot_schedules": sched_policies,
            "allowed_public_read_buckets": pub_read_buckets,
            "allowed_sa_roles_baseline": sa_roles_baseline,
        }
    )
    return {
        "adopted": {
            "vms": len(all_vms),
            "manual_snapshots": len(manual_snaps),
            "public_read_buckets": len(pub_read_buckets),
            "service_accounts_with_roles": len(sa_roles_baseline),
        },
        "settings": updated,
    }


@router.get("/rules")
async def api_list_rules() -> list[dict[str, Any]]:
    return list_rules()


@router.post("/rules")
async def api_save_rule(payload: RulePayload) -> dict[str, Any]:
    return upsert_rule(payload.model_dump())


@router.delete("/rules/{rule_id}")
async def api_remove_rule(rule_id: str) -> dict[str, Any]:
    if not delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="Regra não encontrada.")
    return {"deleted": rule_id}


@router.post("/alerts/ack")
async def api_ack_alerts(payload: AckPayload) -> dict[str, Any]:
    return {"acknowledged": acknowledge_alerts(payload.alert_id)}


@router.get("/alerts/{alert_id}/evidence")
async def api_alert_evidence(alert_id: int) -> dict[str, Any]:
    """Retorna a proveniência exata do alerta (payload numerado linha a linha) e os Cloud Audit Logs correlacionados."""
    alert = get_alert_by_id(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Alerta não encontrado.")

    settings = get_settings()
    proj = settings["project_id"]
    target = alert["target_resource"]
    details = alert.get("details") or {}
    prov = details.get("provenance") if isinstance(details, dict) else None

    if not prov:
        snap = get_latest_snapshot()
        raw_rec: Any = details
        if alert["category"] == "APIS" and snap:
            descs = snap["payload"].get("apis", {}).get("service_descriptors", {})
            api_match = next(
                (a for a in snap["payload"].get("apis", {}).get("apis", []) if a["service"] == target),
                None,
            )
            raw_rec = descs.get(target) or api_match or {"service": target, "state": "ENABLED"}
            prov = {
                "source_kind": "GCP_SERVICE_USAGE_STATE",
                "source_title": "Consulta de Estado na Service Usage API (GCP)",
                "gcp_endpoint": f"GET https://serviceusage.googleapis.com/v1/projects/{proj}/services?filter=state:ENABLED",
                "collector_ref": "app/collectors/apis.py :: collect_api_usage_and_services()",
                "evaluator_ref": f"app/rules/evaluators.py :: {alert['rule_id']}",
                "highlight_terms": [target, '"state": "ENABLED"', '"enabled": true', "requests_15m"],
                "raw_record": raw_rec,
            }
        else:
            prov = {
                "source_kind": f"GCP_{alert['category']}",
                "source_title": f"Coleta de Telemetria GCP ({alert['category']})",
                "gcp_endpoint": f"projects/{proj} ({target})",
                "collector_ref": "app/collectors",
                "evaluator_ref": f"app/rules/evaluators.py :: {alert['rule_id']}",
                "highlight_terms": [target, "ENABLED", "RUNNING", "allUsers"],
                "raw_record": raw_rec,
            }

    numbered_source = format_numbered_lines(
        prov.get("raw_record", details),
        prov.get("highlight_terms", [target]),
    )

    try:
        audit_logs = await fetch_resource_audit_logs(
            project_id=proj,
            target_resource=target,
            category=alert["category"],
            lookback_days=30,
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

    return {
        "alert": alert,
        "provenance": {
            **prov,
            "numbered_source": numbered_source,
        },
        "audit_logs": audit_logs,
    }


@router.post("/breaker/manual-trip")
async def api_manual_trip(req: ManualTripRequest) -> dict[str, Any]:
    settings = get_settings()
    return await execute_breaker_action(
        action=req.action,
        target_resource=req.target_resource,
        settings=settings,
        trigger_source="MANUAL_OPERATOR_UI",
        force_live=True,
        extra_params=req.extra_params,
    )
