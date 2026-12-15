"""Utilitários forenses: formatação numerada linha a linha (L01..LN) e busca correlacionada no Cloud Audit Logs."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .gcp_client import build_gcp_headers, get_gcloud_access_token, post_json

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_FULL_RE = re.compile(r"^[0-9a-fA-F:]{3,45}$")


def _is_ip_literal(val: str) -> bool:
    s = val.strip()
    if _IPV4_RE.fullmatch(s):
        return True
    return ":" in s and bool(_IPV6_FULL_RE.fullmatch(s))


def format_numbered_lines(obj: Any, highlight_terms: list[str]) -> dict[str, Any]:
    """Formata um objeto JSON em linhas numeradas (1..N) e identifica exatamente quais linhas contêm a evidência."""
    raw_text = json.dumps(obj, indent=2, ensure_ascii=False)
    lines = raw_text.splitlines()
    terms_lower = [t.lower() for t in highlight_terms if t and len(t) >= 2]

    numbered: list[dict[str, Any]] = []
    matched_line_numbers: list[int] = []
    for i, text in enumerate(lines, start=1):
        low = text.lower()
        hit = any(t in low for t in terms_lower)
        if hit:
            matched_line_numbers.append(i)
        numbered.append({"line": i, "text": text, "highlight": hit})

    return {
        "total_lines": len(lines),
        "matched_lines": matched_line_numbers,
        "lines": numbered,
        "raw_text": raw_text,
    }


async def fetch_resource_audit_logs(
    project_id: str,
    target_resource: str,
    category: str = "",
    lookback_days: int = 30,
    extra_terms: list[str] | None = None,
) -> dict[str, Any]:
    """Consulta o Cloud Logging (cloudaudit.googleapis.com) para o recurso/principal/IP/método e retorna o log bruto numerado."""
    token = get_gcloud_access_token()
    headers = build_gcp_headers(token, project_id)
    since_iso = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    clean_target = target_resource.replace("gs://", "").strip()
    cat = category.upper()
    extra = [t.strip() for t in (extra_terms or []) if t and t.strip()]
    ip_matches = _IPV4_RE.findall(" ".join([clean_target, *extra]))

    if _is_ip_literal(clean_target):
        res_clause = f'protoPayload.requestMetadata.callerIp="{clean_target}"'
    elif clean_target.endswith(".googleapis.com") or cat == "APIS":
        res_clause = (
            f'(protoPayload.resourceName:"{clean_target}" '
            f'OR protoPayload.serviceName="{clean_target}")'
        )
    elif "/" in clean_target and cat == "VMS":
        vm_name = clean_target.split("/", 1)[1]
        res_clause = f'protoPayload.resourceName:"instances/{vm_name}"'
    elif cat == "SNAPSHOTS":
        res_clause = (
            f'(protoPayload.resourceName:"{clean_target}" '
            f'OR protoPayload.methodName:"createSnapshot" '
            f'OR protoPayload.methodName:"snapshots.insert")'
        )
    elif cat == "BUCKETS":
        res_clause = (
            f'(protoPayload.resourceName:"buckets/{clean_target}" '
            f'OR resource.labels.bucket_name="{clean_target}")'
        )
    elif "@" in clean_target or cat == "IAM":
        ip_or = f' OR protoPayload.requestMetadata.callerIp="{ip_matches[0]}"' if ip_matches else ""
        res_clause = (
            f'(protoPayload.resourceName:"{clean_target}" '
            f'OR protoPayload.authenticationInfo.principalEmail="{clean_target}" '
            f'OR protoPayload.serviceData.policyDelta.bindingDeltas.member="serviceAccount:{clean_target}" '
            f'OR protoPayload.serviceData.policyDelta.bindingDeltas.member="user:{clean_target}" '
            f'OR (protoPayload.methodName:"SetIamPolicy" AND "{clean_target}"){ip_or})'
        )
    else:
        base_token = clean_target.split("/")[-1]
        ip_or = f' OR protoPayload.requestMetadata.callerIp="{ip_matches[0]}"' if ip_matches else ""
        res_clause = (
            f'(protoPayload.resourceName:"{base_token}" '
            f'OR protoPayload.methodName:"{base_token}" '
            f'OR protoPayload.authenticationInfo.principalEmail:"{base_token}"{ip_or})'
        )

    log_filter = f'logName:"cloudaudit.googleapis.com" AND timestamp>="{since_iso}" AND {res_clause}'
    body = {
        "resourceNames": [f"projects/{project_id}"],
        "filter": log_filter,
        "orderBy": "timestamp desc",
        "pageSize": 10,
    }

    entries_out: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=25.0) as client:
        st, data = await post_json(
            client, "https://logging.googleapis.com/v2/entries:list", headers, body
        )

    if st == 200 and isinstance(data, dict):
        for idx, entry in enumerate(data.get("entries", []), start=1):
            pp = entry.get("protoPayload", {})
            sanitized_entry = {
                "insertId": entry.get("insertId", ""),
                "logName": entry.get("logName", ""),
                "timestamp": entry.get("timestamp", ""),
                "severity": entry.get("severity", "NOTICE"),
                "resource": entry.get("resource", {}),
                "protoPayload": {
                    "serviceName": pp.get("serviceName", ""),
                    "methodName": pp.get("methodName", ""),
                    "resourceName": pp.get("resourceName", ""),
                    "authenticationInfo": {
                        "principalEmail": pp.get("authenticationInfo", {}).get("principalEmail", ""),
                    },
                    "requestMetadata": {
                        "callerIp": pp.get("requestMetadata", {}).get("callerIp", ""),
                        "callerSuppliedUserAgent": pp.get("requestMetadata", {}).get("callerSuppliedUserAgent", ""),
                    },
                    "request": pp.get("request", {}),
                    "serviceData": pp.get("serviceData", {}),
                    "status": pp.get("status", {}),
                },
            }
            highlight_terms = [
                clean_target,
                *extra,
                "methodName",
                "principalEmail",
                "callerIp",
                "EnableService",
                "DisableService",
                "SetIamPolicy",
                "bindingDeltas",
                "ADD",
                "role",
            ]
            formatted = format_numbered_lines(sanitized_entry, highlight_terms)
            entries_out.append(
                {
                    "index": idx,
                    "insert_id": sanitized_entry["insertId"],
                    "log_name": sanitized_entry["logName"],
                    "timestamp": sanitized_entry["timestamp"],
                    "severity": sanitized_entry["severity"],
                    "service": sanitized_entry["protoPayload"]["serviceName"],
                    "method": sanitized_entry["protoPayload"]["methodName"],
                    "resource_name": sanitized_entry["protoPayload"]["resourceName"],
                    "principal": sanitized_entry["protoPayload"]["authenticationInfo"]["principalEmail"],
                    "caller_ip": sanitized_entry["protoPayload"]["requestMetadata"]["callerIp"],
                    "numbered_log": formatted,
                }
            )

    return {
        "query_endpoint": "POST https://logging.googleapis.com/v2/entries:list",
        "filter_used": log_filter,
        "http_status": st,
        "entries_count": len(entries_out),
        "entries": entries_out,
    }
