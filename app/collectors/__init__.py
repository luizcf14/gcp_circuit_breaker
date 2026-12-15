"""Orquestrador paralelo de coleta de postura GCP e exportação dos coletores por domínio."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .apis import collect_api_usage_and_services
from .compute import collect_vms_and_firewalls
from .forensics import fetch_resource_audit_logs, format_numbered_lines
from .gcp_client import build_gcp_headers, get_gcloud_access_token
from .quotas_iam import collect_quotas_and_iam, is_admin_tier_role
from .registry_logs import collect_registry_and_audit_logs
from .storage_gcs import collect_buckets


async def collect_full_posture(
    settings: dict[str, Any], *, force_refresh_token: bool = False
) -> dict[str, Any]:
    """Executa coleta paralela completa de APIs, VMs/Firewall, Buckets, Cotas/IAM e Cloud Registry/Audit Logs."""
    project_id = settings["project_id"]
    project_number = settings["project_number"]
    token = await asyncio.to_thread(get_gcloud_access_token, force_refresh_token)
    headers = build_gcp_headers(token, project_id)

    async with httpx.AsyncClient(timeout=35.0) as client:
        apis, compute, buckets, quotas_iam, registry = await asyncio.gather(
            collect_api_usage_and_services(client, headers, project_id),
            collect_vms_and_firewalls(client, headers, project_id),
            collect_buckets(client, headers, project_id),
            collect_quotas_and_iam(client, headers, project_id, project_number),
            collect_registry_and_audit_logs(
                client,
                headers,
                project_id,
                settings.get("allowed_registry_locations", ["us-central1", "southamerica-east1"]),
                lookback_minutes=180,
            ),
        )

    summary = {
        "enabled_apis": apis["enabled_count"],
        "requests_15m": apis["total_requests_15m"],
        "requests_24h": apis["total_requests_24h"],
        "errors_4xx_15m": apis["total_4xx_15m"],
        "running_vms": compute["running_vms"],
        "total_vms": compute["total_vms"],
        "running_vcpus": compute["running_vcpus"],
        "total_snapshots": compute["total_snapshots"],
        "manual_snapshots": compute["manual_snapshots"],
        "snapshot_lock_active": compute["snapshot_deny_policy"]["locked"],
        "total_buckets": buckets["total_buckets"],
        "public_buckets": buckets["public_buckets"],
        "public_write_buckets": buckets["public_write_buckets"],
        "user_managed_sa_keys": quotas_iam["user_managed_keys_total"],
        "active_service_accounts": quotas_iam["service_accounts_active"],
        "api_keys_count": len(quotas_iam["api_keys"]),
        "registry_repos": registry["repositories_count"],
        "recent_audit_events": registry["audit_entries_count"],
    }

    return {
        "summary": summary,
        "apis": apis,
        "compute": compute,
        "buckets": buckets,
        "quotas_iam": quotas_iam,
        "registry": registry,
    }


__all__ = [
    "build_gcp_headers",
    "collect_api_usage_and_services",
    "collect_buckets",
    "collect_full_posture",
    "collect_quotas_and_iam",
    "collect_registry_and_audit_logs",
    "collect_vms_and_firewalls",
    "fetch_resource_audit_logs",
    "format_numbered_lines",
    "get_gcloud_access_token",
    "is_admin_tier_role",
]
