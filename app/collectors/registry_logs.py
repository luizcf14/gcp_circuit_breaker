"""Coletor do Artifact Registry (imagens Docker) e Cloud Audit Logs recentes."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .gcp_client import get_json, post_json


async def collect_registry_and_audit_logs(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    project_id: str,
    locations: list[str],
    lookback_minutes: int = 120,
) -> dict[str, Any]:
    """Coleta repositórios/imagens recentes do Artifact Registry e Cloud Audit Logs."""

    async def _fetch_ar_location(loc: str) -> list[dict[str, Any]]:
        url = f"https://artifactregistry.googleapis.com/v1/projects/{project_id}/locations/{loc}/repositories"
        st, data = await get_json(client, url, headers)
        if st != 200 or not isinstance(data, dict):
            return []
        repos = []
        for repo in data.get("repositories", []):
            rname = repo["name"]
            pst, pdata = await get_json(
                client,
                f"https://artifactregistry.googleapis.com/v1/{rname}/dockerImages",
                headers,
                params={"pageSize": 10, "orderBy": "updateTime desc"},
            )
            imgs = []
            if pst == 200 and isinstance(pdata, dict):
                for img in pdata.get("dockerImages", [])[:8]:
                    imgs.append(
                        {
                            "uri": img.get("uri", ""),
                            "tags": img.get("tags", []),
                            "upload_time": img.get("uploadTime", ""),
                            "update_time": img.get("updateTime", ""),
                        }
                    )
            repos.append(
                {
                    "name": rname.split("/")[-1],
                    "location": loc,
                    "format": repo.get("format", ""),
                    "update_time": repo.get("updateTime", ""),
                    "recent_images": imgs,
                }
            )
        return repos

    since_iso = (datetime.now(timezone.utc) - timedelta(minutes=lookback_minutes)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    log_body = {
        "resourceNames": [f"projects/{project_id}"],
        "filter": f'logName:"cloudaudit.googleapis.com" AND timestamp>="{since_iso}"',
        "orderBy": "timestamp desc",
        "pageSize": 60,
    }

    ar_lists = await asyncio.gather(*[_fetch_ar_location(loc) for loc in locations])
    st_log, log_data = await post_json(
        client, "https://logging.googleapis.com/v2/entries:list", headers, log_body
    )

    repositories = [repo for sub in ar_lists for repo in sub]
    audit_entries: list[dict[str, Any]] = []
    if st_log == 200 and isinstance(log_data, dict):
        for idx, entry in enumerate(log_data.get("entries", [])):
            pp = entry.get("protoPayload", {})
            raw_sanitized = {
                "insertId": entry.get("insertId", ""),
                "logName": entry.get("logName", ""),
                "timestamp": entry.get("timestamp", ""),
                "receiveTimestamp": entry.get("receiveTimestamp", ""),
                "severity": entry.get("severity", "INFO"),
                "resource": entry.get("resource", {}),
                "protoPayload": {
                    "@type": pp.get("@type", ""),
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
                    "authorizationInfo": pp.get("authorizationInfo", []),
                    "request": pp.get("request", {}),
                    "serviceData": pp.get("serviceData", {}),
                    "status": pp.get("status", {}),
                },
            }
            audit_entries.append(
                {
                    "entry_index": idx + 1,
                    "insert_id": entry.get("insertId", ""),
                    "log_name": entry.get("logName", ""),
                    "timestamp": entry.get("timestamp", ""),
                    "severity": entry.get("severity", "INFO"),
                    "service": pp.get("serviceName", ""),
                    "method": pp.get("methodName", ""),
                    "resource": pp.get("resourceName", ""),
                    "principal": pp.get("authenticationInfo", {}).get("principalEmail", ""),
                    "caller_ip": pp.get("requestMetadata", {}).get("callerIp", ""),
                    "user_agent": pp.get("requestMetadata", {}).get("callerSuppliedUserAgent", "")[:120],
                    "status": pp.get("status", {}),
                    "raw_entry": raw_sanitized,
                }
            )

    return {
        "lookback_minutes": lookback_minutes,
        "repositories_count": len(repositories),
        "repositories": repositories,
        "audit_entries_count": len(audit_entries),
        "audit_entries": audit_entries,
    }
