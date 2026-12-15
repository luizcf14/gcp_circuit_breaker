"""Auditor periódico de segurança via Gemma 4 (Ollama) sobre Artifact Registry e Cloud Audit Logs."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.breaker import execute_breaker_action, notify_security_event
from app.storage import record_alert, save_llm_audit

from .ollama_client import check_ollama_status, extract_json_object, resolve_effective_model
from .schemas import LLMAuditResponse, build_audit_system_prompt


def _extract_observed_ips(posture: dict[str, Any]) -> list[dict[str, Any]]:
    ip_map: dict[str, dict[str, Any]] = {}
    for entry in posture.get("registry", {}).get("audit_entries", []):
        raw_ip = str(entry.get("caller_ip") or "").strip()
        if not raw_ip or raw_ip in ("internal", "gce-internal-metadata"):
            continue
        rec = ip_map.setdefault(raw_ip, {"ip": raw_ip, "principals": set(), "methods": set(), "count": 0})
        if entry.get("principal"):
            rec["principals"].add(entry["principal"])
        if entry.get("method"):
            rec["methods"].add(entry["method"].split(".")[-1])
        rec["count"] += 1

    out = [
        {
            "ip": k,
            "principals": sorted(v["principals"])[:4],
            "methods": sorted(v["methods"])[:4],
            "count": v["count"],
        }
        for k, v in ip_map.items()
    ]
    out.sort(key=lambda x: (-x["count"], x["ip"]))
    return out


def _enrich_finding_ip(finding: Any, posture: dict[str, Any]) -> str:
    existing = str(getattr(finding, "caller_ip", "") or "").strip()
    ip_in_text = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", f"{existing} {finding.resource} {finding.indicator}")
    matched_ips: list[str] = []
    for ip in ip_in_text:
        if ip not in matched_ips:
            matched_ips.append(ip)

    res_low = finding.resource.strip().lower()
    ind_tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9_.:@/-]{4,}", finding.indicator)
        if t.lower() not in ("para", "como", "sobre", "pelo", "pela")
    ]

    # 1. Correlaciona com Cloud Audit Logs
    fallback_internal: list[str] = []
    for entry in posture.get("registry", {}).get("audit_entries", []):
        cip = str(entry.get("caller_ip") or "").strip()
        if not cip:
            continue
        blob = f"{entry.get('principal','')} {entry.get('resource','')} {entry.get('service','')} {entry.get('method','')}".lower()
        is_hit = (res_low and res_low in blob) or any(tok in blob for tok in ind_tokens)
        if is_hit:
            if cip not in ("internal", "gce-internal-metadata"):
                if cip not in matched_ips:
                    matched_ips.append(cip)
            elif cip not in fallback_internal:
                fallback_internal.append(cip)

    # 2. Correlaciona com IPs de VMs caso o recurso seja uma instância Compute Engine
    for vm in posture.get("compute", {}).get("vms", []):
        vname = str(vm.get("name") or "").lower()
        if vname and (res_low == vname or res_low.endswith(f"/{vname}")):
            if vm.get("external_ip") and vm["external_ip"] not in matched_ips:
                matched_ips.append(f"{vm['external_ip']} (VM ext)")
            if vm.get("internal_ip") and vm["internal_ip"] not in matched_ips:
                matched_ips.append(f"{vm['internal_ip']} (VM int)")

    if matched_ips:
        return ", ".join(matched_ips[:4])
    if existing:
        return existing
    if fallback_internal:
        return fallback_internal[0]
    return ""


def _build_compact_audit_payload(posture: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    agg_logs: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for entry in posture["registry"]["audit_entries"]:
        key = (
            entry.get("principal", ""),
            entry.get("service", ""),
            entry.get("method", ""),
            entry.get("caller_ip", ""),
        )
        if key not in agg_logs:
            agg_logs[key] = {
                "last_ts": entry.get("timestamp", ""),
                "principal": key[0],
                "service": key[1],
                "method": key[2],
                "ip": key[3],
                "count": 1,
            }
        else:
            agg_logs[key]["count"] += 1

    compact_repos = [
        {
            "repo": f"{r['location']}/{r['name']}",
            "recent_images": [
                {
                    "img": img["uri"].split("/")[-1][:48],
                    "tags": img["tags"][:3],
                    "updated": img["update_time"],
                }
                for img in r.get("recent_images", [])[:3]
            ],
        }
        for r in posture["registry"]["repositories"][:10]
    ]

    return {
        "project_id": settings["project_id"],
        "summary": posture["summary"],
        "top_apis": [
            {
                "svc": a["service"],
                "r15m": a["requests_15m"],
                "e4xx": a["errors_4xx_15m"],
                "r24h": a["requests_24h"],
            }
            for a in posture["apis"]["apis"][:10]
            if a["requests_24h"] > 0 or a["requests_15m"] > 0
        ],
        "non_baseline_vms": [
            {
                "name": v["name"],
                "external_ip": v.get("external_ip", ""),
                "internal_ip": v.get("internal_ip", ""),
            }
            for v in posture["compute"]["vms"]
            if v["status"] == "RUNNING" and v["name"] not in settings.get("allowed_known_vms", [])
        ],
        "public_buckets": [
            {"name": b["name"], "write": b["public_write"], "roles": b["public_roles"]}
            for b in posture["buckets"]["buckets"]
            if b["is_public"]
        ],
        "protective_quota_caps": [
            {
                "metric": q["metric"].split("/")[-1],
                "effective_limit": q["effective"],
                "default_limit": q["default"],
                "protected": bool(q["has_override"] or q["effective"] == 0),
            }
            for q in posture["quotas_iam"]["quotas"]
        ],
        "api_keys": [
            {
                "name": k["display_name"],
                "restricted_to": k["restricted_services"],
                "is_unrestricted": k["is_unrestricted"],
            }
            for k in posture["quotas_iam"].get("api_keys", [])
        ],
        "user_sa_keys": posture["quotas_iam"]["user_managed_keys_total"],
        "authorized_project_iam_users": list((posture["quotas_iam"].get("project_iam_users") or {}).keys()),
        "sa_roles_active": {
            s["email"]: s["roles"]
            for s in posture["quotas_iam"]["service_accounts"]
            if s.get("roles")
        },
        "artifact_registry": compact_repos,
        "caller_ips_observed": _extract_observed_ips(posture)[:15],
        "audit_logs_summary": list(agg_logs.values())[:20],
    }


async def run_llm_registry_and_log_audit(
    posture: dict[str, Any], settings: dict[str, Any]
) -> dict[str, Any]:
    """Envia snapshot sanitizado da postura GCP para o Gemma 4 local via Ollama."""
    base_url = str(settings.get("ollama_base_url", "http://127.0.0.1:11434")).rstrip("/")
    model = str(settings.get("llm_model", "gemma4:24b"))

    ollama_info = await check_ollama_status(base_url, model)
    observed_ips = _extract_observed_ips(posture)
    context_stats = {
        "repositories_inspected": posture["registry"]["repositories_count"],
        "audit_logs_inspected": posture["registry"]["audit_entries_count"],
        "top_apis_inspected": min(15, len(posture["apis"]["apis"])),
        "running_vms": posture["summary"]["running_vms"],
        "observed_ips": observed_ips[:15],
    }

    if not ollama_info["online"]:
        msg = (
            f"Servidor Ollama local indisponível em {base_url} ({ollama_info['error']}). "
            f"Inicie o Ollama com 'ollama serve' e garanta o modelo '{model}' ('ollama pull {model}'). "
            "As regras determinísticas e o Disjuntor seguem operando normalmente."
        )
        audit_id = save_llm_audit(
            model=model,
            risk_score=0,
            status="OLLAMA_OFFLINE",
            summary=msg,
            findings=[],
            raw_context_stats=context_stats,
        )
        return {
            "id": audit_id,
            "model": model,
            "risk_score": 0,
            "status": "OLLAMA_OFFLINE",
            "summary": msg,
            "findings": [],
        }

    effective_model = resolve_effective_model(model, ollama_info["installed_models"])
    audit_payload = _build_compact_audit_payload(posture, settings)
    user_prompt = (
        "Analise o snapshot compacto do projeto GCP abaixo (Artifact Registry, Cloud Audit Logs agregados, "
        "consumo de APIs, VMs, Buckets, Roles IAM e Cotas) e retorne o parecer de segurança:\n"
        + json.dumps(audit_payload, ensure_ascii=False, separators=(",", ":"))
    )

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            req_body: dict[str, Any] = {
                "model": effective_model,
                "messages": [
                    {"role": "system", "content": build_audit_system_prompt(settings)},
                    {"role": "user", "content": user_prompt},
                ],
                "format": LLMAuditResponse.model_json_schema(),
                "think": False,
                "stream": False,
                "options": {"temperature": 0.1},
            }
            resp = await client.post(f"{base_url}/api/chat", json=req_body)
            if resp.status_code != 200:
                req_body["format"] = "json"
                resp = await client.post(f"{base_url}/api/chat", json=req_body)

            if resp.status_code != 200:
                err_msg = f"Ollama retornou HTTP {resp.status_code}: {resp.text[:300]}"
                audit_id = save_llm_audit(
                    model=effective_model,
                    risk_score=0,
                    status="LLM_ERROR",
                    summary=err_msg,
                    findings=[],
                    raw_context_stats=context_stats,
                )
                return {
                    "id": audit_id,
                    "model": effective_model,
                    "risk_score": 0,
                    "status": "LLM_ERROR",
                    "summary": err_msg,
                    "findings": [],
                }

            raw_content = resp.json().get("message", {}).get("content", "{}")
            parsed = LLMAuditResponse.model_validate_json(extract_json_object(raw_content))
    except Exception as exc:
        err_msg = f"Falha ao processar resposta do Gemma 4 ({effective_model}): {exc}"
        audit_id = save_llm_audit(
            model=effective_model,
            risk_score=0,
            status="LLM_ERROR",
            summary=err_msg,
            findings=[],
            raw_context_stats=context_stats,
        )
        return {
            "id": audit_id,
            "model": effective_model,
            "risk_score": 0,
            "status": "LLM_ERROR",
            "summary": err_msg,
            "findings": [],
        }

    # Sanitiza ações alucinadas por modelos menores (ex.: STOP_VM quando resource não é uma VM real)
    valid_vms = {v["name"] for v in posture["compute"]["vms"]} | {
        f"{v['zone']}/{v['name']}" for v in posture["compute"]["vms"]
    }
    valid_buckets = {b["name"] for b in posture["buckets"]["buckets"]} | {
        f"gs://{b['name']}" for b in posture["buckets"]["buckets"]
    }
    for finding in parsed.findings:
        finding.caller_ip = _enrich_finding_ip(finding, posture)
        res_name = finding.resource.strip()
        act = finding.recommended_action
        if act == "STOP_VM" and res_name not in valid_vms:
            finding.recommended_action = "NONE"
        elif act == "DISABLE_API" and not res_name.endswith(".googleapis.com"):
            finding.recommended_action = "NONE"
        elif act == "CLOSE_BUCKET_PUBLIC" and res_name not in valid_buckets:
            finding.recommended_action = "NONE"
        elif act in ("DISABLE_SA_AND_KEYS", "DELETE_SA_USER_KEYS", "DISABLE_SERVICE_ACCOUNT") and "@" not in res_name:
            finding.recommended_action = "NONE"

    if parsed.risk_score <= 25 and parsed.status == "CRITICAL" and not any(f.severity == "CRITICAL" for f in parsed.findings):
        parsed.status = "SUSPICIOUS" if parsed.findings else "NORMAL"

    findings_dicts = [f.model_dump() for f in parsed.findings]
    audit_id = save_llm_audit(
        model=effective_model,
        risk_score=parsed.risk_score,
        status=parsed.status,
        summary=parsed.summary,
        findings=findings_dicts,
        raw_context_stats=context_stats,
    )

    auto_trip_threshold = int(settings.get("llm_auto_trip_score", 85))
    if parsed.risk_score >= auto_trip_threshold and parsed.findings:
        for finding in parsed.findings:
            if finding.severity in ("HIGH", "CRITICAL") and finding.recommended_action != "NONE":
                b_res = await execute_breaker_action(
                    action=finding.recommended_action,
                    target_resource=finding.resource,
                    settings=settings,
                    trigger_source=f"LLM_GEMMA4(score={parsed.risk_score})",
                    force_live=False,
                )
                b_status = f"{b_res['mode']}: {b_res['message']}"
                ip_prefix = f"[IP: {finding.caller_ip}] " if finding.caller_ip else ""
                record_alert(
                    rule_id="llm_gemma4_auditor",
                    rule_name=f"Auditor IA ({effective_model}) — {finding.category}",
                    category="LLM_AUDIT",
                    severity=finding.severity,
                    target_resource=finding.resource,
                    message=f"[Score {parsed.risk_score}/100] {ip_prefix}{finding.indicator}",
                    details=finding.model_dump(),
                    breaker_action=finding.recommended_action,
                    breaker_status=b_status,
                )
                await notify_security_event(
                    settings,
                    "ALERT",
                    {
                        "severity": finding.severity,
                        "project_id": settings["project_id"],
                        "title": f"Auditor Gemma 4 ({finding.category})",
                        "target": f"{finding.resource} (IP: {finding.caller_ip})" if finding.caller_ip else finding.resource,
                        "message": f"{ip_prefix}{finding.indicator}",
                        "breaker_status": b_status,
                        "trigger_source": f"LLM_GEMMA4(score={parsed.risk_score})",
                    },
                )

    return {
        "id": audit_id,
        "model": effective_model,
        "risk_score": parsed.risk_score,
        "status": parsed.status,
        "summary": parsed.summary,
        "findings": findings_dicts,
    }
