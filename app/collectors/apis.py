"""Coletor de APIs habilitadas (Service Usage) e métricas de tráfego/erros (Cloud Monitoring)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .gcp_client import get_json


async def collect_api_usage_and_services(
    client: httpx.AsyncClient, headers: dict[str, str], project_id: str
) -> dict[str, Any]:
    """Coleta lista de APIs habilitadas + consumo real (15 min e 24h) via Cloud Monitoring API."""
    enabled_url = f"https://serviceusage.googleapis.com/v1/projects/{project_id}/services"
    st_svc, svc_data = await get_json(
        client, enabled_url, headers, params={"filter": "state:ENABLED", "pageSize": 200}
    )
    enabled_services: list[str] = []
    service_descriptors: dict[str, dict[str, Any]] = {}
    if st_svc == 200 and isinstance(svc_data, dict):
        for idx, svc_obj in enumerate(svc_data.get("services", [])):
            name = svc_obj.get("config", {}).get("name") or svc_obj.get("name", "").split("/")[-1]
            if name:
                enabled_services.append(name)
                service_descriptors[name] = {
                    "resource_name": svc_obj.get("name", f"projects/{project_id}/services/{name}"),
                    "service": name,
                    "title": svc_obj.get("config", {}).get("title", name),
                    "state": svc_obj.get("state", "ENABLED"),
                    "response_item_index": idx + 1,
                }

    now = datetime.now(timezone.utc)
    end_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    start_15m = (now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    start_24h = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")

    ts_url = f"https://monitoring.googleapis.com/v3/projects/{project_id}/timeSeries"
    metric_filter = 'metric.type="serviceruntime.googleapis.com/api/request_count" AND resource.type="consumed_api"'

    def _ts_params(start_iso: str, period_sec: int) -> list[tuple[str, str]]:
        return [
            ("filter", metric_filter),
            ("interval.startTime", start_iso),
            ("interval.endTime", end_iso),
            ("aggregation.alignmentPeriod", f"{period_sec}s"),
            ("aggregation.perSeriesAligner", "ALIGN_SUM"),
            ("aggregation.crossSeriesReducer", "REDUCE_SUM"),
            ("aggregation.groupByFields", "resource.label.service"),
            ("aggregation.groupByFields", "metric.label.response_code_class"),
        ]

    (st_15, d_15), (st_24, d_24) = await asyncio.gather(
        get_json(client, ts_url, headers, params=_ts_params(start_15m, 1200)),
        get_json(client, ts_url, headers, params=_ts_params(start_24h, 86400)),
    )

    stats: dict[str, dict[str, Any]] = {}

    def _accumulate(data: Any, window_key: str) -> None:
        if not isinstance(data, dict):
            return
        for ts in data.get("timeSeries", []):
            svc = ts.get("resource", {}).get("labels", {}).get("service", "unknown")
            code_cls = ts.get("metric", {}).get("labels", {}).get("response_code_class", "unknown")
            total = sum(
                int(pt.get("value", {}).get("int64Value", pt.get("value", {}).get("doubleValue", 0)) or 0)
                for pt in ts.get("points", [])
            )
            entry = stats.setdefault(
                svc,
                {
                    "service": svc,
                    "enabled": svc in enabled_services,
                    "requests_15m": 0,
                    "errors_4xx_15m": 0,
                    "errors_5xx_15m": 0,
                    "requests_24h": 0,
                    "errors_4xx_24h": 0,
                },
            )
            entry[f"requests_{window_key}"] += total
            if code_cls == "4xx":
                entry[f"errors_4xx_{window_key}"] = entry.get(f"errors_4xx_{window_key}", 0) + total
            elif code_cls == "5xx" and window_key == "15m":
                entry["errors_5xx_15m"] += total

    if st_15 == 200:
        _accumulate(d_15, "15m")
    if st_24 == 200:
        _accumulate(d_24, "24h")

    for svc in enabled_services:
        stats.setdefault(
            svc,
            {
                "service": svc,
                "enabled": True,
                "requests_15m": 0,
                "errors_4xx_15m": 0,
                "errors_5xx_15m": 0,
                "requests_24h": 0,
                "errors_4xx_24h": 0,
            },
        )

    sorted_apis = sorted(
        stats.values(),
        key=lambda x: (x["requests_15m"], x["requests_24h"], x["service"]),
        reverse=True,
    )
    return {
        "enabled_count": len(enabled_services),
        "enabled_services": sorted(enabled_services),
        "service_descriptors": service_descriptors,
        "total_requests_15m": sum(x["requests_15m"] for x in sorted_apis),
        "total_requests_24h": sum(x["requests_24h"] for x in sorted_apis),
        "total_4xx_15m": sum(x["errors_4xx_15m"] for x in sorted_apis),
        "apis": sorted_apis,
    }
